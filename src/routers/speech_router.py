"""API router for managing the shared speech.cpp runtime (binary + TTS/STT models)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Optional


class SpeechStartRequest(BaseModel):
    args: Optional[List[str]] = None

from core.engine import build_stt_engine_manager, build_tts_engine_manager
from core.engine_switch import note_saved_engine, switch_stt, switch_tts
from core.speech_setup import speech_setup_status, with_engine_state
from core.speech_runtime import (
    DEFAULT_SPEECH_CPP_VERSION,
    DEFAULT_STT_MODEL,
    DEFAULT_TTS_MODEL,
    default_speech_binary_path,
    default_speech_models_dir,
    get_speech_status,
    install_speech_binary,
    pull_speech_model,
    remove_speech_binary,
    remove_speech_model,
    validate_model_spec,
)

logger = logging.getLogger(__name__)

# Single-flight guard so concurrent TTS/STT downloads cannot corrupt shared bin/models dirs.
_INSTALL_LOCK = threading.Lock()
_SPEECH_START_LOCK = asyncio.Lock()


def _resolve_paths(provider_cfg: dict) -> tuple[Path, Path]:
    bin_raw = provider_cfg.get("engine_path")
    model_raw = provider_cfg.get("model_dir")
    bin_path = Path(os.path.expanduser(bin_raw)) if bin_raw else default_speech_binary_path()
    model_dir = Path(os.path.expanduser(model_raw)) if model_raw else default_speech_models_dir()
    return bin_path, model_dir


async def _switch(switch, server, role: str, provider_cfg: dict) -> None:
    try:
        await switch(server, provider_cfg)
    except Exception as e:
        server.engine_errors[role] = str(e)
        raise HTTPException(status_code=500, detail=str(e))


def create_speech_router(get_server):
    router = APIRouter(prefix="/speech", tags=["SpeechRuntime"])

    @router.get("/setup")
    async def speech_setup():
        """What the chosen providers still need; drives the first-run setup card."""
        server = get_server()
        status = await asyncio.to_thread(speech_setup_status, server.config.settings)
        return with_engine_state(status, server, installing=_INSTALL_LOCK.locked())

    @router.get("/status")
    async def speech_status(model: str = DEFAULT_TTS_MODEL):
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        try:
            spec = validate_model_spec(model)
            return await asyncio.to_thread(get_speech_status, provider_cfg, [spec])
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.get("/install")
    async def speech_install_sse(model: str = DEFAULT_TTS_MODEL, version: Optional[str] = None):
        """Download speech.cpp binary (if missing) and requested model (if missing) over SSE."""
        try:
            spec = validate_model_spec(model)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        # The STT model goes where the STT settings will look for it.
        stt_cfg = server.config.settings.get("stt", {}).get("providers", {}).get("speech_cpp", {})
        if spec != DEFAULT_TTS_MODEL and spec == (stt_cfg.get("model_spec") or DEFAULT_STT_MODEL):
            provider_cfg = stt_cfg
        bin_path, model_dir = _resolve_paths(provider_cfg)
        target_version = version or DEFAULT_SPEECH_CPP_VERSION

        async def event_stream() -> AsyncIterator[str]:
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue[Optional[dict]] = asyncio.Queue()

            def emit(payload: dict) -> None:
                loop.call_soon_threadsafe(queue.put_nowait, payload)

            def _worker() -> None:
                if not _INSTALL_LOCK.acquire(blocking=False):
                    emit({
                        "step": "error",
                        "progress": -1,
                        "status": "error",
                        "error": "Another speech.cpp download is already in progress.",
                    })
                    loop.call_soon_threadsafe(queue.put_nowait, None)
                    return
                try:
                    status = get_speech_status(provider_cfg, required_models=[spec])
                    if not status["binary_installed"]:
                        install_speech_binary(
                            dest_path=bin_path,
                            version=target_version,
                            on_progress=emit,
                        )
                    else:
                        emit({"step": "binary", "progress": 100, "message": "Binary already installed"})

                    status_after_bin = get_speech_status(provider_cfg, required_models=[spec])
                    model_entry = next(
                        (m for m in status_after_bin["models"] if m["name"] == spec),
                        None,
                    )
                    if not model_entry or not model_entry["installed"]:
                        pull_speech_model(
                            model_spec=spec,
                            binary_path=bin_path,
                            model_dir=model_dir,
                            on_progress=emit,
                        )
                    else:
                        emit({"step": "model", "model": spec, "progress": 100, "message": f"Model {spec} already installed"})

                    emit({"step": "done", "progress": 100, "status": "complete", "model": spec})
                except Exception as e:
                    logger.error(f"speech.cpp install error: {e}")
                    emit({"step": "error", "progress": -1, "status": "error", "error": str(e)})
                finally:
                    _INSTALL_LOCK.release()
                    loop.call_soon_threadsafe(queue.put_nowait, None)

            thread = threading.Thread(target=_worker, daemon=True)
            thread.start()

            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.post("/start")
    async def speech_start(req: Optional[SpeechStartRequest] = Body(default=None)):
        """Start (or restart) the managed speech.cpp TTS server if configured as active TTS."""
        async with _SPEECH_START_LOCK, get_server().engine_lock:
            server = get_server()
            tts_cfg = server.config.settings.get("tts", {})
            provider_cfg = dict(tts_cfg.get("providers", {}).get("speech_cpp", {}))
            if req and req.args is not None:
                provider_cfg["args"] = list(req.args)
            status = await asyncio.to_thread(get_speech_status, provider_cfg, [DEFAULT_TTS_MODEL])
            if not status["ready"]:
                raise HTTPException(status_code=400, detail="speech.cpp binary or model is not installed.")
            if tts_cfg.get("provider") != "speech_cpp":
                return {"started": False, "reason": "speech_cpp is not the active TTS provider"}
            if server.current_tts_provider != "speech_cpp":
                await _switch(switch_tts, server, "tts", provider_cfg)
                return {"started": True}
            if server.tts_engine_manager:
                await server.tts_engine_manager.stop()
            note_saved_engine(server, "tts")
            manager = build_tts_engine_manager("speech_cpp", provider_cfg)
            if manager is None:
                raise HTTPException(status_code=400, detail="Failed to build TTSEngineManager for speech_cpp.")
            server.tts_engine_manager = manager
            try:
                await manager.start()
            except Exception as e:
                server.engine_errors["tts"] = str(e)
                raise HTTPException(status_code=500, detail=str(e))
            server.current_tts_provider = "speech_cpp"
            server.engine_errors.pop("tts", None)
            return {"started": True}

    @router.post("/stt/start")
    async def speech_stt_start(req: Optional[SpeechStartRequest] = Body(default=None)):
        """Start (or restart) the dedicated speech.cpp STT server if configured as active STT."""
        async with get_server().engine_lock:
            return await _start_stt(req)

    async def _start_stt(req: Optional[SpeechStartRequest]):
        server = get_server()
        stt_cfg = server.config.settings.get("stt", {})
        provider_cfg = dict(stt_cfg.get("providers", {}).get("speech_cpp", {}))
        if req and req.args is not None:
            provider_cfg["args"] = list(req.args)
        model_spec = provider_cfg.get("model_spec") or DEFAULT_STT_MODEL
        status = await asyncio.to_thread(get_speech_status, provider_cfg, [model_spec])
        if not status["ready"]:
            raise HTTPException(status_code=400, detail=f"speech.cpp binary or STT model '{model_spec}' is not installed.")
        if stt_cfg.get("provider") != "speech_cpp":
            return {"started": False, "reason": "speech_cpp is not the active STT provider"}
        if server.current_stt_provider != "speech_cpp":
            await _switch(switch_stt, server, "stt", provider_cfg)
            return {"started": True}
        if getattr(server, "stt_engine_manager", None):
            await server.stt_engine_manager.stop()
        note_saved_engine(server, "stt")
        manager = build_stt_engine_manager("speech_cpp", provider_cfg)
        if manager is None:
            raise HTTPException(status_code=400, detail="Failed to build STT engine manager for speech_cpp.")
        server.stt_engine_manager = manager
        try:
            await manager.start()
        except Exception as e:
            server.engine_errors["stt"] = str(e)
            raise HTTPException(status_code=500, detail=str(e))
        server.current_stt_provider = "speech_cpp"
        server.engine_errors.pop("stt", None)
        return {"started": True}

    @router.delete("/models/{model_spec}")
    async def speech_delete_model(model_spec: str):
        async with get_server().engine_lock:
            return await _delete_model(model_spec)

    async def _delete_model(model_spec: str):
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        bin_path, model_dir = _resolve_paths(provider_cfg)
        try:
            spec_base = model_spec.split(":", 1)[0]
            if spec_base == DEFAULT_TTS_MODEL and server.current_tts_provider == "speech_cpp" and server.tts_engine_manager:
                await server.tts_engine_manager.stop()
                server.tts_engine_manager = None
            stt_model_spec = server.config.settings.get("stt", {}).get("providers", {}).get("speech_cpp", {}).get("model_spec") or DEFAULT_STT_MODEL
            if (
                spec_base == stt_model_spec.split(":", 1)[0]
                and server.current_stt_provider == "speech_cpp"
                and getattr(server, "stt_engine_manager", None)
            ):
                await server.stt_engine_manager.stop()
                server.stt_engine_manager = None
            return await asyncio.to_thread(remove_speech_model, model_spec, bin_path, model_dir)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.error(f"Failed to remove speech model '{model_spec}': {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.delete("/binary")
    async def speech_delete_binary():
        async with get_server().engine_lock:
            return await _delete_binary()

    async def _delete_binary():
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        bin_path, _ = _resolve_paths(provider_cfg)
        try:
            if server.current_tts_provider == "speech_cpp" and server.tts_engine_manager:
                await server.tts_engine_manager.stop()
                server.tts_engine_manager = None
            if server.current_stt_provider == "speech_cpp" and getattr(server, "stt_engine_manager", None):
                await server.stt_engine_manager.stop()
                server.stt_engine_manager = None
            return await asyncio.to_thread(remove_speech_binary, bin_path)
        except Exception as e:
            logger.error(f"Failed to remove speech binary: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    return router
