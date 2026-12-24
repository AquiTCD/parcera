import asyncio
import base64
import functools
import json
import logging
import os
import signal
import threading
import time
import uuid
from dataclasses import dataclass

# Suppress transformers "PyTorch was not found" warning (we use MLX, not PyTorch)
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
from contextlib import asynccontextmanager
from dotenv import load_dotenv
from typing import Any, List, Optional, Tuple
import httpx
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from aiavatar.adapter.websocket.server import AIAvatarWebSocketServer, WebSocketSessionData
from aiavatar.sts.models import STSRequest
from aiavatar.sts.session_state_manager import SQLiteSessionStateManager
from aiavatar.sts.performance_recorder.sqlite import SQLitePerformanceRecorder
from core.avatar import ParceraAvatarBase
from core.engine_switch import note_saved_engine
from core.engine import (
    TTSEngineManager,
    build_stt_engine_manager,
    build_tts_engine_manager,
    get_tts_health_path,
)
from core.speech_runtime import DEFAULT_STT_MODEL, DEFAULT_TTS_MODEL, get_speech_status
from core.config import load_config_file
from routers.config_router import create_config_router
from routers.tts_router import create_tts_router
from routers.speech_router import create_speech_router
from routers.twitch_router import create_twitch_router
from routers.model_router import create_model_router
from routers.training_router import create_training_router
from services.twitch_service import TwitchService
from services.twitch_tts_service import TwitchTTSService
from core.ws_sender import WsSender
from services.twitch_overlay_service import TwitchOverlayService
from services.training_service import TrainingService

from core.interaction import InteractionController
from core.mic_analyzer import MicAnalyzer
from core.playback_coordinator import (
    AI_TURN_TIMEOUT_SEC,
    PlaybackCoordinator,
    calculate_wav_duration_seconds,
)
from core.constants import TWITCH_SESSION_ID, DEFAULT_UVICORN_PORT, DEFAULT_UVICORN_HOST
from core.logsetup import current_uid, flush_logs, log_event, register_env_secrets, setup_logging
from core.ignore import IgnoreReason, log_ignored

# Before the server below is built, so its startup is logged.
if __name__ == "__main__":
    setup_logging()


@dataclass
class _STSResponseAdapter:
    """Minimal adapter satisfying InteractionController.on_response's aiavatar_response argument."""
    session_id: str

logger = logging.getLogger(__name__)

# Seconds uvicorn waits for open connections before running the shutdown hooks.
GRACEFUL_SHUTDOWN_SEC = 3
# A turn that never finishes must not leave the microphone closed for good.
MIC_TURN_LIMIT_SEC = 120
# Last resort for an orphaned server whose shutdown hangs.
FORCED_EXIT_SEC = 15

class InternalWebSocket:
    """A virtual WebSocket bridge that satisfies aiavatar's requirements and broadcasts responses to the UI."""
    def __init__(self, server, playback_coordinator=None):
        self.server = server
        self.playback_coordinator = playback_coordinator

    async def send_text(self, text: str):
        # Forward text messages to all real UI sockets
        for sid, ws in list(getattr(self.server, "websockets", {}).items()):
            if sid != TWITCH_SESSION_ID:
                try:
                    await ws.send_text(text)
                except Exception:
                    if self.playback_coordinator is not None:
                        self.playback_coordinator.on_client_disconnected(sid)

    async def send_json(self, data: dict):
        # Forward JSON messages (thinking, commands) to all real UI sockets
        for sid, ws in list(getattr(self.server, "websockets", {}).items()):
            if sid != TWITCH_SESSION_ID:
                try:
                    await ws.send_json(data)
                except Exception:
                    if self.playback_coordinator is not None:
                        self.playback_coordinator.on_client_disconnected(sid)

    async def send_bytes(self, data: bytes):
        # Forward binary messages (audio) to all real UI sockets
        for sid, ws in list(getattr(self.server, "websockets", {}).items()):
            if sid != TWITCH_SESSION_ID:
                try:
                    await ws.send_bytes(data)
                except Exception:
                    if self.playback_coordinator is not None:
                        self.playback_coordinator.on_client_disconnected(sid)

    async def close(self, code: int = 1000, reason: str = ""):
        pass

