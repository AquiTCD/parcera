"""
Parcera: Configuration API Router

Handles /config/reload endpoint for hot-reloading settings.
"""
import asyncio
import json
import logging
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from core.engine import build_stt_engine_manager
from core.speech_runtime import DEFAULT_STT_MODEL, get_speech_status
from core.twitch_overlay_config import event_settings, validate_asset

logger = logging.getLogger(__name__)

_SENSITIVE_PROVIDER_KEYS = frozenset({"api_key", "client_secret"})
_IMAGE_SUFFIXES = frozenset({".png", ".gif", ".webp", ".jpg", ".jpeg"})


def _strip_credentials(settings: dict) -> dict:
    """Return a deep copy of settings with all credential fields removed."""
    import copy
    safe = copy.deepcopy(settings)
    for section in ("llm", "stt", "tts"):
        for provider_cfg in safe.get(section, {}).get("providers", {}).values():
            if isinstance(provider_cfg, dict):
                for k in _SENSITIVE_PROVIDER_KEYS:
                    provider_cfg.pop(k, None)
    safe.pop("twitch", None)
    return safe


def _find_obs_html(filename: str = "obs.html") -> Path:
    """Locate an OBS HTML file: bundled next to this file (production) or in ui/public (dev)."""
    bundled = Path(__file__).parent.parent / "static" / filename
    if bundled.exists():
        return bundled
    dev_path = Path(__file__).parent.parent.parent / "ui" / "public" / filename
    if dev_path.exists():
        return dev_path
    return bundled  # let the caller handle the missing-file error


def _find_bundled_assets(avatar_type: str) -> Path | None:
    """Find bundled avatar assets directory for dev or production builds."""
    candidates = [
        # Development: project root / ui / public / assets / {type}
        Path(__file__).parent.parent.parent / "ui" / "public" / "assets" / avatar_type,
        # Production (macOS bundle): Contents/Resources/dist/assets/{type}
        Path(__file__).parent.parent.parent.parent / "Resources" / "dist" / "assets" / avatar_type,
    ]
    for p in candidates:
        if p.is_dir():
            return p
    return None


async def _switch_stt_engine(server, stt_cfg: dict, new_provider: str) -> None:
    """Stop the current STT server and start the one the new provider needs."""
    old_stt_mgr = getattr(server, "stt_engine_manager", None)
    if new_provider == "speech_cpp":
        stt_provider_cfg = stt_cfg.get("providers", {}).get("speech_cpp", {})
        stt_model_spec = stt_provider_cfg.get("model_spec") or DEFAULT_STT_MODEL
        stt_status = await asyncio.to_thread(get_speech_status, stt_provider_cfg, [stt_model_spec])
        if stt_status["ready"]:
            if old_stt_mgr is not None:
                await old_stt_mgr.stop()
            new_mgr = build_stt_engine_manager("speech_cpp", stt_provider_cfg)
            if new_mgr is not None:
                server.stt_engine_manager = new_mgr
                await new_mgr.start()
        else:
            logger.warning(
                f"speech.cpp STT model '{stt_model_spec}' is not installed yet; skipping auto-start."
            )
            if old_stt_mgr is not None:
                await old_stt_mgr.stop()
                server.stt_engine_manager = None
    elif old_stt_mgr is not None:
        await old_stt_mgr.stop()
        server.stt_engine_manager = None


