"""Twitch comment TTS synthesis and serialized playback service.

Uses a dedicated httpx.AsyncClient so it never shares or mutates ``server.tts``
(avoiding ``continue_speech`` state bleed between AI replies and comments).
Never sets ``server.set_busy(...)`` so Python MicAnalyzer STT continues unimpeded.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any, Dict, Optional, Set, Tuple

import httpx

from core.ignore import IgnoreReason, log_ignored
from core.logsetup import current_uid
from core.playback_coordinator import PlaybackCoordinator, PlaybackTicket
from core.time_stretch import change_wav_speed_off_loop
from core.twitch_tts_formatter import format_twitch_comment

logger = logging.getLogger(__name__)


class TwitchTTSService:
    def __init__(self, server: Any):
        self.server = server
        self._http_client: Optional[httpx.AsyncClient] = None
        self._synth_lock = asyncio.Lock()
        self._tasks: Set[asyncio.Task] = set()

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30.0)
        return self._http_client

    async def synthesize_comment(
        self,
        text: str,
        twitch_tts_cfg: Dict[str, Any],
        speech_cfg: Dict[str, Any],
        cancel_check: Optional[Any] = None,
    ) -> bytes:
        """Synthesize a single comment WAV using speech.cpp OpenAI-compatible API."""
        api_url = str(speech_cfg.get("api_url", "http://127.0.0.1:18080")).rstrip("/")
        model = str(speech_cfg.get("model", "Irodori-TTS-v5-Small-PDD-4step"))
        voice = str(twitch_tts_cfg.get("voice") or "").strip()
        codec_decoder = speech_cfg.get("codec_decoder")
        speed = twitch_tts_cfg.get("speed")
        api_key = str(speech_cfg.get("api_key") or "")

        payload: Dict[str, Any] = {
            "model": model,
            "input": text,
            "voice": voice,
            "response_format": "wav",
        }
        if codec_decoder:
            payload["codec_decoder"] = codec_decoder

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        client = self._get_http_client()
        async with self._synth_lock:
            if callable(cancel_check) and cancel_check():
                return b""
            res = await client.post(f"{api_url}/v1/audio/speech", json=payload, headers=headers)
            res.raise_for_status()
        return await change_wav_speed_off_loop(res.content, speed)

    def _select_target(self, output_mode: str) -> Optional[Tuple[str, str, Any]]:
        """Choose exactly one destination socket at playback time (zero double-play)."""
        obs_ws = getattr(self.server, "_tts_ws", None)
        obs_client_id = getattr(self.server, "_tts_client_id", None) or "obs-tts"
        if output_mode == "obs_only":
            return ("tts_play", obs_client_id, obs_ws) if obs_ws is not None else None

        if output_mode == "auto" and obs_ws is not None:
            return ("tts_play", obs_client_id, obs_ws)

        get_primary = getattr(self.server, "get_primary_ai_client", None)
        if callable(get_primary):
            primary = get_primary()
            if primary is not None:
                sid, ws = primary
                return ("twitch_tts_play", sid, ws)
        return None

    async def enqueue_comment(
        self,
        user_name: Optional[str],
        text: str,
        emotes: Any = None,
        *,
        force: bool = False,
        settings_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Validate, format, reserve a FIFO ticket, and dispatch background synth+playback."""
        settings = self.server.config.settings
        tts_root = settings.get("tts", {})
        provider = tts_root.get("provider", "speech_cpp")
        if provider != "speech_cpp":
            log_ignored(IgnoreReason.TTS_PROVIDER_NOT_SPEECH_CPP, text, source="twitch_tts", user=user_name)
            return {"queued": False, "reason": "provider_not_speech_cpp"}

        twitch_tts_cfg = dict(settings.get("twitch", {}).get("tts", {}))
        if settings_override:
            twitch_tts_cfg.update(settings_override)

        if not force and not twitch_tts_cfg.get("enabled", False):
            log_ignored(IgnoreReason.TTS_DISABLED, text, source="twitch_tts", user=user_name)
            return {"queued": False, "reason": "disabled"}

        voice = str(twitch_tts_cfg.get("voice") or "").strip()
        if not voice or voice == "none":
            log_ignored(IgnoreReason.TTS_VOICE_NOT_CONFIGURED, text, source="twitch_tts", user=user_name)
            return {"queued": False, "reason": "voice_not_configured"}

        if self.server.is_busy(source="training"):
            log_ignored(IgnoreReason.TTS_TRAINING_BUSY, text, source="twitch_tts", user=user_name)
            return {"queued": False, "reason": "training_busy"}

        formatted = format_twitch_comment(user_name, text, twitch_tts_cfg, emotes=emotes)
        if not formatted:
            log_ignored(IgnoreReason.TTS_FILTERED_EMPTY, text, source="twitch_tts", user=user_name)
            return {"queued": False, "reason": "filtered_empty"}

        coord: Optional[PlaybackCoordinator] = getattr(self.server, "playback_coordinator", None)
        if getattr(coord, "_is_playback_coordinator", False) is not True:
            log_ignored(IgnoreReason.TTS_COORDINATOR_UNAVAILABLE, text, source="twitch_tts", user=user_name)
            return {"queued": False, "reason": "coordinator_unavailable"}

        max_q = int(twitch_tts_cfg.get("max_queue_size", 20))
        ticket = coord.reserve("tts", max_tts_queue_size=max_q)
        speech_cfg = dict(tts_root.get("providers", {}).get("speech_cpp", {}))

        task = asyncio.create_task(
            self._run_ticket(ticket, formatted, twitch_tts_cfg, speech_cfg, coord)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return {"queued": True, "utterance_id": ticket.utterance_id, "text": formatted}

    async def _run_ticket(
        self,
        ticket: PlaybackTicket,
        formatted_text: str,
        twitch_tts_cfg: Dict[str, Any],
        speech_cfg: Dict[str, Any],
        coord: PlaybackCoordinator,
    ) -> None:
        current_uid.set(ticket.utterance_id)  # this runs in the ticket's own task
        try:
            if ticket.cancelled:
                return
            wav_bytes = await self.synthesize_comment(
                formatted_text,
                twitch_tts_cfg,
                speech_cfg,
                cancel_check=lambda: ticket.cancelled,
            )
            if not wav_bytes or ticket.cancelled:
                return

            if not await coord.wait_turn(ticket):
                return

            output_mode = str(twitch_tts_cfg.get("output_mode", "auto"))
            target = self._select_target(output_mode)
            if target is None:
                log_ignored(IgnoreReason.TTS_NO_CLIENT, formatted_text, source="twitch_tts")
                return

            msg_type, client_id, target_ws = target
            coord.add_audio_duration(ticket, wav_bytes)
            coord.begin_playback(ticket, [client_id])

            payload = {
                "type": msg_type,
                "utterance_id": ticket.utterance_id,
                "audio_data": base64.b64encode(wav_bytes).decode("ascii"),
                "text": formatted_text,
            }
            try:
                await target_ws.send_json(payload)
            except Exception as e:
                logger.warning("TwitchTTS: Failed sending audio to %s: %s", client_id, e)
                coord.on_client_disconnected(client_id)
                return

            await coord.wait_playback_done(ticket)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("TwitchTTS: Error processing comment %s: %s", ticket.utterance_id, e, exc_info=True)
        finally:
            if ticket.dropped:
                log_ignored(IgnoreReason.QUEUE_FULL, formatted_text, source="twitch_tts")
            coord.finish_ticket(ticket)

    async def close(self) -> None:
        """Cancel pending tasks and close the dedicated HTTP client."""
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None