class ParceraServer(ParceraAvatarBase):
    def __init__(self):
        super().__init__()
        self.tts_engine_manager = None
        self.stt_engine_manager = None
        self._warmup_task: Optional[asyncio.Task] = None
        self._twitch_task: Optional[asyncio.Task] = None
        self.mic_analyzer: Optional[MicAnalyzer] = None
        self.engine_errors: dict[str, str] = {}
        self.mic_turn_deadline = 0.0
        self.reload_generation = 0  # only the newest settings save is applied
        self.pending_engines: set = set()  # started by a switch and not yet stopped
        self.applied_engines: dict = {}    # saved engine settings last acted on, per role
        self.failed_engines: dict = {}     # (those settings, why) when acting on them failed
        # Held while starting, stopping or replacing an engine.
        self.engine_lock = asyncio.Lock()

        # Interaction Controller (Orchestrates the pipeline)
        self.controller = InteractionController(self, self.config)
        self.playback_coordinator = PlaybackCoordinator()
        self._tts_ws: Optional[WsSender] = None
        self._tts_client_id: Optional[str] = None
        self.twitch_tts_service = TwitchTTSService(self)
        self.twitch_service = TwitchService(self)
        self.twitch_overlay_service = TwitchOverlayService(self)

        # Teacher LLM for Training
        class TeacherLLM:
            def __init__(self, server):
                self.server = server
            async def generate(self, prompt: str) -> str:
                # Use a universal way to get response from any aiavatar LLM component
                logger.info(f"TeacherLLM: Processing knowledge using {self.server.llm.__class__.__name__}")
                full_text = ""
                try:
                    messages = [{"role": "user", "content": prompt}]
                    # Note: context_id='teacher_internal' to separate from main chat if needed
                    # We pass max_tokens=2048 to ensure long JSON doesn't get truncated
                    async for response in self.server.llm.get_llm_stream_response(
                        "teacher_internal", "system", messages, max_tokens=2048
                    ):
                        if hasattr(response, "text"):
                            full_text += response.text
                        else:
                            # Fallback for providers that yield raw strings
                            full_text += str(response)
                    
                    if not full_text:
                        logger.warning("TeacherLLM: Empty response generated.")
                    else:
                        logger.debug(f"TeacherLLM: Generated context ({len(full_text)} chars)")
                        
                    return full_text
                except Exception as e:
                    logger.error(f"TeacherLLM generation failed: {e}", exc_info=True)
                    raise ValueError(f"Knowledge processing failed: {e}. Make sure a model is loaded if using LocalBrain.")

        self.training_service = TrainingService(self.config, teacher_llm=TeacherLLM(self))

        # Track current providers for hot-swapping
        self.current_stt_provider = self.config.get("stt", {}).get("provider", "speech_cpp")
        self.current_tts_provider = self.config.get("tts", {}).get("provider", "speech_cpp")
        self.current_llm_provider = self.config.get("llm", {}).get("provider", "gemini")
        self.current_llm_hash = json.dumps(self.config.get("llm", {}), sort_keys=True)

        # Redirect all side-effect databases and files to writable directory
        db_path = os.path.join(self.config.app_data_dir, "aiavatar.db")
        voices_dir = os.path.join(self.config.app_data_dir, "voices")
        os.makedirs(voices_dir, exist_ok=True)

        session_state_manager = SQLiteSessionStateManager(db_path=db_path)
        performance_recorder = SQLitePerformanceRecorder(db_path=db_path)

        self.aiavatar_server = AIAvatarWebSocketServer(
            llm=self.llm,
            stt=self.stt,
            vad=self.vad,
            tts=self.tts,
            session_state_manager=session_state_manager,
            performance_recorder=performance_recorder,
            voice_recorder_dir=voices_dir,
            merge_request_threshold=self.config.get("merge_request_threshold", 0.6),
            debug=self.config.verbose,
            voice_recorder_enabled=False
        )

        # Attach response callback; STT recognition is handled exclusively by MicAnalyzer.
        # Do NOT set on_recognized_callback here — stt.recognize() would call it internally,
        # causing a double on_recognized invocation alongside the explicit call in _handle_stt_audio.
        self.aiavatar_server.on_response(self.controller.on_response)

        async def _on_ws_request(request):
            if request.type == "playback_done":
                meta = request.metadata or {}
                utterance_id = meta.get("utterance_id")
                if utterance_id:
                    self.playback_coordinator.notify_done(str(utterance_id), request.session_id)

        async def _on_ws_disconnect(session_data):
            sid = getattr(session_data, "id", None)
            if sid:
                self.playback_coordinator.on_client_disconnected(sid)

        self.aiavatar_server.on_request(_on_ws_request)
        self.aiavatar_server.on_disconnect(_on_ws_disconnect)

        # Initial sync
        self._sync_to_server()

        self.apply_runtime_config()

    async def on_recognized(self, session_id, text, is_filtered=False):
        """Legacy delegate for backward compatibility or direct calls."""
        await self.controller.on_recognized(session_id, text, is_filtered)

    async def on_response(self, aiavatar_response, sts_response):
        """Legacy delegate for backward compatibility or direct calls."""
        await self.controller.on_response(aiavatar_response, sts_response)

    def reload_stt(self):
        """Re-initialize STT component. Useful after a model is downloaded or settings change."""
        logger.info("Reloading STT component...")
        old_stt = getattr(self, "stt", None)
        old_wrapped = getattr(old_stt, "wrapped", None)
        # Refresh config to pick up any changes
        self.config.refresh()
        self.stt = self.factory.build_stt(is_busy_handler=self._is_ai_busy_check)
        self.current_stt_provider = self.config.get("stt", {}).get("provider", "speech_cpp")
        self._sync_to_server()
        if old_wrapped is not None and hasattr(old_wrapped, "close"):
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(old_wrapped.close())
            except RuntimeError:
                pass
        logger.info(f"STT reloaded. New type: {type(self.stt).__name__}")

    async def reload_llm(self):
        """Re-initialize LLM component and update avatar references."""
        new_provider = self.config.llm.provider
        logger.info(f"Reloading LLM component (New provider: {new_provider})...")
        
        # Refresh factory config and rebuild LLM
        self.config.refresh()
        self.llm = self.factory.build_llm()
        
        self.current_llm_provider = new_provider
        self.current_llm_hash = json.dumps(self.config.get("llm", {}), sort_keys=True)
        self._sync_to_server()
        
        # Trigger warmup for local LLM
        if hasattr(self.llm, "warmup"):
            asyncio.create_task(self.llm.warmup())
            
        logger.info(f"LLM reloaded: {type(self.llm).__name__}")

    @staticmethod
    def is_ai_playback_session(session_id: str) -> bool:
        return session_id == "parcera-session" or session_id.startswith("obs-ai-")

    def get_ai_playback_clients(self) -> List[Tuple[str, Any]]:
        """Return connected AI playback clients (excludes lipsync/user/internal bridges)."""
        websockets = getattr(self.aiavatar_server, "websockets", {}) or {}
        return [
            (sid, ws)
            for sid, ws in websockets.items()
            if self.is_ai_playback_session(sid)
        ]

    def get_primary_ai_client(self) -> Optional[Tuple[str, Any]]:
        """Return a single preferred AI client for fallback Twitch TTS playback.

        Priority: Tauri AI window (`parcera-session`) > OBS AI browser source (`obs-ai-*`).
        """
        clients = self.get_ai_playback_clients()
        if not clients:
            return None
        for sid, ws in clients:
            if sid == "parcera-session":
                return (sid, ws)
        return clients[0]

    async def _broadcast_json(self, data: dict) -> None:
        """Broadcast a JSON message to all real WebSocket clients (skip internal bridges)."""
        for sid, ws in list(self.aiavatar_server.websockets.items()):
            if sid != TWITCH_SESSION_ID:
                try:
                    await ws.send_json(data)
                except Exception:
                    self.playback_coordinator.on_client_disconnected(sid)

    def _sync_to_server(self):
        """Update components and specific settings on the server instance (useful after hot-swapping)."""
        # Register/Ensure an internal bridge for Twitch responses
        self.aiavatar_server.websockets[TWITCH_SESSION_ID] = InternalWebSocket(
            self.aiavatar_server,
            playback_coordinator=self.playback_coordinator,
        )
        # aiavatar only delivers to sessions it saw start; the bridge never sends that message.
        twitch_session = WebSocketSessionData()
        twitch_session.id = TWITCH_SESSION_ID
        self.aiavatar_server.sessions[TWITCH_SESSION_ID] = twitch_session

        self.aiavatar_server.llm = self.llm
        self.aiavatar_server.stt = self.stt
        self.aiavatar_server.tts = self.tts
        self.aiavatar_server.vad = self.vad
        # The pipeline holds its own references; replies come from these.
        if hasattr(self.aiavatar_server, "sts") and self.aiavatar_server.sts is not None:
            self.aiavatar_server.sts.llm = self.llm
            self.aiavatar_server.sts.tts = self.tts

    def apply_runtime_config(self):
        """Apply non-structural settings (prompts, thresholds) to current components."""
        if hasattr(self.llm, "system_prompt"):
            self.llm.system_prompt = self.config.full_system_prompt

        vad_cfg = self.config.get("vad", {})
        if hasattr(self.vad, "volume_db_threshold"):
            new_threshold = vad_cfg.get("volume_db_threshold", -20.0)
            self.vad.volume_db_threshold = new_threshold
        if hasattr(self.vad, "silence_duration_threshold"):
            self.vad.silence_duration_threshold = vad_cfg.get("silence_duration_threshold", 0.4)
        if hasattr(self.vad, "max_duration"):
            self.vad.max_duration = vad_cfg.get("max_duration", 15.0)

        # merge_request_threshold (STS pipeline)
        sts = getattr(self.aiavatar_server, "sts", None)
        if sts and hasattr(sts, "merge_request_threshold"):
            sts.merge_request_threshold = self.config.get("merge_request_threshold", 0.6)

        # mic_device_id: restart MicAnalyzer only if device actually changed
        if self.mic_analyzer:
            _apply_vad_settings(self.mic_analyzer, vad_cfg)
            self.mic_analyzer.set_muted(vad_cfg.get("start_muted", False))
            new_device = self.config.get("app", {}).get("mic_device_id") or None
            normalized = None if (not new_device or new_device == "default") else new_device
            if normalized != self.mic_analyzer._mic_device:
                _reopen_microphone(self.mic_analyzer, new_device)

        # Update STT filters
        if hasattr(self.stt, "response_filter") and self.stt.response_filter:
            stt_cfg = self.config.get("stt", {})
            self.stt.response_filter.update_config(
                force_keywords=self.config.get("force_keywords"),
                ignore_sentences=stt_cfg.get("ignore_sentences"),
                sensitivity=self.config.get("response_sensitivity"),
                presets=self.config.get("sensitivity_presets")
            )

        # Sync Twitch Client
        try:
            asyncio.get_running_loop().create_task(self.twitch_service.sync_client())
        except RuntimeError:
            # Skip if no loop is running
            pass


