import logging
import asyncio
import re
import time
from typing import List, Optional, Callable
from twitchAPI.twitch import Twitch
from twitchAPI.type import AuthScope, ChatEvent, EventSubSubscriptionConflict
from twitchAPI.chat import Chat, ChatMessage, EventData
from twitchAPI.eventsub.websocket import EventSubWebsocket
from twitchAPI.object.eventsub import ChannelRaidEvent, ChannelFollowEvent, ChannelSubscribeEvent
from core.ignore import IgnoreReason, log_ignored
from core.logsetup import register_secret

logger = logging.getLogger(__name__)

class TwitchClient:
    EVENTSUB_RETRIES = 20
    EVENTSUB_RETRY_INTERVAL = 0.5
    # A resub shared in chat can arrive beside a plain subscribe; wait to tell them apart.
    # Estimate, not yet checked against real events.
    SUBSCRIBE_HOLD_SECONDS = 5.0
    ANONYMOUS_NAME = "匿名"
    
    DEFAULT_SCOPES = [
        AuthScope.CHAT_READ,
        AuthScope.CHAT_EDIT,
        AuthScope.CHANNEL_READ_SUBSCRIPTIONS,
        AuthScope.MODERATION_READ,
        AuthScope.MODERATOR_READ_FOLLOWERS,
        AuthScope.BITS_READ,
        AuthScope.CHANNEL_READ_REDEMPTIONS
    ]

    def __init__(self, client_id: str, client_secret: str, callback_on_refresh=None):
        self._lock = asyncio.Lock()
        self._chat_lock = asyncio.Lock()
        self._main_loop: Optional[asyncio.AbstractEventLoop] = None
        self.client_id = client_id
        self.client_secret = client_secret
        self.callback_on_refresh = callback_on_refresh
        self.twitch: Optional[Twitch] = None
        self.chat: Optional[Chat] = None
        self.eventsub: Optional[EventSubWebsocket] = None
        self.access_token: Optional[str] = None
        self.refresh_token: Optional[str] = None

        # Callbacks
        self.on_message_callback: Optional[Callable] = None
        self.on_tts_message_callback: Optional[Callable] = None
        self.on_comment_callback: Optional[Callable] = None
        self.on_event_callback: Optional[Callable] = None
        self.on_stream_online_callback: Optional[Callable] = None

        self.missing_subscriptions: List[str] = []
        self.react_to_bits = True
        self._worker_task: Optional[asyncio.Task] = None
        self._pending_subscribes: dict = {}
        self._recent_resubscribes: dict = {}

        # State and Filtering
        self.is_chat_started = False
        self.is_eventsub_started = False
        self.session_id: Optional[str] = None  # Explicitly store for UI
        self.wake_word_pattern: Optional[re.Pattern] = None
        self.ignored_users: set[str] = set()
        self.ng_words_patterns: List[re.Pattern] = []

    def bind_main_loop(self):
        """Remember the application loop. Must be called from that loop."""
        self._main_loop = asyncio.get_running_loop()

    def _on_main_loop(self, handler: Callable) -> Callable:
        """Wrap a handler so it runs on the application loop.

        twitchAPI invokes callbacks on its own socket thread and loop.
        """
        async def dispatch(data):
            main_loop = self._main_loop
            if main_loop is None or main_loop is asyncio.get_running_loop():
                await handler(data)
                return
            future = asyncio.run_coroutine_threadsafe(handler(data), main_loop)
            future.add_done_callback(self._log_handler_error)

        return dispatch

    @staticmethod
    def _log_handler_error(future):
        if not future.cancelled() and future.exception() is not None:
            logger.error(f"Twitch handler failed: {future.exception()}", exc_info=future.exception())

    def _compile_regex(self, pattern_str: str, desc: str) -> Optional[re.Pattern]:
        try:
            return re.compile(pattern_str, re.IGNORECASE)
        except re.error as e:
            logger.error(f"Invalid {desc} regex '{pattern_str}': {e}")
            return None

    def update_settings(self, wake_word: Optional[str] = None, ignored_users: Optional[List[str]] = None, ng_words: Optional[List[str]] = None):
        """Update filtering settings dynamically."""
        if wake_word is not None:
            if wake_word == "":
                self.wake_word_pattern = None
                logger.info("Twitch wake word cleared.")
            else:
                compiled = self._compile_regex(wake_word, "wake word")
                if compiled:
                    self.wake_word_pattern = compiled
                    logger.info(f"Twitch wake word updated: {wake_word}")

        if ng_words is not None:
            self.ng_words_patterns = []
            for word in ng_words:
                compiled = self._compile_regex(word, "NG word")
                if compiled:
                    self.ng_words_patterns.append(compiled)
            logger.info(f"Twitch NG words updated: {ng_words}")

        if ignored_users is not None:
            self.ignored_users = {u.lower() for u in ignored_users}
            logger.info(f"Twitch ignored users updated: {self.ignored_users}")

    async def initialize(self, access_token: str, refresh_token: str):
        self.access_token = access_token
        self.refresh_token = refresh_token
        register_secret(access_token)
        register_secret(refresh_token)

        try:
            if self.twitch:
                await self.twitch.close()

            self.twitch = await Twitch(self.client_id, self.client_secret)

            # Hooked first: an expired token is refreshed inside the call below.
            self.twitch.user_auth_refresh_callback = self._on_token_refresh

            # set_user_authentication will automatically handle refresh if refresh_token is provided
            await self.twitch.set_user_authentication(
                token=self.access_token,
                scope=self.DEFAULT_SCOPES,
                refresh_token=self.refresh_token,
                validate=True
            )

            logger.info("Twitch client initialized successfully with user authentication.")
            return True
        except Exception as e:
            logger.error(f"Failed to initialize Twitch client: {e}")
            return False

    async def start_chat(self, on_message: Callable, on_tts_message: Optional[Callable] = None,
                         on_comment: Optional[Callable] = None):
        """Connect to Twitch IRC and start listening for messages."""
        if not self.twitch:
            logger.error("Twitch client not initialized. Cannot start chat.")
            return False

        async with self._chat_lock:
            self.bind_main_loop()
            self.on_message_callback = on_message
            self.on_tts_message_callback = on_tts_message
            self.on_comment_callback = on_comment

            if self.chat and self.is_chat_started:
                return True

            try:
                if self.chat:
                    self.chat.stop()

                self.chat = await Chat(self.twitch)

                # Register events. READY stays on the chat loop because it joins the room.
                self.chat.register_event(ChatEvent.READY, self._on_chat_ready)
                self.chat.register_event(ChatEvent.MESSAGE, self._on_main_loop(self._on_chat_message))

                self.chat.start()
                self.is_chat_started = True
                logger.info(f"Twitch Chat listener started.")
                return True
            except Exception as e:
                logger.error(f"Failed to start Twitch chat: {e}")
                return False

    async def start_eventsub(self, on_event: Callable):
        """Connect to Twitch EventSub via WebSocket."""
        async with self._lock:
            if not self.twitch:
                logger.error("Twitch client not initialized. Cannot start EventSub.")
                return False

            self.bind_main_loop()
            self.on_event_callback = on_event

            try:
                subscribing = self._worker_task is not None and not self._worker_task.done()
                if self.is_eventsub_started or (self.eventsub and subscribing):
                    logger.debug("Twitch EventSub is already started. Skipping.")
                    return True

                self._cancel_subscription_worker()
                if self.eventsub:
                    await self.eventsub.stop()

                # Enable twitchAPI logs at INFO level for production
                logging.getLogger('twitchAPI').setLevel(logging.INFO)
                
                self.eventsub = EventSubWebsocket(self.twitch)
                
                # Diagnostic callbacks
                self.eventsub.on_ready = self._on_eventsub_ready
                self.eventsub.on_error = self._on_eventsub_error
                
                logger.debug("Twitch: Fetching user details for EventSub...")
                user_obj = await self.get_me()
                logger.debug(f"Twitch: get_me returned: {user_obj}")
                
                if user_obj is None:
                    logger.error("Failed to get user info for EventSub subscription (returned None).")
                    return False

                # 2. START THE WEBSOCKET
                logger.debug("Twitch: Starting EventSub Websocket...")
                self.eventsub.start()

                # 3. BACKGROUND WORKER: Establish subscriptions once session is ready
                self._worker_task = asyncio.create_task(self._subscription_worker())
                
                logger.info("Twitch: EventSub setup initiated. Waiting for session ID...")
                return True
                
            except Exception as e:
                logger.error(f"EventSub setup error: {e}")
                return False

    def _subscriptions(self, user_id: str) -> dict:
        """Name -> coroutine factory for every EventSub subscription."""
        es = self.eventsub
        wrap = self._on_main_loop
        return {
            "follow": lambda: es.listen_channel_follow_v2(user_id, user_id, wrap(self._on_follow)),
            "raid": lambda: es.listen_channel_raid(wrap(self._on_raid), to_broadcaster_user_id=user_id),
            "subscribe": lambda: es.listen_channel_subscribe(user_id, wrap(self._on_subscribe)),
            "resubscribe": lambda: es.listen_channel_subscription_message(user_id, wrap(self._on_resubscribe)),
            "gift": lambda: es.listen_channel_subscription_gift(user_id, wrap(self._on_gift)),
            "cheer": lambda: es.listen_channel_cheer(user_id, wrap(self._on_cheer)),
            "stream_online": lambda: es.listen_stream_online(user_id, wrap(self._on_stream_online)),
        }

    async def _subscription_worker(self):
        """Background worker to establish EventSub subscriptions once session ID is ready."""
        logger.debug("Twitch: Subscription worker started.")
        pending: Optional[dict] = None
        for i in range(self.EVENTSUB_RETRIES):
            user = await self.get_me()
            if user:
                if pending is None:
                    pending = self._subscriptions(user.id)
                for name, subscribe in list(pending.items()):
                    try:
                        await subscribe()
                    except EventSubSubscriptionConflict:
                        pass  # Already subscribed on this session.
                    except Exception as e:
                        logger.debug(f"Twitch: Subscribing to {name} failed (attempt {i+1}): {e}")
                        continue
                    del pending[name]
                self.missing_subscriptions = list(pending)
                if not pending:
                    break
            await asyncio.sleep(self.EVENTSUB_RETRY_INTERVAL)

        if pending is None or len(pending) == len(self._subscriptions("")):
            logger.error("Twitch: Failed to establish EventSub subscriptions.")
            return

        sid = getattr(self.eventsub, "session_id", None)
        if not sid and getattr(self.eventsub, "active_session", None):
            sid = getattr(self.eventsub.active_session, "id", None)
        self.session_id = sid if isinstance(sid, str) else None
        self.is_eventsub_started = True
        if pending:
            logger.warning(f"Twitch: EventSub subscriptions unavailable: {', '.join(pending)}")
        else:
            logger.info("Twitch: All EventSub subscriptions registered successfully.")

    def _cancel_subscription_worker(self):
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
        self._worker_task = None
        for task in self._pending_subscribes.values():
            task.cancel()
        self._pending_subscribes.clear()

    async def _on_eventsub_ready(self, *args, **kwargs):
        """Called when EventSub websocket is connected and session_id is available."""
        # Some versions pass the session object as first arg
        session_id = getattr(self.eventsub, "session_id", "Unknown")
        if session_id == "Unknown" and args:
            session_id = getattr(args[0], "session_id", "Unknown")

        logger.info(f"Twitch EventSub Connection Ready! Session ID: {session_id}")

    async def _on_eventsub_error(self, event_id: str, message: str):
        """Called when EventSub encountered an error."""
        logger.error(f"Twitch EventSub Error: [{event_id}] {message}")

    def _contains_ng_word(self, *values) -> bool:
        return any(p.search(v) for p in self.ng_words_patterns for v in values if v)

    async def _dispatch_event(self, event_type: str, data: dict):
        login = data.get("user_login")
        if login and login.lower() in self.ignored_users:
            log_ignored(IgnoreReason.IGNORED_USER, event_type, source="twitch_event", user=login)
            return
        if self._contains_ng_word(data.get("user_name"), login):
            log_ignored(IgnoreReason.NG_WORD, event_type, source="twitch_event", user=login)
            return
        if "message" in data and self._contains_ng_word(data["message"]):
            log_ignored(IgnoreReason.NG_WORD, data["message"], source="twitch_event", user=login)
            data = {**data, "message": ""}
        if self.on_event_callback:
            await self.on_event_callback(event_type, data)

    def _event_user(self, event) -> dict:
        return {
            "user_id": event.user_id,
            "user_login": event.user_login,
            "user_name": event.user_name or self.ANONYMOUS_NAME,
        }

    async def _on_raid(self, data: ChannelRaidEvent):
        event = data.event
        logger.info(f"Twitch Event: Raid from {event.from_broadcaster_user_name} ({event.viewers} viewers)")
        await self._dispatch_event("raid", {
            "user_id": event.from_broadcaster_user_id,
            "user_login": event.from_broadcaster_user_login,
            "user_name": event.from_broadcaster_user_name,
            "viewers": event.viewers,
        })

    async def _on_follow(self, data: ChannelFollowEvent):
        logger.info(f"Twitch Event: New Follow from {data.event.user_name}")
        await self._dispatch_event("follow", self._event_user(data.event))

    async def _on_subscribe(self, data: ChannelSubscribeEvent):
        # Gift recipients also get channel.subscribe; the gift event covers them.
        if data.event.is_gift:
            log_ignored(IgnoreReason.DUPLICATE_EVENT, "subscribe (gift)", source="twitch_event", user=data.event.user_login)
            return
        logger.info(f"Twitch Event: New Subscription from {data.event.user_name} (Tier {data.event.tier})")
        payload = {**self._event_user(data.event), "tier": data.event.tier}
        user_id = payload["user_id"]
        resubscribed_at = self._recent_resubscribes.get(user_id)
        if resubscribed_at is not None and time.monotonic() - resubscribed_at < self.SUBSCRIBE_HOLD_SECONDS:
            log_ignored(IgnoreReason.DUPLICATE_EVENT, "subscribe", source="twitch_event", user=payload.get("user_login"))
            return

        async def deliver():
            await asyncio.sleep(self.SUBSCRIBE_HOLD_SECONDS)
            self._pending_subscribes.pop(user_id, None)
            await self._dispatch_event("subscribe", payload)

        self._pending_subscribes[user_id] = asyncio.create_task(deliver())

    async def _on_resubscribe(self, data):
        event = data.event
        pending = self._pending_subscribes.pop(event.user_id, None)
        if pending is not None:
            pending.cancel()
        self._recent_resubscribes[event.user_id] = time.monotonic()
        logger.info(f"Twitch Event: Resubscription from {event.user_name}")
        await self._dispatch_event("resubscribe", {
            **self._event_user(event),
            "tier": event.tier,
            "months": event.cumulative_months,
            "message": getattr(event.message, "text", "") or "",
        })

    async def _on_gift(self, data):
        event = data.event
        logger.info(f"Twitch Event: {event.total} gift subscriptions from {event.user_name}")
        await self._dispatch_event("gift", {**self._event_user(event), "count": event.total, "tier": event.tier})

    async def _on_cheer(self, data):
        event = data.event
        logger.info(f"Twitch Event: {event.bits} bits from {event.user_name}")
        await self._dispatch_event("bits", {
            **self._event_user(event), "count": event.bits, "message": event.message or "",
        })

    async def _on_stream_online(self, data):
        if self.on_stream_online_callback:
            await self.on_stream_online_callback(data.event.id)

    async def _on_chat_ready(self, ready_event: EventData):
        logger.info(f"Twitch Chat Connected.")
        user = await self.get_me()
        if user:
            await ready_event.chat.join_room(user.login)
            logger.info(f"Joined Twitch channel: {user.login}")

    async def _on_chat_message(self, msg: ChatMessage):
        if msg.user.name.lower() in self.ignored_users:
            log_ignored(IgnoreReason.IGNORED_USER, msg.text, source="twitch", user=msg.user.name)
            return

        display_name = getattr(msg.user, "display_name", None) or msg.user.name
        # An NG word in the text or the name drops the comment everywhere: screen, speech and AI.
        if self._contains_ng_word(msg.text, display_name, msg.user.name):
            log_ignored(IgnoreReason.NG_WORD, msg.text, source="twitch", user=msg.user.name)
            return

        text = msg.text
        emotes = getattr(msg, "emotes", None)
        logger.info(f"Twitch Chat received: <{display_name}> {text}")

        # The comment viewer shows every comment that passed the filters.
        if self.on_comment_callback:
            try:
                await self.on_comment_callback(self._to_comment(msg, display_name))
            except Exception as e:
                logger.error(f"Twitch comment callback error: {e}", exc_info=True)

        # Dispatch to comment TTS BEFORE wake_word check so all non-NG comments are read.
        if self.on_tts_message_callback:
            try:
                await self.on_tts_message_callback(display_name, text, emotes)
            except Exception as e:
                logger.error(f"Twitch TTS callback error: {e}", exc_info=True)

        # When the cheer event will trigger the AI, do not answer the same cheer twice.
        bits = getattr(msg, "bits", 0)
        if (isinstance(bits, int) and bits > 0 and self.react_to_bits
                and self.is_eventsub_started and "cheer" not in self.missing_subscriptions):
            log_ignored(IgnoreReason.BITS_DUPLICATE, text, source="twitch", user=display_name)
            return

        if self.wake_word_pattern:
            if not self.wake_word_pattern.search(text):
                log_ignored(IgnoreReason.NO_WAKE_WORD, text, source="twitch", user=display_name)
                return

        logger.info(f"Twitch Message matched: {msg.user.name}: {text}")

        if self.on_message_callback:
            await self.on_message_callback(display_name, text)

    @staticmethod
    def _to_comment(msg: ChatMessage, display_name: str) -> dict:
        badges = getattr(msg.user, "badges", None)
        bits = getattr(msg, "bits", 0)
        return {
            "user_id": getattr(msg.user, "id", None),
            "login": msg.user.name,
            "display_name": display_name,
            "text": msg.text,
            "first": getattr(msg, "first", False) is True,
            "bits": bits if isinstance(bits, int) else 0,
            "is_broadcaster": isinstance(badges, dict) and "broadcaster" in badges,
        }

    async def _on_token_refresh(self, access_token: str, refresh_token: str):
        register_secret(access_token)
        register_secret(refresh_token)
        logger.info("Twitch access token refreshed.")
        self.access_token = access_token
        self.refresh_token = refresh_token
        if self.callback_on_refresh:
            await self.callback_on_refresh(access_token, refresh_token)

    async def get_me(self, retries=3):
        if not self.twitch:
            return None
        
        for i in range(retries):
            try:
                async for user in self.twitch.get_users():
                    return user
            except Exception as e:
                logger.debug(f"Twitch get_me attempt {i+1} failed: {e}")
            
            if i < retries - 1:
                await asyncio.sleep(1)
        
        return None

    async def get_stream_id(self) -> Optional[str]:
        """Id of the live stream, or None when offline. Raises when it cannot be checked."""
        user = await self.get_me()
        if not user or not self.twitch:
            raise RuntimeError("Twitch user is unavailable")
        async for stream in self.twitch.get_streams(user_id=[user.id]):
            return stream.id
        return None

    async def stop_chat(self):
        if self.chat:
            self.chat.stop()
            self.chat = None
            self.is_chat_started = False
            logger.info("Twitch Chat listener stopped.")

    async def stop_eventsub(self):
        self._cancel_subscription_worker()
        if self.eventsub:
            try:
                await self.eventsub.stop()
            except RuntimeError as e:  # Raised when it never finished starting.
                logger.debug(f"Twitch EventSub was not running: {e}")
            self.eventsub = None
            self.is_eventsub_started = False
            logger.info("Twitch EventSub listener stopped.")

    async def close(self):
        await self.stop_chat()
        await self.stop_eventsub()
        if self.twitch:
            await self.twitch.close()
            self.twitch = None
