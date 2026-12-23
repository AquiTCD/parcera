from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Any, Dict, Optional
import asyncio
import logging

from core.twitch_overlay_config import EVENT_KEYS

logger = logging.getLogger(__name__)

class TwitchInitRequest(BaseModel):
    access_token: str
    refresh_token: str


class TwitchTestTTSRequest(BaseModel):
    text: str = "これはTwitchコメント読み上げのテストです。"
    user_name: str = "テストユーザー"
    settings_override: Optional[Dict[str, Any]] = None

class TwitchTestOverlayRequest(BaseModel):
    key: str
    override: Optional[Dict[str, Any]] = None


TEST_USER_NAME = "テストユーザー"


def create_twitch_router(get_server):
    router = APIRouter(prefix="/twitch", tags=["twitch"])

    @router.post("/init")
    async def init_twitch(req: TwitchInitRequest):
        server = get_server()
        settings = server.config.settings.get("twitch", {})
        client_id = settings.get("client_id")
        client_secret = settings.get("client_secret")

        if not client_id or not client_secret:
            raise HTTPException(status_code=400, detail="Twitch Client ID or Secret missing in server config.")

        # Lazy initialization of twitch_client
        if not hasattr(server, "twitch_client") or server.twitch_client is None:
            from core.twitch_client import TwitchClient

            async def on_refresh(at, rt):
                logger.info("Twitch tokens refreshed in background.")

            server.twitch_client = TwitchClient(client_id, client_secret, callback_on_refresh=on_refresh)

        success = await server.twitch_client.initialize(req.access_token, req.refresh_token)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to initialize Twitch client.")

        # Rebuild prompt and start chat (apply_runtime_config calls sync_twitch_client)
        server.config.refresh()
        server.apply_runtime_config()

        try:
            user = await server.twitch_client.get_me()
            return {
                "success": True,
                "user": {
                    "display_name": user.display_name if user else "Unknown",
                    "login": user.login if user else "unknown"
                }
            }
        except Exception as e:
            logger.error(f"Failed to fetch user info during Twitch init: {e}")
            raise HTTPException(status_code=500, detail="Failed to connect to Twitch API.")

    @router.get("/status")
    async def get_status():
        server = get_server()
        is_initialized = hasattr(server, "twitch_client") and server.twitch_client is not None and server.twitch_client.twitch is not None

        user_info = None
        session_id = None
        if is_initialized:
            user = await server.twitch_client.get_me()
            if user:
                user_info = {"display_name": user.display_name, "login": user.login}

            # Get session ID from client's explicit store or library internal
            session_id = server.twitch_client.session_id
            if not session_id and hasattr(server.twitch_client, "eventsub") and server.twitch_client.eventsub:
                es = server.twitch_client.eventsub
                session_id = getattr(es, "session_id", None)
                if not session_id and hasattr(es, 'active_session') and es.active_session:
                    session_id = getattr(es.active_session, 'id', None)

        missing = getattr(server.twitch_client, "missing_subscriptions", []) if is_initialized else []

        return {
            "initialized": is_initialized,
            "user": user_info,
            "session_id": session_id,
            "missing_subscriptions": missing if isinstance(missing, list) else [],
        }

    @router.post("/stop")
    async def stop_twitch():
        server = get_server()
        if hasattr(server, "twitch_client") and server.twitch_client:
            await server.twitch_client.close()
            server.twitch_client = None
            logger.info("Twitch client stopped and cleared.")
        return {"success": True}

    @router.post("/test-event")
    async def test_event(event_type: str = "raid"):
        server = get_server()
        if not hasattr(server, "twitch_service") or server.twitch_service is None:
            raise HTTPException(status_code=400, detail="Twitch service not active or initialized.")

        # Simulate event data and trigger enqueue
        detail = "Simulated Event"
        if event_type == "raid":
            detail = "Raid: 100 viewers"
        elif event_type == "subscribe":
            detail = "Subscription: Tier 1000"
        elif event_type == "follow":
            detail = "Follow"
            
        # Use unique names for testing to bypass user cooldown
        test_user = f"Test_{event_type}_{int(asyncio.get_event_loop().time()) % 1000}"
        await server.twitch_service.enqueue(test_user, detail, event_type=event_type)
        logger.info(f"Triggered simulated Twitch event: {event_type} (as {test_user})")
        return {"success": True, "event_type": event_type}

    @router.post("/test-overlay")
    async def test_overlay(req: TwitchTestOverlayRequest, request: Request):
        """Show a sample comment or event card. No AI, cooldown or first-comment state."""
        if "origin" in request.headers:
            raise HTTPException(status_code=403, detail="Browser requests are not allowed")
        overlay = get_server().twitch_overlay_service
        if req.key == "comment":
            if not overlay.has_comment_viewers:
                raise HTTPException(status_code=400, detail="OBS のコメントソースが接続されていません。")
            if not overlay.shows_comments:
                raise HTTPException(status_code=400, detail="コメントの画面表示がオフです。")
            overlay.broadcast_comment(TEST_USER_NAME, "これはコメント欄のテストです。", seconds=10)
            return {"success": True}
        if req.key not in EVENT_KEYS:
            raise HTTPException(status_code=400, detail="Unknown event")
        values = {"name": TEST_USER_NAME, "viewers": 10, "months": 3, "count": 5}
        if overlay.show_event(req.key, values, override=req.override or {}) == "not_connected":
            raise HTTPException(status_code=400, detail="OBS の演出ソースが接続されていません。")
        return {"success": True}

    @router.post("/test-tts")
    async def test_tts(req: TwitchTestTTSRequest):
        server = get_server()
        tts_service = getattr(server, "twitch_tts_service", None)
        if tts_service is None:
            raise HTTPException(status_code=500, detail="Twitch TTS service not initialized.")
        result = await tts_service.enqueue_comment(
            req.user_name,
            req.text,
            force=True,
            settings_override=req.settings_override,
        )
        if not result.get("queued"):
            raise HTTPException(status_code=400, detail=result.get("reason", "Failed to enqueue test TTS."))
        return {"success": True, **result}

    @router.get("/tts-status")
    async def get_tts_status():
        server = get_server()
        coord = getattr(server, "playback_coordinator", None)
        tts_provider = server.config.settings.get("tts", {}).get("provider", "aivisspeech")
        twitch_client = getattr(server, "twitch_client", None)
        chat_connected = getattr(twitch_client, "is_chat_started", False) is True
        return {
            "obs_connected": getattr(server, "_tts_ws", None) is not None,
            "chat_connected": chat_connected,
            "queue_size": getattr(coord, "queue_size", 0) if coord is not None else 0,
            "is_playing": getattr(coord, "is_playing", False) if coord is not None else False,
            "tts_provider": tts_provider,
        }

    return router