# ─── Initialization ─────────────────────────────────────────

load_dotenv()
load_dotenv(".env.config_path", override=True)
register_env_secrets()

parcera_server = ParceraServer()


def _get_server():
    """Accessor for routers to reference the global server instance."""
    return parcera_server


async def handle_mic_audio(server: ParceraServer, audio_data: bytes) -> None:
    """Run one utterance from the microphone through STT, LLM, TTS and playback."""

    def muted() -> bool:
        return bool(server.mic_analyzer and server.mic_analyzer.muted)

    # Each utterance runs in its own task, so every line it logs carries this id.
    current_uid.set(uuid.uuid4().hex[:12])
    if mic_is_blocked(server):
        log_ignored(IgnoreReason.AI_BUSY)
        return
    # From here until the reply has played, the microphone is closed.
    server.mic_turn_deadline = time.monotonic() + MIC_TURN_LIMIT_SEC
    started = time.monotonic()
    try:
        if muted():
            log_ignored(IgnoreReason.MUTED)
            return
        result = await server.stt.recognize("parcera-mic-session", audio_data)
        if not result.text:
            return  # the recognizer wrapper logged why
        # Mute may have been pressed while STT was running; the text is not recorded.
        if muted():
            log_ignored(IgnoreReason.MUTED)
            return

        text = result.text
        recognized = time.monotonic()
        logger.info(f"MicAnalyzer STT recognized: '{text}'")

        # Use the standard AI session so thinking/response signals reach the UI
        session_id = "parcera-session"
        accepted = await server.controller.on_recognized(session_id, text, send_thinking=False)
        if not accepted:
            return

        coord = server.playback_coordinator
        ticket = coord.reserve("ai")
        utterance_id = ticket.utterance_id
        logger.debug(f"Playback ticket {utterance_id}")
        try:
            await server._broadcast_json({
                "type": "thinking",
                "session_id": session_id,
                "text": text,
                "utterance_id": utterance_id,
            })

            # Invoke STS pipeline (LLM → TTS) and collect chunks before playback slot
            chunks = []
            audio_ready = []  # (time, wav) per spoken sentence
            first_sent = None
            try:
                async with asyncio.timeout(AI_TURN_TIMEOUT_SEC):
                    async for r in server.aiavatar_server.sts.invoke(
                        STSRequest(text=text, session_id=session_id)
                    ):
                        chunks.append(r)
                        if r.audio_data:
                            audio_ready.append((time.monotonic(), r.audio_data))
                            coord.add_audio_duration(ticket, r.audio_data)
            except TimeoutError:
                await server._broadcast_json(
                    {"type": "error", "session_id": session_id, "utterance_id": utterance_id}
                )
                raise
            all_ready = time.monotonic()
            # Read now: a turn started while this one waits or plays resets the flag.
            llm_model = _answering_model(server.llm)

            if not await coord.wait_turn(ticket):
                return

            has_audio = any(bool(r.audio_data) for r in chunks)
            ack_ids = [sid for sid, _ in server.get_ai_playback_clients()] if has_audio else []
            if ack_ids:
                coord.begin_playback(ticket, ack_ids)

            for r in chunks:
                msg: dict = {"type": r.type, "text": r.text, "utterance_id": utterance_id}
                if r.audio_data:
                    msg["audio_data"] = base64.b64encode(r.audio_data).decode()
                await server._broadcast_json(msg)
                if r.audio_data:
                    first_sent = first_sent or time.monotonic()
                if r.type == "final":
                    await server.controller.on_response(_STSResponseAdapter(session_id), r)

            if first_sent is not None:
                try:
                    _log_turn_timing(
                        server, started, recognized, audio_ready, all_ready, first_sent,
                        ticket.active_at, llm_model,
                    )
                except Exception:
                    # A measurement must not cut the turn short.
                    logger.warning("Reply timing could not be logged.", exc_info=True)

            if ack_ids:
                await coord.wait_playback_done(ticket)
        finally:
            coord.finish_ticket(ticket)
    except Exception as e:
        logger.error(f"MicAnalyzer STT error: {e!r}", exc_info=True)
    finally:
        server.mic_turn_deadline = 0.0


