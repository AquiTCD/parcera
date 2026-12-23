import asyncio
import logging
import re
import uuid
from aiavatar.sts.models import STSRequest
from core.constants import TWITCH_SESSION_ID
from core.chat_logger import chat_logger
from core.ignore import IgnoreReason, log_ignored
from core.logsetup import current_uid
from core.playback_coordinator import AI_TURN_TIMEOUT_SEC

logger = logging.getLogger(__name__)

STREAM_POLL_SECONDS = 60.0


class TwitchService:
    CLEAN_TEXT_RE = re.compile(r"[^\w\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]")
    MAX_QUEUE_SIZE = 3
    QUEUE_EXPIRY = 120  # 2 minutes
    USER_COOLDOWN_DEFAULT = 60.0
    GLOBAL_COOLDOWN_DEFAULT = 10.0
    DELAY_WARNING_THRESHOLD_SECONDS = 15.0

    def __init__(self, server):
        self.server = server
        self.queue = asyncio.Queue()
        self.last_user_response_times: dict[str, float] = {}
        self.last_global_response_time: float = 0.0
        self._stream_poller: asyncio.Task | None = None
        self._sync_lock = asyncio.Lock()

    def _calculate_wait_time(self, text: str) -> float:
        twitch_cfg = self.server.config.get("twitch", {})
        speed = twitch_cfg.get("response_speed", "natural")

        presets = {
            "instant": [0.0, 0.0],
            "fast":    [0.1, 0.12],
            "natural": [0.2, 0.16],
            "slow":    [0.3, 0.20],
        }
        base, spw = presets.get(speed, presets["natural"])

        if speed == "instant":
            return base

        clean_text = self.CLEAN_TEXT_RE.sub("", text)
        weight = sum(2 if "\u4e00" <= c <= "\u9fff" else 1 for c in clean_text)
        return base + (weight * spw)

    async def should_process(self, user_name: str, text: str = "") -> bool:
        now = asyncio.get_event_loop().time()
        twitch_cfg = self.server.config.get("twitch", {})
        
        # Per-user cooldown 
        user_cd = float(twitch_cfg.get("user_cooldown", self.USER_COOLDOWN_DEFAULT))
        last_user_time = self.last_user_response_times.get(user_name.lower(), 0.0)
        if now - last_user_time < user_cd:
            log_ignored(IgnoreReason.USER_COOLDOWN, text, source="twitch", user=user_name)
            return False
            
        # Global cooldown 
        global_cd = float(twitch_cfg.get("global_cooldown", self.GLOBAL_COOLDOWN_DEFAULT))
        if now - self.last_global_response_time < global_cd:
            log_ignored(IgnoreReason.GLOBAL_COOLDOWN, text, source="twitch", user=user_name)
            return False
            
        # Check if AI is busy with Training
        if self.server.is_busy(source="training"):
            log_ignored(IgnoreReason.AI_BUSY_TRAINING, text, source="twitch", user=user_name)
            return False
            
        return True

    async def enqueue(self, user_name: str, text: str, event_type: str = "chat"):
        if not await self.should_process(user_name, text):
            return

        twitch_cfg = self.server.config.get("twitch", {})
        max_q = int(twitch_cfg.get("max_queue_size", self.MAX_QUEUE_SIZE))

        # If queue is full, discard the oldest
        if self.queue.qsize() >= max_q:
            try:
                oldest_user, oldest_text, *_ = self.queue.get_nowait()
                self.queue.task_done()
                log_ignored(IgnoreReason.QUEUE_FULL, oldest_text, source="twitch", user=oldest_user)
            except asyncio.QueueEmpty:
                pass

        timestamp = asyncio.get_event_loop().time()
        await self.queue.put((user_name, text, event_type, timestamp))
        logger.debug(f"Twitch Queue: Enqueued {event_type} from {user_name}")

    async def process_queue(self):
        logger.info("Twitch queue processor started.")
        while True:
            try:
                user_name, text, event_type, timestamp = await self.queue.get()
                current_uid.set(uuid.uuid4().hex[:12])  # one id per queued event
                now = asyncio.get_event_loop().time()
                
                twitch_cfg = self.server.config.get("twitch", {})
                expiry = float(twitch_cfg.get("queue_expiry_seconds", self.QUEUE_EXPIRY))

                # Check expiry
                if now - timestamp > expiry:
                    log_ignored(IgnoreReason.EXPIRED, text, source="twitch", user=user_name)
                    self.queue.task_done()
                    continue

                # Prepare context
                is_delayed = (now - timestamp > self.DELAY_WARNING_THRESHOLD_SECONDS) 
                
                wait_time = self._calculate_wait_time(text)
                logger.info(f"Twitch Queue: Processing <{user_name}> (type: {event_type}, delay: {now - timestamp:.1f}s)")

                # Update cooldown trackers BEFORE starting to talk to avoid overlaps
                self.last_user_response_times[user_name.lower()] = now
                self.last_global_response_time = now

                await self._invoke_response(user_name, text, event_type, audio_delay=wait_time, is_delayed=is_delayed)

                self.queue.task_done()
                # Ensure spacing between even if LLM was slow
                await asyncio.sleep(0.5) 
            except Exception as e:
                logger.error(f"Error in Twitch queue processor: {e}", exc_info=True)
                await asyncio.sleep(1.0)

    async def _send_ui_signal(self, **kwargs):
        """Abstracts sending state/responses to the UI."""
        from core.constants import TWITCH_SESSION_ID
        internal_ws = getattr(self.server, "aiavatar_server", None)
        if internal_ws and hasattr(internal_ws, "websockets"):
            ws = internal_ws.websockets.get(TWITCH_SESSION_ID)
            if ws:
                await ws.send_json({"session_id": TWITCH_SESSION_ID, **kwargs})

    async def _on_final(self, response):
        """The controller logs the reply; do it here only when there is none."""
        controller = getattr(self.server, "controller", None)
        if controller is None:
            chat_logger.log_ai(response.text)
            return
        from dataclasses import dataclass

        @dataclass
        class MockResp:
            session_id: str

        await controller.on_response(MockResp(TWITCH_SESSION_ID), response)

    async def _invoke_response(self, user_name: str, text: str, event_type: str = "chat", audio_delay: float = 0.0, is_delayed: bool = False):
        context_prefix = f"[Twitch {event_type.capitalize()}]"
        full_text = f"{context_prefix} {user_name}: {text}"
        
        instructions = ""
        if is_delayed:
            instructions = "\n\n指示: 返答が少し遅れたことを考慮し、不自然にならないように「そういえば」などの言葉を混ぜて自然に切り出してください。"

        logger.info(f"Invoking Twitch Response (Thinking) for <{user_name}>")

        try:
            # 1. Log to terminal with context-appropriate colors
            if event_type == "chat":
                chat_logger.log_twitch(user_name, text)
            else:
                chat_logger.log_twitch_event(event_type, user_name, text)

            coord = getattr(self.server, "playback_coordinator", None)
            use_coord = getattr(coord, "_is_playback_coordinator", False) is True
            ticket = coord.reserve("ai") if use_coord else None
            utterance_id = ticket.utterance_id if ticket is not None else None
            logger.debug(f"Playback ticket {utterance_id}")

            try:
                # 2. Trigger thinking signal via helper
                thinking_payload = {"type": "thinking", "text": f"{context_prefix} {user_name}: {text}"}
                if utterance_id:
                    thinking_payload["utterance_id"] = utterance_id
                await self._send_ui_signal(**thinking_payload)

                # 3. Invoke and forward chunks to the bridge
                import base64
                from aiavatar.sts.models import STSRequest
                from core.constants import TWITCH_SESSION_ID

                chunks_to_send = []
                if use_coord and ticket is not None:
                    try:
                        async with asyncio.timeout(AI_TURN_TIMEOUT_SEC):
                            async for r in self.server.aiavatar_server.sts.invoke(STSRequest(text=full_text + instructions, session_id=TWITCH_SESSION_ID)):
                                chunks_to_send.append(r)
                                if r.audio_data:
                                    coord.add_audio_duration(ticket, r.audio_data)
                    except TimeoutError:
                        # "thinking" is already on screen and needs an end.
                        await self._send_ui_signal(type="error", utterance_id=utterance_id)
                        raise

                    if not await coord.wait_turn(ticket):
                        return

                    has_audio = any(bool(r.audio_data) for r in chunks_to_send)
                    get_clients = getattr(self.server, "get_ai_playback_clients", None)
                    ack_ids = [sid for sid, _ in get_clients()] if (has_audio and callable(get_clients)) else []
                    if ack_ids:
                        coord.begin_playback(ticket, ack_ids)

                    for r in chunks_to_send:
                        msg = {"type": r.type, "text": r.text, "utterance_id": utterance_id}
                        if r.audio_data:
                            msg["audio_data"] = base64.b64encode(r.audio_data).decode()
                        await self._send_ui_signal(**msg)
                        if r.type == "final":
                            await self._on_final(r)

                    if ack_ids:
                        await coord.wait_playback_done(ticket)
                else:
                    async for r in self.server.aiavatar_server.sts.invoke(STSRequest(text=full_text + instructions, session_id=TWITCH_SESSION_ID)):
                        msg = {"type": r.type, "text": r.text}
                        if r.audio_data:
                            msg["audio_data"] = base64.b64encode(r.audio_data).decode()
                        await self._send_ui_signal(**msg)

                        # 4. Log AI response when final
                        if r.type == "final":
                            await self._on_final(r)
            finally:
                if use_coord and ticket is not None:
                    coord.finish_ticket(ticket)
        except Exception as e:
            logger.error(f"Error invoking AI from Twitch: {e!r}")
            self.server.set_busy(TWITCH_SESSION_ID, False)

    def _start_stream_poller(self):
        if self._stream_poller is None or self._stream_poller.done():
            self._stream_poller = asyncio.create_task(self._poll_stream())

    def _stop_stream_poller(self):
        if self._stream_poller is not None:
            self._stream_poller.cancel()
            self._stream_poller = None

    async def _poll_stream(self):
        """Track the live stream; stream.online alone can be missed."""
        while True:
            try:
                client = getattr(self.server, "twitch_client", None)
                overlay = getattr(self.server, "twitch_overlay_service", None)
                if client is not None and overlay is not None:
                    overlay.set_stream(await client.get_stream_id())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug(f"Twitch: Could not check the stream state: {e}")
            await asyncio.sleep(STREAM_POLL_SECONDS)

    def _should_react(self, event_type: str) -> bool:
        """Whether the AI should respond to this event (react_to_* toggles)."""
        twitch_cfg = self.server.config.settings.get("twitch", {})
        toggle = "subscribe" if event_type in ("resubscribe", "gift") else event_type
        return twitch_cfg.get(f"react_to_{toggle}", True) is not False

    @staticmethod
    def _event_detail(event_type: str, data: dict) -> str:
        """Text describing an event to the AI; empty for unknown events."""
        details = {
            "raid": f"Raid: {data.get('viewers')} viewers",
            "subscribe": f"Subscription: Tier {data.get('tier')}",
            "follow": "Follow",
            "resubscribe": f"Resubscription: {data.get('months')} months",
            "gift": f"Gifted {data.get('count')} subscriptions",
            "bits": f"Cheered {data.get('count')} bits",
        }
        detail = details.get(event_type, "")
        if detail and data.get("message"):
            detail += f". Message: {data['message']}"
        return detail

    async def sync_client(self):
        """Synchronize twitch client state with current config."""
        # Saves arrive back to back; each pass must see the latest settings.
        async with self._sync_lock:
            await self._sync_client()

    async def _sync_client(self):
        if not hasattr(self.server, "twitch_client") or self.server.twitch_client is None:
            return

        settings = self.server.config.settings.get("twitch", {})

        self.server.twitch_client.update_settings(
            wake_word=settings.get("wake_word"),
            ignored_users=settings.get("ignored_users"),
            ng_words=settings.get("ng_words")
        )

        enabled = settings.get("enabled", False)
        self.server.twitch_client.react_to_bits = self._should_react("bits")

        async def chat_callback(user_name, text):
            await self.enqueue(user_name, text, event_type="chat")

        async def tts_chat_callback(user_name, text, emotes=None):
            tts_service = getattr(self.server, "twitch_tts_service", None)
            if tts_service is not None and hasattr(tts_service, "enqueue_comment"):
                await tts_service.enqueue_comment(user_name, text, emotes=emotes)

        async def comment_callback(comment):
            overlay = getattr(self.server, "twitch_overlay_service", None)
            if overlay is not None:
                overlay.broadcast_comment(comment["display_name"], comment["text"])
                overlay.spawn_first_comment(comment)

        async def stream_online_callback(stream_id):
            overlay = getattr(self.server, "twitch_overlay_service", None)
            if overlay is not None:
                overlay.set_stream(stream_id)

        async def event_callback(event_type, data):
            overlay = getattr(self.server, "twitch_overlay_service", None)
            if overlay is not None:
                overlay.show_event(event_type, {
                    "name": data.get("user_name"),
                    "viewers": data.get("viewers"),
                    "months": data.get("months"),
                    "count": data.get("count"),
                })

            user_name = data.get("user_name", "Unknown")
            detail = self._event_detail(event_type, data)
            if detail and self._should_react(event_type):
                await self.enqueue(user_name, detail, event_type=event_type)
            elif detail:
                log_ignored(IgnoreReason.REACT_DISABLED, detail, source="twitch_event", user=user_name)

        if enabled:
            self.server.twitch_client.on_stream_online_callback = stream_online_callback
            if not self.server.twitch_client.is_chat_started:
                await self.server.twitch_client.start_chat(
                    on_message=chat_callback,
                    on_tts_message=tts_chat_callback,
                    on_comment=comment_callback,
                )
            else:
                self.server.twitch_client.on_message_callback = chat_callback
                self.server.twitch_client.on_tts_message_callback = tts_chat_callback
                self.server.twitch_client.on_comment_callback = comment_callback

            if not self.server.twitch_client.is_eventsub_started:
                await self.server.twitch_client.start_eventsub(on_event=event_callback)
            else:
                self.server.twitch_client.on_event_callback = event_callback
            self._start_stream_poller()
        else:
            self._stop_stream_poller()
            if self.server.twitch_client.is_chat_started:
                await self.server.twitch_client.stop_chat()
            # Unconditional: subscriptions may still be in progress.
            await self.server.twitch_client.stop_eventsub()
