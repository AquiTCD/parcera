import asyncio
import io
import wave
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.core.playback_coordinator import PlaybackCoordinator
from src.core.twitch_client import TwitchClient
from src.services.twitch_tts_service import TwitchTTSService


def _make_wav(duration_sec: float = 0.1, sample_rate: int = 48000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * int(duration_sec * sample_rate))
    return buf.getvalue()


def _make_server(
    *,
    tts_provider: str = "speech_cpp",
    enabled: bool = True,
    voice: str = "reader",
    output_mode: str = "auto",
    obs_ws=None,
    primary_ai=None,
):
    server = MagicMock()
    server.config.settings = {
        "tts": {
            "provider": tts_provider,
            "providers": {
                "speech_cpp": {
                    "api_url": "http://127.0.0.1:18080",
                    "model": "Irodori-TTS-v5-Small-PDD-4step",
                    "codec_decoder": "w768-48k",
                }
            },
        },
        "twitch": {
            "tts": {
                "enabled": enabled,
                "voice": voice,
                "output_mode": output_mode,
                "read_user_name": False,
                "max_queue_size": 20,
            }
        },
    }
    server.is_busy.return_value = False
    server.playback_coordinator = PlaybackCoordinator(safety_margin_sec=0.3)
    server._tts_ws = obs_ws
    server.twitch_client = None
    server.get_primary_ai_client.return_value = primary_ai
    return server


@pytest.mark.asyncio
async def test_twitch_client_dispatches_tts_before_wake_word_and_handles_none_display_name():
    client = TwitchClient("cid", "secret")
    client.update_settings(wake_word="パルセラ", ignored_users=["botuser"], ng_words=["ngword"])

    tts_cb = AsyncMock()
    ai_cb = AsyncMock()
    client.on_tts_message_callback = tts_cb
    client.on_message_callback = ai_cb

    # 1. Non-wake-word message -> TTS called, AI not called
    msg = MagicMock()
    msg.user.name = "alice"
    msg.user.display_name = None
    msg.text = "こんにちは"
    msg.emotes = {"25": [{"start_position": "0", "end_position": "1"}]}
    await client._on_chat_message(msg)
    tts_cb.assert_awaited_once_with("alice", "こんにちは", msg.emotes)
    ai_cb.assert_not_called()

    # 2. Wake-word message -> TTS called BEFORE AI callback
    order = []

    async def rec_tts(*args):
        order.append("tts")

    async def rec_ai(*args):
        order.append("ai")

    client.on_tts_message_callback = rec_tts
    client.on_message_callback = rec_ai
    msg2 = MagicMock()
    msg2.user.name = "bob"
    msg2.user.display_name = "ボブ"
    msg2.text = "パルセラやっほー"
    msg2.emotes = None
    await client._on_chat_message(msg2)
    assert order == ["tts", "ai"]

    # 3. Clearing wake_word with empty string removes filter
    client.update_settings(wake_word="")
    assert client.wake_word_pattern is None


@pytest.mark.asyncio
async def test_twitch_tts_service_guards():
    s_aivis = _make_server(tts_provider="aivisspeech")
    svc = TwitchTTSService(s_aivis)
    assert (await svc.enqueue_comment("A", "hi"))["reason"] == "provider_not_speech_cpp"

    s_disabled = _make_server(enabled=False)
    svc2 = TwitchTTSService(s_disabled)
    assert (await svc2.enqueue_comment("A", "hi"))["reason"] == "disabled"

    s_novoice = _make_server(voice="")
    svc3 = TwitchTTSService(s_novoice)
    assert (await svc3.enqueue_comment("A", "hi"))["reason"] == "voice_not_configured"

    s_train = _make_server()
    s_train.is_busy.return_value = True
    svc4 = TwitchTTSService(s_train)
    assert (await svc4.enqueue_comment("A", "hi"))["reason"] == "training_busy"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "output_mode,has_obs,has_primary,expected_type,expected_target",
    [
        ("auto", True, True, "tts_play", "obs"),
        ("auto", False, True, "twitch_tts_play", "primary"),
        ("auto", False, False, None, None),
        ("obs_only", True, True, "tts_play", "obs"),
        ("obs_only", False, True, None, None),
        ("app_only", True, True, "twitch_tts_play", "primary"),
    ],
)
async def test_twitch_tts_output_routing_matrix(
    output_mode, has_obs, has_primary, expected_type, expected_target
):
    obs_ws = AsyncMock() if has_obs else None
    primary_ws = AsyncMock() if has_primary else None
    primary = ("parcera-session", primary_ws) if has_primary else None
    server = _make_server(output_mode=output_mode, obs_ws=obs_ws, primary_ai=primary)
    svc = TwitchTTSService(server)

    async def fake_send(payload):
        client_id = "obs-tts" if payload["type"] == "tts_play" else "parcera-session"
        server.playback_coordinator.notify_done(payload["utterance_id"], client_id)

    if obs_ws:
        obs_ws.send_json.side_effect = fake_send
    if primary_ws:
        primary_ws.send_json.side_effect = fake_send

    with patch.object(svc, "synthesize_comment", AsyncMock(return_value=_make_wav(0.05))):
        res = await svc.enqueue_comment("Alice", "テスト")
        assert res["queued"] is True
        await asyncio.gather(*list(svc._tasks))

    # Never sets busy flag (Python MicAnalyzer STT must keep running)
    server.set_busy.assert_not_called()

    if expected_target == "obs":
        obs_ws.send_json.assert_awaited_once()
        assert obs_ws.send_json.call_args.args[0]["type"] == expected_type
        if primary_ws:
            primary_ws.send_json.assert_not_called()
    elif expected_target == "primary":
        primary_ws.send_json.assert_awaited_once()
        assert primary_ws.send_json.call_args.args[0]["type"] == expected_type
        if obs_ws:
            obs_ws.send_json.assert_not_called()
    else:
        if obs_ws:
            obs_ws.send_json.assert_not_called()
        if primary_ws:
            primary_ws.send_json.assert_not_called()