def _streaming_gaps(audio_ready: list, turn_granted: float) -> tuple:
    """(total, longest) silence between sentences had each been sent once ready."""
    total = longest = 0.0
    end = None
    for ready, wav in audio_ready:
        length = calculate_wav_duration_seconds(wav, default_sec=-1.0)
        if length < 0:
            return None, None
        start = max(ready, turn_granted)
        if end is not None:
            gap = max(0.0, start - end)
            total += gap
            longest = max(longest, gap)
            start = max(start, end)
        end = start + length
    return total, longest


def _answering_model(llm) -> str:
    """The wrapper passes attributes through to the primary, even when the fallback answered."""
    if getattr(llm, "_active_turn_is_secondary", False) is True:
        llm = llm.secondary
    return str(getattr(llm, "model", ""))


def _log_turn_timing(
    server, started: float, recognized: float, audio_ready: list, all_ready: float,
    first_sent: float, turn_granted: float, llm_model: str,
) -> None:
    """One line per spoken reply, in seconds from the VAD flush of the utterance.

    `streaming_gain_sec` is how much sooner the first audio could have gone out had
    it been sent as soon as it was ready, and the gaps are the silence that would
    have caused. Time behind comment read-aloud is excluded from both.
    """
    first_ready = audio_ready[0][0]
    gain = max(0.0, first_sent - max(first_ready, turn_granted))
    gap_total, gap_max = _streaming_gaps(audio_ready, turn_granted)
    data = {
        "stt_sec": recognized - started,
        "first_audio_ready_sec": first_ready - started,
        "all_audio_ready_sec": all_ready - started,
        "first_audio_sent_sec": first_sent - started,
        "streaming_gain_sec": gain,
    }
    log_event(
        logging.getLogger("parcera.timing"),
        "trace",
        f"Reply timing: first audio ready {data['first_audio_ready_sec']:.2f}s, "
        f"sent {data['first_audio_sent_sec']:.2f}s, streaming would gain {gain:.2f}s"
        + ("" if gap_total is None else f" with {gap_total:.2f}s of gaps (longest {gap_max:.2f}s)"),
        visible=False,
        **{key: round(value, 3) for key, value in data.items()},
        streaming_gap_total_sec=None if gap_total is None else round(gap_total, 3),
        streaming_gap_max_sec=None if gap_max is None else round(gap_max, 3),
        audio_chunks=len(audio_ready),
        llm_model=llm_model,
        tts=type(server.tts).__name__,
    )


