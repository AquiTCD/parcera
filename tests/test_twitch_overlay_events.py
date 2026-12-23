import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.routers.twitch_router import create_twitch_router
from src.services.twitch_overlay_service import TwitchOverlayService
from src.services.twitch_service import TwitchService


def _server(twitch_settings=None, connected=True):
    """Needs a running loop when `connected`."""
    server = MagicMock()
    server.config.settings = {"twitch": {"enabled": True, **(twitch_settings or {})}}
    ws = MagicMock()
    ws.send_json = AsyncMock()
    server.twitch_overlay_service = TwitchOverlayService(server)
    if connected:
        server.twitch_overlay_service.add_event_client(ws)
    return server, ws


@pytest.mark.anyio
async def test_event_is_shown_even_when_ai_reaction_is_off():
    server, ws = _server({"react_to_follow": False})
    server.twitch_client.is_chat_started = True
    server.twitch_client.is_eventsub_started = True
    service = TwitchService(server)
    service.enqueue = AsyncMock()
    await service.sync_client()

    await server.twitch_client.on_event_callback("follow", {"user_name": "たろう"})
    await asyncio.sleep(0.01)

    service.enqueue.assert_not_called()
    ws.send_json.assert_awaited_once()
    assert "たろう" in ws.send_json.await_args.args[0]["message"]
    await server.twitch_overlay_service.close()


@pytest.mark.anyio
async def test_nothing_is_queued_without_an_overlay_page():
    server, _ = _server(connected=False)
    assert server.twitch_overlay_service.show_event("follow", {"name": "x"}) == "not_connected"


def _client(server):
    app = FastAPI()
    app.include_router(create_twitch_router(lambda: server))
    return TestClient(app)


def test_test_overlay_endpoint():
    server, _ = _server(connected=False)
    client = _client(server)

    assert client.post("/twitch/test-overlay", json={"key": "raid"}, headers={"Origin": "http://x"}).status_code == 403
    res = client.post("/twitch/test-overlay", json={"key": "raid"})
    assert res.status_code == 400 and "OBS" in res.json()["detail"]
    assert client.post("/twitch/test-overlay", json={"key": "nope"}).status_code == 400
    assert client.post("/twitch/test-overlay", json={"key": "comment"}).status_code == 400
    server.twitch_service.enqueue.assert_not_called()
