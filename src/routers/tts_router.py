"""
Parcera: TTS API Router

Handles /tts/speakers endpoint for discovering available TTS speakers.
"""
import asyncio
import base64
import logging
import os
from typing import Optional
import uuid
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.engine import build_tts_engine_manager, resolve_engine_path
from services.voice_service import (
    cleanup_preview_session,
    commit_voice_preview,
    delete_voice,
    generate_voice_previews,
    list_voices,
    validate_voice_name,
)


class VoicePreviewRequest(BaseModel):
    voice_caption: str
    tag: str = ""
    text: str = ""
    count: int = 3


class VoiceCommitRequest(BaseModel):
    session_id: str
    candidate_id: str
    name: str


class VoiceTestRequest(BaseModel):
    voice: str
    text: str = "こんにちは！これはボイスの試聴テストです。"
    speed: Optional[float] = None


class TestAISpeechRequest(BaseModel):
    text: str = "こんにちは！パルセラだよ。テスト発話です！"
    voice: Optional[str] = None
    speed: Optional[float] = None


async def _synthesize_speech_cpp_wav(
    provider_cfg: dict,
    text: str,
    voice: str,
    speed: Optional[float] = None,
) -> bytes:
    """Synthesize WAV via a fresh client so server.tts (continue_speech) is untouched."""
    api_url = str(provider_cfg.get("api_url", "http://127.0.0.1:18080")).rstrip("/")
    model = str(provider_cfg.get("model", "Irodori-TTS-v5-Small-PDD-4step"))
    codec_decoder = provider_cfg.get("codec_decoder")
    api_key = str(provider_cfg.get("api_key") or "")

    payload: dict = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": "wav",
    }
    if speed is not None:
        payload["speed"] = float(speed)
    if codec_decoder:
        payload["codec_decoder"] = codec_decoder

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        res = await client.post(f"{api_url}/v1/audio/speech", json=payload, headers=headers)
        res.raise_for_status()
        return res.content

logger = logging.getLogger(__name__)