def mic_is_blocked(server: ParceraServer) -> bool:
    """True while a turn is being transcribed, answered or played (PRD "First-Wins")."""
    return (
        time.monotonic() < server.mic_turn_deadline
        or server.playback_coordinator.ai_occupied()
    )


async def start_tts_engine(server: ParceraServer) -> None:
    if server.tts_engine_manager:
        return  # a settings change got there first
    tts_cfg = server.config.settings.get("tts", {})
    provider = tts_cfg.get("provider", "speech_cpp")
    provider_cfg = tts_cfg.get("providers", {}).get(provider, {})

    if provider == "speech_cpp":
        status = get_speech_status(provider_cfg, required_models=[DEFAULT_TTS_MODEL])
        if not status["ready"]:
            logger.warning(
                "speech.cpp binary or model is not installed yet; skipping auto-start. "
                "Install it from Settings -> Setup."
            )
            return
    manager = build_tts_engine_manager(provider, provider_cfg)
    note_saved_engine(server, "tts")
    if manager is not None:
        server.tts_engine_manager = manager
        await manager.start()
        server.current_tts_provider = provider


async def start_stt_engine(server: ParceraServer) -> None:
    if server.stt_engine_manager:
        return  # a settings change got there first
    stt_cfg = server.config.settings.get("stt", {})
    provider = stt_cfg.get("provider", "speech_cpp")
    provider_cfg = stt_cfg.get("providers", {}).get(provider, {})
    if provider != "speech_cpp":
        return

    model_spec = provider_cfg.get("model_spec") or DEFAULT_STT_MODEL
    status = get_speech_status(provider_cfg, required_models=[model_spec])
    if not status["ready"]:
        logger.warning(
            f"speech.cpp binary or STT model '{model_spec}' is not installed yet; skipping auto-start. "
            "Install it from Settings -> Setup."
        )
        return
    manager = build_stt_engine_manager(provider, provider_cfg)
    note_saved_engine(server, "stt")
    if manager is not None:
        server.stt_engine_manager = manager
        await manager.start()
        server.current_stt_provider = provider