def create_config_router(get_server):
    """Create a fresh config router with a server accessor to avoid circular imports."""
    router = APIRouter(prefix="/config", tags=["Config"])

    @router.get("/obs.html", response_class=HTMLResponse)
    async def obs_page():
        """
        Serve the standalone OBS browser-source page.

        Loaded once by OBS; all subsequent data arrives via WebSocket so the
        page survives Parcera restarts without needing a manual refresh.
        """
        path = _find_obs_html()
        return HTMLResponse(content=path.read_text(encoding="utf-8"))

    @router.get("/obs-html-path")
    async def obs_html_path():
        """
        Return the file:// URI for obs.html.

        The Tauri settings UI uses this to display a browser-source URL that
        always resolves from the local filesystem — so OBS can load the page
        even before Parcera's HTTP server is running.  The JS retry loops then
        handle connecting to the WebSocket once Parcera starts.
        """
        path = _find_obs_html("obs.html")
        return {"file_uri": path.as_uri()}

    @router.get("/obs-events.html", response_class=HTMLResponse)
    async def obs_events_page():
        """Serve the standalone OBS Twitch event card browser source."""
        path = _find_obs_html("obs-events.html")
        return HTMLResponse(content=path.read_text(encoding="utf-8"))

    @router.get("/obs-events-html-path")
    async def obs_events_html_path():
        """Return the file:// URI for obs-events.html (survives OBS starting before Parcera)."""
        return {"file_uri": _find_obs_html("obs-events.html").as_uri()}

    @router.get("/obs-comments.html", response_class=HTMLResponse)
    async def obs_comments_page():
        """Serve the standalone OBS Twitch comment viewer browser source."""
        path = _find_obs_html("obs-comments.html")
        return HTMLResponse(content=path.read_text(encoding="utf-8"))

    @router.get("/obs-comments-html-path")
    async def obs_comments_html_path():
        """Return the file:// URI for obs-comments.html."""
        return {"file_uri": _find_obs_html("obs-comments.html").as_uri()}

    @router.get("/overlay-asset/{key}/{kind}")
    async def serve_overlay_asset(key: str, kind: str):
        """Serve an overlay image or sound. The path comes from settings only."""
        configured = event_settings(get_server().config.settings, key).get(kind)
        asset = validate_asset(configured, kind)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        return FileResponse(asset, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @router.get("/obs-asset/{avatar_type}/{filename}")
    async def serve_obs_asset(avatar_type: str, filename: str):
        """
        Serve avatar sprite images for the OBS browser source.

        Proxies local filesystem images through HTTP so obs.html (served via
        http://) can load them without hitting the file:// mixed-content block.
        Only serves files within the configured assets_dir or bundled assets.
        """
        _VALID_AVATAR_TYPES = frozenset({"user", "ai"})
        if avatar_type not in _VALID_AVATAR_TYPES:
            raise HTTPException(status_code=404, detail="Unknown avatar type")

        server = get_server()
        avatar_cfg = server.config.get("avatars", {}).get(avatar_type)
        assets_dir = None
        if isinstance(avatar_cfg, dict) and avatar_cfg.get("assets_dir"):
            candidate = Path(avatar_cfg["assets_dir"])
            # Only use the configured path if it's a real filesystem directory.
            # The default config stores Tauri-relative paths like "/assets/user"
            # which are not valid on the filesystem.
            if candidate.is_dir():
                assets_dir = candidate
        if assets_dir is None:
            assets_dir = _find_bundled_assets(avatar_type)

        if assets_dir is None:
            raise HTTPException(status_code=404, detail="Assets directory not found")

        # Prevent path traversal
        try:
            file_path = (assets_dir / filename).resolve()
            file_path.relative_to(assets_dir.resolve())
        except ValueError:
            raise HTTPException(status_code=403, detail="Access denied")

        if file_path.suffix.lower() not in _IMAGE_SUFFIXES or not file_path.is_file():
            raise HTTPException(status_code=404, detail="Asset not found")

        return FileResponse(file_path)

    @router.get("/mic-devices")
    async def list_mic_devices():
        """List available audio input devices via sounddevice for the settings UI."""
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            inputs = [
                {"value": d["name"], "label": d["name"]}
                for d in devices
                if d.get("max_input_channels", 0) > 0
            ]
            return inputs
        except Exception as e:
            logger.warning(f"Could not enumerate mic devices: {e}")
            return []

    @router.get("/settings")
    async def get_settings():
        """Return display settings for OBS Browser Source. Credentials are stripped."""
        server = get_server()
        return _strip_credentials(server.config.settings)

    @router.post("/reload")
    async def reload_config(request: Request):
        # Only the Tauri backend calls this; browsers always send Origin on POST.
        if "origin" in request.headers:
            raise HTTPException(status_code=403, detail="Browser requests are not allowed")
        server = get_server()
        try:
            new_settings = await request.json()
            server.config.refresh(new_settings)

            # 1. Update Non-structural config (Prompts, VAD)
            server.apply_runtime_config()
            server.twitch_overlay_service.apply_settings()

            # 2. Check for Providers Change
            stt_cfg = server.config.get("stt", {})
            new_stt_provider = stt_cfg.get("provider")
            tts_cfg = server.config.get("tts", {})
            new_tts_provider = tts_cfg.get("provider", "aivisspeech")
            llm_cfg = server.config.get("llm", {})
            new_llm_provider = llm_cfg.get("provider", "gemini")

            stt_changed = new_stt_provider != server.current_stt_provider
            tts_changed = new_tts_provider != server.current_tts_provider
            # Detect any LLM config change (provider, model, temperature, api_key, …)
            llm_changed = json.dumps(llm_cfg, sort_keys=True) != server.current_llm_hash

            if llm_changed and not tts_changed:
                await server.reload_llm()

            if stt_changed:
                async with server.engine_lock:
                    await _switch_stt_engine(server, stt_cfg, new_stt_provider)
                server.reload_stt()

            restart_required = tts_changed

            if restart_required:
                logger.warning(
                    f"Provider change detected (STT: {stt_changed}, TTS: {tts_changed}, LLM: {llm_changed}). "
                    "Server restart is recommended for core engine changes."
                )
            else:
                # Pick up minor config changes (e.g. speaker_id, style, voice_caption, codec_decoder) for the ACTIVE provider
                old_tts = getattr(server, "tts", None)
                server.tts = server.factory.build_tts()
                server._sync_to_server()
                if old_tts is not None and hasattr(old_tts, "close"):
                    try:
                        await old_tts.close()
                    except Exception as close_err:
                        logger.warning(f"Failed to close previous TTS client: {close_err}")
                if not stt_changed:
                    # Also reload STT so keywords / transcript_mode / api_url edits take effect without restart.
                    server.reload_stt()

            logger.info(f"Config sync completed (Restart Required: {restart_required})")
            return {
                "status": "ok",
                "restart_required": restart_required,
                "stt_active": server.current_stt_provider,
                "tts_active": server.current_tts_provider,
                "llm_active": server.current_llm_provider,
            }
        except Exception as e:
            logger.error(f"Reload failed: {e}")
            return {"status": "error", "message": str(e)}

    return router