def test_ws_tts_replaces_old_connection_with_code_4000_and_preserves_new():
    from fastapi.testclient import TestClient
    from src import run_server

    client = TestClient(run_server.app)
    with client.websocket_connect("/ws/tts") as ws1:
        assert run_server.parcera_server._tts_ws is not None
        with client.websocket_connect("/ws/tts") as ws2:
            # Old connection should be closed with code 4000 by server
            msg = ws1.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 4000
            # New connection stays active
            assert run_server.parcera_server._tts_ws is not None
            ws2.send_json({"type": "playback_done", "utterance_id": "nonexistent"})
    assert run_server.parcera_server._tts_ws is None


def test_comment_pages_are_told_when_nobody_is_left_reading():
    """A page that gave up after 4000 can then take the reading back."""
    from fastapi.testclient import TestClient
    from src import run_server

    client = TestClient(run_server.app)
    overlay = run_server.parcera_server.twitch_overlay_service
    with patch.object(overlay, "reader_freed") as freed:
        with client.websocket_connect("/ws/tts") as ws1:
            with client.websocket_connect("/ws/tts"):
                assert ws1.receive()["code"] == 4000
            freed.assert_called_once()


def test_the_event_socket_receives_cards():
    from fastapi.testclient import TestClient
    from src import run_server

    client = TestClient(run_server.app)
    overlay = run_server.parcera_server.twitch_overlay_service
    with client.websocket_connect("/ws/events") as ws:
        client.post("/twitch/test-overlay", json={"key": "raid"})
        assert ws.receive_json()["type"] == "overlay_event"
    assert not overlay._event_clients


def test_twitch_router_tts_status_and_test_tts():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.routers.twitch_router import create_twitch_router

    server = _make_server()
    server.twitch_tts_service = MagicMock()
    server.twitch_tts_service.enqueue_comment = AsyncMock(
        return_value={"queued": True, "utterance_id": "u1", "text": "テスト"}
    )
    app = FastAPI()
    app.include_router(create_twitch_router(lambda: server))
    client = TestClient(app)

    st = client.get("/twitch/tts-status")
    assert st.status_code == 200
    assert st.json() == {
        "obs_connected": False,
        "chat_connected": False,
        "queue_size": 0,
        "is_playing": False,
        "tts_provider": "speech_cpp",
    }

    override = {"read_user_name": False, "speed": 1.25}
    res = client.post(
        "/twitch/test-tts",
        json={"text": "テスト", "user_name": "アキ", "settings_override": override},
    )
    assert res.status_code == 200
    assert res.json()["queued"] is True
    server.twitch_tts_service.enqueue_comment.assert_awaited_once_with(
        "アキ", "テスト", force=True, settings_override=override
    )


@pytest.mark.asyncio
async def test_settings_override_applies_to_enqueue_comment():
    server = _make_server()
    server.config.settings["twitch"]["tts"]["read_user_name"] = True
    svc = TwitchTTSService(server)

    with patch.object(svc, "synthesize_comment", AsyncMock(return_value=b"")):
        res = await svc.enqueue_comment(
            "アキ",
            "こんにちは",
            force=True,
            settings_override={"read_user_name": False},
        )
        assert res["queued"] is True
        assert res["text"] == "こんにちは"
        await asyncio.gather(*list(svc._tasks))


@pytest.mark.asyncio
async def test_cancelled_ticket_skips_synthesis_http_post():
    server = _make_server()
    svc = TwitchTTSService(server)
    mock_client = AsyncMock()
    mock_client.is_closed = False
    svc._http_client = mock_client

    # Pre-cancelled ticket must NOT call client.post
    res = await svc.synthesize_comment(
        "テスト",
        {"voice": "reader"},
        {"api_url": "http://127.0.0.1:18080"},
        cancel_check=lambda: True,
    )
    assert res == b""
    mock_client.post.assert_not_called()


@pytest.mark.asyncio
async def test_twitch_client_tts_callback_exception_does_not_block_ai_callback():
    client = TwitchClient("cid", "secret")
    client.update_settings(wake_word="パルセラ")
    client.on_tts_message_callback = AsyncMock(side_effect=RuntimeError("tts boom"))
    ai_cb = AsyncMock()
    client.on_message_callback = ai_cb

    msg = MagicMock()
    msg.user.name = "bob"
    msg.user.display_name = "ボブ"
    msg.text = "パルセラ助けて"
    msg.emotes = None

    await client._on_chat_message(msg)
    ai_cb.assert_awaited_once_with("ボブ", "パルセラ助けて")