def _apply_vad_settings(mic: MicAnalyzer, vad_cfg: dict) -> None:
    mic.set_threshold_db(vad_cfg.get("volume_db_threshold", -20.0))
    mic.set_timing(
        silence_sec=float(vad_cfg.get("silence_duration_threshold") or 0.4),
        max_sec=float(vad_cfg.get("max_duration") or 15.0),
    )
    mic.set_engine(vad_cfg.get("engine", "energy"), bool(vad_cfg.get("shadow_silero", False)))


def _reopen_microphone(mic: MicAnalyzer, device: Optional[str]) -> bool:
    logger.info(f"MicAnalyzer: device changed to {device or 'default'!r}, restarting...")
    mic.stop()
    mic.set_mic_device(device)
    return mic.start()


async def start_microphone(server: ParceraServer) -> None:
    """Start Python-side audio capture (STT + OBS lipsync broadcast)."""
    settings = server.config.settings
    vad_cfg = settings.get("vad", {})

    mic = MicAnalyzer(asyncio.get_running_loop())
    mic.set_broadcast_callback(server._broadcast_json)
    mic.set_stt_callback(functools.partial(handle_mic_audio, server))
    mic.set_busy_gate(functools.partial(mic_is_blocked, server))
    _apply_vad_settings(mic, vad_cfg)
    mic.set_muted(vad_cfg.get("start_muted", False))
    device = settings.get("app", {}).get("mic_device_id")
    mic.set_mic_device(device)
    # Opening the device blocks while macOS shows its permission prompt.
    opened = await asyncio.to_thread(mic.start)
    server.mic_analyzer = mic
    # Settings may have been reloaded while the device was opening.
    current = server.config.settings
    _apply_vad_settings(mic, current.get("vad", {}))
    mic.set_muted(current.get("vad", {}).get("start_muted", False))
    if current.get("app", {}).get("mic_device_id") != device:
        opened = _reopen_microphone(mic, current.get("app", {}).get("mic_device_id"))
    if opened is False:
        raise RuntimeError("the input device could not be opened")


