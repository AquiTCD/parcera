"""
Parcera: TTS API Router

Handles /tts/speakers endpoint for discovering available TTS speakers.
"""
import logging
import os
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

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tts", tags=["TTS"])


def create_tts_router(get_server):
    """Create the TTS router with a server accessor to avoid circular imports."""

    @router.get("/speakers")
    async def get_tts_speakers(provider: str = "aivisspeech"):
        """Fetch speakers from an engine, starting it temporarily if needed."""
        server = get_server()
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

    return router