def create_tts_router(get_server):
    """Create the TTS router with a server accessor to avoid circular imports."""
    router = APIRouter(prefix="/tts", tags=["TTS"])

    @router.get("/speakers")
    async def get_tts_speakers(provider: str = "aivisspeech"):
        """Fetch speakers from an engine, starting it temporarily if needed."""
        server = get_server()
        # Probing may start an engine, so it must not overlap another engine operation.
        async with server.engine_lock:
            return await _fetch_speakers(server, provider)

    async def _fetch_speakers(server, provider: str):
        settings = server.config.settings
        provider_cfg = settings.get("tts", {}).get("providers", {}).get(provider, {})
        api_url = provider_cfg.get("api_url")
        engine_path = resolve_engine_path(provider_cfg.get("engine_path"))

        if provider == "speech_cpp":
            return []

        if not api_url:
            return {"status": "error", "message": f"No api_url for {provider}"}

        temp_manager = None
        try:
            # 1. Check if it's already running
            async with httpx.AsyncClient() as client:
                try:
                    res = await client.get(f"{api_url}/speakers", timeout=2.0)
                    if res.status_code == 200:
                        return res.json()
                except Exception:
                    pass  # Not running or unreachable

            # 2. If not running, and we have an engine_path, start it briefly
            if engine_path and os.path.exists(engine_path):
                logger.info(f"Probing speakers for {provider}: Starting engine temporarily...")
                temp_manager = build_tts_engine_manager(provider, provider_cfg)
                if temp_manager is None:
                    return {"status": "error", "message": "Engine not running and no engine_path configured."}
                await temp_manager.start()

                async with httpx.AsyncClient() as client:
                    res = await client.get(f"{api_url}/speakers", timeout=5.0)
                    data = res.json()

                # 3. Stop it if it's not the ACTIVE provider
                if provider != server.current_tts_provider:
                    logger.info(f"Probing speakers for {provider} complete. Stopping temporary engine.")
                    await temp_manager.stop()
                else:
                    # If it's actually the active provider but was just started, keep it as managed
                    server.tts_engine_manager = temp_manager

                return data
            else:
                return {"status": "error", "message": "Engine not running and no engine_path configured."}

        except Exception as e:
            logger.error(f"Failed to fetch speakers for {provider}: {e}")
            if temp_manager:
                await temp_manager.stop()
            return {"status": "error", "message": str(e)}

    @router.get("/voices")
    async def get_tts_voices():
        """List saved *.voice.gguf presets for speech_cpp."""
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        return {"voices": list_voices(provider_cfg)}

    @router.post("/voices/preview")
    async def preview_tts_voices(req: VoicePreviewRequest):
        """Generate candidate WAV previews from a short voice_caption."""
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        try:
            return await generate_voice_previews(
                provider_cfg,
                voice_caption=req.voice_caption,
                tag=req.tag,
                text=req.text,
                count=req.count,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error(f"Failed to generate voice previews: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/voices/commit")
    async def commit_tts_voice(req: VoiceCommitRequest):
        """Burn the selected preview WAV into a .voice.gguf preset and delete temp files."""
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        try:
            return await commit_voice_preview(
                provider_cfg,
                session_id=req.session_id,
                candidate_id=req.candidate_id,
                name=req.name,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.error(f"Failed to commit voice preset: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.delete("/voices/preview/{session_id}")
    async def discard_tts_voice_preview(session_id: str):
        """Discard temporary preview WAVs when the user cancels the wizard."""
        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        cleanup_preview_session(provider_cfg, session_id)
        return {"status": "ok"}

    @router.delete("/voices/{name}")
    async def remove_tts_voice(name: str):
        """Delete a saved .voice.gguf preset unless referenced by AI or Twitch TTS."""
        server = get_server()
        try:
            safe_name = validate_voice_name(name)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        settings = server.config.settings
        ai_voice = str(settings.get("tts", {}).get("providers", {}).get("speech_cpp", {}).get("voice") or "").strip()
        twitch_tts_voice = str(settings.get("twitch", {}).get("tts", {}).get("voice") or "").strip()
        in_use_by = []
        if ai_voice and ai_voice == safe_name:
            in_use_by.append("AI TTS")
        if twitch_tts_voice and twitch_tts_voice == safe_name:
            in_use_by.append("Twitch読み上げ")
        if in_use_by:
            raise HTTPException(
                status_code=409,
                detail=f"Voice '{safe_name}' is currently in use by {', '.join(in_use_by)}.",
            )
        provider_cfg = settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        try:
            deleted = delete_voice(provider_cfg, safe_name)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Voice '{safe_name}' not found.")
        return {"status": "ok", "name": safe_name}

    _bg_tasks: set[asyncio.Task] = set()

    @router.post("/voices/test")
    async def test_tts_voice(req: VoiceTestRequest):
        """Synthesize a short preview WAV for a selected speech.cpp .voice.gguf preset."""
        voice = (req.voice or "").strip()
        if not voice or voice == "none":
            raise HTTPException(status_code=400, detail="voice is required.")
        text = (req.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="text is required.")

        server = get_server()
        provider_cfg = server.config.settings.get("tts", {}).get("providers", {}).get("speech_cpp", {})
        try:
            wav_bytes = await _synthesize_speech_cpp_wav(provider_cfg, text, voice, req.speed)
        except Exception as e:
            logger.error(f"Failed to test voice '{voice}': {e}")
            raise HTTPException(status_code=500, detail=str(e))
        if not wav_bytes:
            raise HTTPException(status_code=500, detail="TTS returned empty audio.")
        return {"audio_base64": base64.b64encode(wav_bytes).decode("ascii")}

    @router.post("/test-ai-speech")
    async def test_ai_speech(req: TestAISpeechRequest):
        """Play a free-text test utterance through the real AI WebSocket & FIFO coordinator."""
        text = (req.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="text is required.")

        server = get_server()
        settings = server.config.settings
        tts_root = settings.get("tts", {})
        provider = tts_root.get("provider", "aivisspeech")
        provider_cfg = tts_root.get("providers", {}).get(provider, {})

        try:
            if provider == "speech_cpp":
                voice = str(req.voice or provider_cfg.get("voice") or "").strip()
                if not voice or voice == "none":
                    raise HTTPException(status_code=400, detail="No speech.cpp voice configured.")
                speed = (
                    req.speed
                    if req.speed is not None
                    else tts_root.get("settings", {}).get("speedScale")
                )
                wav_bytes = await _synthesize_speech_cpp_wav(provider_cfg, text, voice, speed)
            else:
                synth_fn = getattr(server.tts, "synthesize", None)
                if synth_fn is not None:
                    wav_bytes = await synth_fn(text)
                else:
                    fallback_fn = getattr(server.tts, "voice_text_to_wav", None)
                    if fallback_fn is None:
                        raise HTTPException(status_code=500, detail="Active TTS engine does not support synthesis.")
                    if asyncio.iscoroutinefunction(fallback_fn):
                        wav_bytes = await fallback_fn(text)
                    else:
                        wav_bytes = await asyncio.to_thread(fallback_fn, text)
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to synthesize test AI speech: {e}")
            raise HTTPException(status_code=500, detail=str(e))

        if not wav_bytes:
            raise HTTPException(status_code=500, detail="TTS returned empty audio.")

        coord = getattr(server, "playback_coordinator", None)
        use_coord = getattr(coord, "_is_playback_coordinator", False) is True
        ticket = coord.reserve("ai") if use_coord else None
        utterance_id = ticket.utterance_id if ticket is not None else uuid.uuid4().hex
        b64 = base64.b64encode(wav_bytes).decode("ascii")

        async def _dispatch() -> None:
            try:
                if use_coord and ticket is not None:
                    if not await coord.wait_turn(ticket):
                        return
                    coord.add_audio_duration(ticket, wav_bytes)
                    get_clients = getattr(server, "get_ai_playback_clients", None)
                    ack_ids = [sid for sid, _ in get_clients()] if callable(get_clients) else []
                    if ack_ids:
                        coord.begin_playback(ticket, ack_ids)
                else:
                    ack_ids = []

                await server._broadcast_json({"type": "start", "utterance_id": utterance_id})
                await server._broadcast_json(
                    {"type": "chunk", "utterance_id": utterance_id, "audio_data": b64, "text": text}
                )
                await server._broadcast_json(
                    {"type": "final", "utterance_id": utterance_id, "text": text}
                )

                if use_coord and ticket is not None and ack_ids:
                    await coord.wait_playback_done(ticket)
            except Exception as e:
                logger.error(f"Failed to broadcast test AI speech {utterance_id}: {e}")
            finally:
                if use_coord and ticket is not None:
                    coord.finish_ticket(ticket)

        task = asyncio.create_task(_dispatch())
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)
        return {"success": True, "utterance_id": utterance_id, "text": text}

    return router