async def start_runtime(server: ParceraServer) -> None:
    """Start engines and inputs in the background so the API answers even if one fails."""
    server.engine_errors = {}
    for name, start in (("tts", start_tts_engine), ("stt", start_stt_engine)):
        try:
            async with server.engine_lock:
                async with startup_step(f"{name} engine"):
                    await start(server)
        except Exception as e:
            server.engine_errors[name] = str(e)

    try:
        server.apply_runtime_config()
    except Exception as e:
        logger.error(f"Failed to apply runtime config at startup: {e}", exc_info=True)

    server._warmup_task = asyncio.create_task(server.warmup())
    server._twitch_task = asyncio.create_task(server.twitch_service.process_queue())
    try:
        async with startup_step("microphone"):
            await start_microphone(server)
    except RuntimeError:
        pass  # recorded by the step; the rest of the app works without a mic


@asynccontextmanager
async def startup_step(name: str):
    """Record how long a part of startup took, and whether it failed."""
    logger.info(f"Startup: {name} ...")
    started = time.monotonic()
    try:
        yield
    except Exception as e:
        logger.error(f"Startup: {name} failed after {time.monotonic() - started:.2f}s: {e}")
        raise
    logger.info(f"Startup: {name} done in {time.monotonic() - started:.2f}s")


async def stop_engines(server: ParceraServer) -> None:
    managers = set(server.pending_engines)
    managers.update(m for m in (server.tts_engine_manager, server.stt_engine_manager) if m)
    await asyncio.gather(*(m.stop() for m in managers), return_exceptions=True)


async def stop_runtime(server: ParceraServer, startup: asyncio.Task) -> None:
    startup.cancel()
    await asyncio.gather(startup, return_exceptions=True)

    if server.mic_analyzer:
        server.mic_analyzer.stop()
    for task in (server._warmup_task, server._twitch_task):
        if task:
            task.cancel()

    # Engines first: the app may force-kill us if a later step hangs.
    await stop_engines(server)

    await server.twitch_tts_service.close()
    server.twitch_service._stop_stream_poller()
    await server.twitch_overlay_service.close()
    await server.cleanup()
    old_wrapped_stt = getattr(getattr(server, "stt", None), "wrapped", None)
    if old_wrapped_stt is not None and hasattr(old_wrapped_stt, "close"):
        try:
            await old_wrapped_stt.close()
        except Exception:
            pass


def watch_parent(parent_pid: int, shutdown) -> None:
    """Block until the app that spawned us is gone, then shut down."""
    while os.getppid() == parent_pid:
        time.sleep(1)
    shutdown()


