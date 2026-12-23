"""Apply provider changes to a running server.

A new engine is started before the old one is touched, so a switch that fails
leaves the voice or recognizer that was working. When both use the same port the
old one has to stop first, and is started again if the new one does not come up.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from core.engine import (
    DEFAULT_TTS_URLS,
    TTSEngineManager,
    build_stt_engine_manager,
    build_tts_engine_manager,
    get_tts_health_path,
)
from core.speech_runtime import DEFAULT_STT_MODEL, DEFAULT_TTS_MODEL, get_speech_status

logger = logging.getLogger(__name__)

# Providers served from this machine, with the address their client connects to by default.
LOCAL_URLS = {
    **{("tts", provider): url for provider, url in DEFAULT_TTS_URLS.items()},
    ("stt", "speech_cpp"): "http://127.0.0.1:18081",
}


def _configured(server: Any, role: str) -> tuple[str, dict]:
    root = server.config.get(role, {})
    provider = root.get("provider", "speech_cpp")
    return provider, root.get("providers", {}).get(provider, {})


def _build(role: str, provider: str, provider_cfg: dict) -> Any:
    builder = build_tts_engine_manager if role == "tts" else build_stt_engine_manager
    return builder(provider, provider_cfg)


def _model_of(role: str, provider_cfg: dict) -> str:
    if role == "tts":
        return DEFAULT_TTS_MODEL
    return provider_cfg.get("model_spec") or DEFAULT_STT_MODEL


def _signature(manager: Any):
    """What an engine was, or would be, started with."""
    if manager is None:
        return None
    return (manager.engine_path, manager.api_url, manager.health_path, manager.args, manager.env)


def _endpoint(url: str) -> tuple:
    """Host and port, so that two spellings of this machine count as one."""
    parsed = urlparse(url)
    host = "127.0.0.1" if parsed.hostname in ("localhost", "::1") else parsed.hostname
    return host, parsed.port


def _saved_key(server: Any, role: str) -> tuple:
    provider, provider_cfg = _configured(server, role)
    return _signature(_build(role, provider, provider_cfg)), provider_cfg.get("api_url")


def note_saved_engine(server: Any, role: str) -> None:
    """Remember the saved engine settings that are being acted on.

    A later save that leaves them alone (a mute toggle reloads everything) then
    neither retries a failed change nor undoes arguments applied before saving.
    """
    server.applied_engines[role] = _saved_key(server, role)
    if role in server.failed_engines:
        del server.failed_engines[role]


async def _model_ready(role: str, provider_cfg: dict) -> bool:
    status = await asyncio.to_thread(get_speech_status, provider_cfg, [_model_of(role, provider_cfg)])
    return status["ready"]


async def _require_model(role: str, provider_cfg: dict) -> None:
    if not await _model_ready(role, provider_cfg):
        raise RuntimeError(f"speech.cpp のモデル {_model_of(role, provider_cfg)} が未導入です")


async def _answers(api_url: str, health_path: str) -> bool:
    return await TTSEngineManager("", api_url, health_path=health_path).is_running()


async def _start(server: Any, manager: Any) -> None:
    # Listed until stopped, so that quitting mid-switch leaves no engine behind.
    server.pending_engines.add(manager)
    try:
        await manager.start()
    except BaseException:  # including a cancelled request
        await _stop(server, manager)
        raise


async def _stop(server: Any, manager: Any) -> None:
    await manager.stop()
    server.pending_engines.discard(manager)


async def _bring_up(server: Any, role: str, provider: str, provider_cfg: dict, manager: Any) -> Any:
    """Have `manager`, or an engine the user runs, answering for `provider`.

    Returns the previous manager if it is still to be stopped.
    """
    old = getattr(server, f"{role}_engine_manager", None)
    url = LOCAL_URLS.get((role, provider))
    if url:
        url = provider_cfg.get("api_url", url).rstrip("/")
    if old is not None:
        server.pending_engines.add(old)
    target = manager.api_url if manager is not None else url
    stopped_first = old is not None and target is not None and _endpoint(old.api_url) == _endpoint(target)
    if stopped_first:
        await _stop(server, old)
    try:
        if manager is not None:
            await _start(server, manager)
        elif url and not await _answers(url, get_tts_health_path(provider, provider_cfg)):
            raise RuntimeError(f"{url} でエンジンが応答しません")
    except Exception:
        if stopped_first:
            try:
                await _start(server, old)
            except Exception as e:
                logger.error(f"Could not restart the previous {role.upper()} engine: {e}")
        raise
    return None if stopped_first else old


async def switch_tts(server: Any, provider_cfg: Optional[dict] = None) -> None:
    """Move to the configured TTS provider. Call with `server.engine_lock` held."""
    provider, configured = _configured(server, "tts")
    provider_cfg = configured if provider_cfg is None else provider_cfg
    # Both are built before anything is awaited: a newer save may change the settings meanwhile.
    client = server.factory.build_tts()
    manager = _build("tts", provider, provider_cfg)
    note_saved_engine(server, "tts")
    key = _saved_key(server, "tts")
    try:
        if provider == "speech_cpp":
            await _require_model("tts", provider_cfg)
        replaced = await _bring_up(server, "tts", provider, provider_cfg, manager)
    except Exception as e:
        server.failed_engines["tts"] = (key, str(e))
        raise

    old_client = server.tts
    server.tts, server.tts_engine_manager = client, manager
    server.current_tts_provider = provider
    server.engine_errors.pop("tts", None)
    server._sync_to_server()
    await _close(old_client)
    if replaced is not None:
        await _stop(server, replaced)


async def switch_stt(server: Any, provider_cfg: Optional[dict] = None) -> None:
    """Move to the configured STT provider. Call with `server.engine_lock` held."""
    provider, configured = _configured(server, "stt")
    provider_cfg = configured if provider_cfg is None else provider_cfg
    manager = _build("stt", provider, provider_cfg) if provider == "speech_cpp" else None
    note_saved_engine(server, "stt")
    key = _saved_key(server, "stt")
    try:
        if provider == "speech_cpp":
            await _require_model("stt", provider_cfg)
        replaced = await _bring_up(server, "stt", provider, provider_cfg, manager)
    except Exception as e:
        server.failed_engines["stt"] = (key, str(e))
        raise

    server.stt_engine_manager = manager
    server.engine_errors.pop("stt", None)
    server.reload_stt()
    # What the engine was started for. If the settings moved on meanwhile, the
    # save that moved them is next in line and sees the difference.
    server.current_stt_provider = provider
    if replaced is not None:
        await _stop(server, replaced)


async def _engine_outdated(server: Any, role: str) -> bool:
    """For the provider already in use: is its engine missing, broken or set up differently?"""
    if role in server.engine_errors:
        return True
    provider, provider_cfg = _configured(server, role)
    wanted = _build(role, provider, provider_cfg)
    running = getattr(server, f"{role}_engine_manager", None)
    if running is None:
        if role in server.failed_engines:
            return True  # nothing would be stopped, so trying again costs nothing
        if wanted is None:
            return False
        # Nothing downloaded yet is for the setup card to handle, not an error on every save.
        return provider != "speech_cpp" or await _model_ready(role, provider_cfg)

    if _signature(wanted) == _signature(running):
        return False
    return not (role in server.applied_engines and server.applied_engines[role] == _saved_key(server, role))


def _raise_if_still_failed(server: Any, role: str) -> None:
    """A change that failed stays unapplied: keep the client that matches the running engine."""
    if role in server.failed_engines:
        key, message = server.failed_engines[role]
        if key == _saved_key(server, role):
            raise RuntimeError(message)


async def _close(client: Any) -> None:
    if client is None or not hasattr(client, "close"):
        return
    try:
        await client.close()
    except Exception as e:
        logger.warning(f"Failed to close previous TTS client: {e}")


async def apply_providers(server: Any) -> Dict[str, str]:
    """Bring LLM, TTS and STT in line with the settings; returns what failed."""
    errors: Dict[str, str] = {}

    async def attempt(role: str, change) -> None:
        try:
            await change()
        except Exception as e:
            logger.error(f"Could not apply the {role.upper()} settings: {e}")
            errors[role] = str(e)

    async def apply_tts() -> None:
        if (_configured(server, "tts")[0] != server.current_tts_provider
                or await _engine_outdated(server, "tts")):
            await switch_tts(server)
            return
        _raise_if_still_failed(server, "tts")
        # Voice, style and codec edits for the engine already running.
        old = server.tts
        server.tts = server.factory.build_tts()
        server._sync_to_server()
        await _close(old)

    async def apply_stt() -> None:
        if (_configured(server, "stt")[0] != server.current_stt_provider
                or await _engine_outdated(server, "stt")):
            await switch_stt(server)
            return
        _raise_if_still_failed(server, "stt")
        server.reload_stt()

    llm_cfg = server.config.get("llm", {})
    if json.dumps(llm_cfg, sort_keys=True) != server.current_llm_hash:
        await attempt("llm", server.reload_llm)
    await attempt("tts", apply_tts)
    await attempt("stt", apply_stt)

    return errors


async def apply_latest(server: Any) -> Optional[Dict[str, str]]:
    """Wait for engine work in progress, then apply. None if a newer save took over."""
    server.reload_generation += 1
    generation = server.reload_generation
    async with server.engine_lock:
        if generation != server.reload_generation:
            return None
        return await apply_providers(server)
