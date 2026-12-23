import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.twitch_client import TwitchClient
from src.services.twitch_overlay_service import TwitchOverlayService


def _message(text, login="viewer", display="Viewer"):
    msg = MagicMock()
    msg.user.name = login
    msg.user.display_name = display
    msg.user.id = "42"
    msg.user.badges = {}
    msg.text = text
    msg.first = False
    msg.bits = 0
    return msg


@pytest.mark.anyio
async def test_comment_callback_fires_without_wake_word_and_respects_filters():
    client = TwitchClient("id", "secret")
    client.update_settings(wake_word="パルセラ", ignored_users=["bot"], ng_words=["badword"])
    client.on_comment_callback = AsyncMock()

    await client._on_chat_message(_message("badword here"))
    await client._on_chat_message(_message("hello", login="Bot"))
    await client._on_chat_message(_message("hello", display="BadWord99"))
    client.on_comment_callback.assert_not_called()

    await client._on_chat_message(_message("hello"))
    client.on_comment_callback.assert_awaited_once_with({
        "user_id": "42", "login": "viewer", "display_name": "Viewer", "text": "hello",
        "first": False, "bits": 0, "is_broadcaster": False,
    })


def _server(**twitch):
    server = MagicMock()
    server.config.settings = {"twitch": twitch}
    return server


@pytest.mark.anyio
async def test_a_page_that_connects_while_nobody_reads_is_told_so():
    # A replaced page that was offline when the reader left must still hear about it.
    server = _server()
    server._tts_ws = None
    service = TwitchOverlayService(server)
    send = AsyncMock()
    service.add_comment_client(_socket(send))
    await asyncio.sleep(0.05)

    assert [call.args[0]["type"] for call in send.await_args_list] == ["settings", "reader_free"]
    await service.close()


@pytest.mark.anyio
async def test_a_page_is_told_how_to_look_and_told_again_after_a_change():
    server = _server()
    service = TwitchOverlayService(server)
    send = AsyncMock()
    service.add_comment_client(_socket(send))

    server.config.settings = {
        "twitch": {
            "show_comments": False,
            "comment_background": 0,
            "comment_font_size": 40,
            "comment_start": "bottom",
        }
    }
    service.apply_settings()
    # Comments keep arriving while hidden, so switching back on shows the recent ones.
    service.broadcast_comment("Viewer", "hello")
    await asyncio.sleep(0.05)

    assert [call.args[0] for call in send.await_args_list] == [
        {"type": "settings", "visible": True, "background": 0.65, "font_size": 28, "start": "top"},
        {"type": "settings", "visible": False, "background": 0, "font_size": 40, "start": "bottom"},
        {"type": "comment", "name": "Viewer", "text": "hello"},
    ]
    await service.close()


@pytest.mark.anyio
async def test_pages_hear_that_the_reader_is_gone():
    service = TwitchOverlayService(_server())
    send = AsyncMock()
    service.add_comment_client(_socket(send))
    service.reader_freed()
    await asyncio.sleep(0.05)

    send.assert_awaited_with({"type": "reader_free"})
    await service.close()


def test_a_settings_reload_reaches_the_comment_pages():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.routers.config_router import create_config_router

    server = _server()
    app = FastAPI()
    app.include_router(create_config_router(lambda: server))

    TestClient(app).post("/config/reload", json={})

    server.twitch_overlay_service.apply_settings.assert_called_once()


def test_testing_a_hidden_list_says_so():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.routers.twitch_router import create_twitch_router

    server = MagicMock()
    server.twitch_overlay_service.has_comment_viewers = True
    server.twitch_overlay_service.shows_comments = False
    app = FastAPI()
    app.include_router(create_twitch_router(lambda: server))

    res = TestClient(app).post("/twitch/test-overlay", json={"key": "comment"})

    assert res.status_code == 400 and "オフ" in res.json()["detail"]


def test_a_test_comment_leaves_the_list_by_itself():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.routers.twitch_router import create_twitch_router

    server = MagicMock()
    server.twitch_overlay_service.has_comment_viewers = True
    server.twitch_overlay_service.shows_comments = True
    app = FastAPI()
    app.include_router(create_twitch_router(lambda: server))

    TestClient(app).post("/twitch/test-overlay", json={"key": "comment"})

    assert server.twitch_overlay_service.broadcast_comment.call_args.kwargs == {"seconds": 10}


def _socket(send):
    ws = MagicMock()
    ws.send_json = send
    ws.close = AsyncMock()
    return ws


@pytest.mark.anyio
async def test_comments_reach_every_client_despite_a_broken_or_stuck_one():
    service = TwitchOverlayService(_server())
    first, second = AsyncMock(), AsyncMock()

    async def stuck(_payload):
        await asyncio.sleep(10)

    for send in (first, AsyncMock(side_effect=RuntimeError("gone")), stuck, second):
        service.add_comment_client(_socket(send))

    service.broadcast_comment("Viewer", "hello")
    await asyncio.sleep(0.05)

    expected = {"type": "comment", "name": "Viewer", "text": "hello"}
    first.assert_awaited_with(expected)
    second.assert_awaited_with(expected)
    await service.close()


@pytest.mark.anyio
@pytest.mark.parametrize("names", [{"display": "BadWord99"}, {"login": "badword99"}])
async def test_ng_word_in_name_is_neither_shown_read_nor_answered(names):
    client = TwitchClient("id", "secret")
    client.update_settings(ng_words=["badword"])
    client.on_comment_callback = AsyncMock()
    client.on_tts_message_callback = AsyncMock()
    client.on_message_callback = AsyncMock()

    await client._on_chat_message(_message("hello", **names))

    client.on_comment_callback.assert_not_called()
    client.on_tts_message_callback.assert_not_called()
    client.on_message_callback.assert_not_called()