def _shutdown_orphaned_server() -> None:
    logger.warning("The app is gone; shutting down.")
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(FORCED_EXIT_SEC)
    os._exit(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Server is ready and warming up Gemini...")
    startup = asyncio.create_task(start_runtime(parcera_server))
    yield
    try:
        await stop_runtime(parcera_server, startup)
        logger.info("Server stopped.")
    finally:
        # uvicorn re-raises the stop signal afterwards, which skips atexit.
        flush_logs()



# ─── FastAPI App ─────────────────────────────────────────────

app = FastAPI(lifespan=lifespan)

from starlette.websockets import WebSocketDisconnect

class WebSocketDisconnectMiddleware:
    """ASGI middleware that catches WebSocketDisconnect to prevent noisy ERROR logs."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            try:
                await self.app(scope, receive, send)
            except WebSocketDisconnect as e:
                logger.info(f"WebSocket disconnected: code={e.code}, reason='{e.reason or ''}'")
        else:
            await self.app(scope, receive, send)

app.add_middleware(WebSocketDisconnectMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    tts_ok = False
    try:
        settings = parcera_server.config.settings
        tts_cfg = settings.get("tts", {})
        provider = tts_cfg.get("provider", "speech_cpp")
        provider_cfg = tts_cfg.get("providers", {}).get(provider, {})
        default_url = "http://127.0.0.1:18080" if provider == "speech_cpp" else "http://127.0.0.1:10101"
        api_url = provider_cfg.get("api_url", default_url).rstrip("/")
        health_path = get_tts_health_path(provider, provider_cfg)

        async with httpx.AsyncClient() as client:
            res = await client.get(f"{api_url}{health_path}", timeout=1.0)
            tts_ok = res.status_code == 200
    except Exception:
        pass
    health = {"status": "ok", "tts_engine": tts_ok}
    if parcera_server.engine_errors:
        health["engine_errors"] = parcera_server.engine_errors
    return health


# Register routers
app.include_router(create_config_router(_get_server))
app.include_router(create_tts_router(_get_server))
app.include_router(create_speech_router(_get_server))
app.include_router(create_twitch_router(_get_server))
app.include_router(create_model_router(_get_server))
app.include_router(create_training_router(_get_server))
app.include_router(parcera_server.aiavatar_server.get_websocket_router())


@app.websocket("/ws/tts")
async def twitch_tts_websocket(websocket: WebSocket):
    """Dedicated single-client WebSocket for reading comments aloud in OBS."""
    await websocket.accept()
    cid = f"obs-tts:{uuid.uuid4().hex}"
    prev = parcera_server._tts_ws
    prev_cid = parcera_server._tts_client_id
    sender = WsSender(websocket)
    parcera_server._tts_ws = sender
    parcera_server._tts_client_id = cid
    if prev is not None:
        await prev.close(code=4000, reason="replaced")
        if prev_cid:
            parcera_server.playback_coordinator.on_client_disconnected(prev_cid)
    logger.info("OBS TTS WebSocket connected (%s).", cid)
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except Exception:
                continue
            if data.get("type") == "playback_done":
                utterance_id = data.get("utterance_id")
                if utterance_id:
                    parcera_server.playback_coordinator.notify_done(str(utterance_id), cid)
    except WebSocketDisconnect:
        pass
    finally:
        if parcera_server._tts_ws is sender:
            parcera_server._tts_ws = None
            parcera_server._tts_client_id = None
            parcera_server.playback_coordinator.on_client_disconnected(cid)
            parcera_server.twitch_overlay_service.reader_freed()
            logger.info("OBS TTS WebSocket disconnected (%s).", cid)


@app.websocket("/ws/comments")
async def twitch_comments_websocket(websocket: WebSocket):
    """Broadcast WebSocket for OBS comment viewer browser sources."""
    await websocket.accept()
    overlay = parcera_server.twitch_overlay_service
    overlay.add_comment_client(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        overlay.remove_comment_client(websocket)


@app.websocket("/ws/events")
async def twitch_events_websocket(websocket: WebSocket):
    """Broadcast WebSocket for OBS event card browser sources."""
    await websocket.accept()
    overlay = parcera_server.twitch_overlay_service
    overlay.add_event_client(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        overlay.remove_event_client(websocket)


if __name__ == "__main__":
    import uvicorn
    config_path = os.environ.get("PARCERA_CONFIG_PATH", "configs/settings.default.yaml")
    settings = load_config_file(config_path)
    port = settings.get("app", {}).get("port", DEFAULT_UVICORN_PORT)
    parent_pid = os.environ.get("PARCERA_PARENT_PID")
    if parent_pid:
        threading.Thread(
            target=watch_parent, args=(int(parent_pid), _shutdown_orphaned_server), daemon=True
        ).start()
    # Without a limit, shutdown can wait forever on open WebSocket connections.
    uvicorn.run(
        app,
        host=DEFAULT_UVICORN_HOST,
        port=port,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SEC,
        log_config=None,  # keep our handlers
    )
