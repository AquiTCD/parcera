"""Startup, mute wiring and shutdown behaviour of the server."""
import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

with patch("src.core.avatar.ParceraComponentFactory"):
    from src import run_server


@pytest.fixture
def server(monkeypatch):
    srv = run_server.parcera_server
    config = MagicMock()
    config.settings = {
        "tts": {"provider": "aivisspeech", "providers": {"aivisspeech": {}}},
        "stt": {"provider": "openai"},
        "vad": {"start_muted": True},
    }
    config.get.side_effect = lambda key, default=None: config.settings.get(key, default)
    monkeypatch.setattr(srv, "config", config)
    monkeypatch.setattr(srv, "apply_runtime_config", MagicMock())
    monkeypatch.setattr(srv, "warmup", AsyncMock())
    monkeypatch.setattr(srv, "cleanup", AsyncMock())
    monkeypatch.setattr(srv, "twitch_service", MagicMock(process_queue=AsyncMock()))
    monkeypatch.setattr(srv, "twitch_tts_service", MagicMock(close=AsyncMock()))
    monkeypatch.setattr(srv, "twitch_overlay_service", MagicMock(close=AsyncMock()))
    monkeypatch.setattr(srv, "tts_engine_manager", None)
    monkeypatch.setattr(srv, "stt_engine_manager", None)
    monkeypatch.setattr(srv, "mic_analyzer", None)
    return srv


def _failing_manager():
    manager = MagicMock()
    manager.start = AsyncMock(side_effect=RuntimeError("engine exploded"))
    manager.stop = AsyncMock()
    return manager


def test_server_answers_and_listens_to_mic_when_engine_fails(server):
    manager = _failing_manager()
    with patch.object(run_server, "build_tts_engine_manager", return_value=manager), \
         patch.object(run_server, "MicAnalyzer") as mic_cls, \
         patch("httpx.AsyncClient.get", AsyncMock(return_value=MagicMock(status_code=503))):
        with TestClient(run_server.app) as client:
            assert client.get("/health").status_code == 200
        mic_cls.return_value.set_muted.assert_called_with(True)
        mic_cls.return_value.start.assert_called_once()

    manager.stop.assert_awaited_once()


def test_engines_stop_even_if_an_earlier_shutdown_step_fails(server):
    manager = MagicMock(start=AsyncMock(), stop=AsyncMock())
    server.twitch_tts_service.close = AsyncMock(side_effect=RuntimeError("boom"))
    with patch.object(run_server, "build_tts_engine_manager", return_value=manager), \
         patch.object(run_server, "MicAnalyzer"):
        with pytest.raises(RuntimeError, match="boom"):
            with TestClient(run_server.app):
                pass

    manager.stop.assert_awaited_once()


async def test_utterance_recognized_after_muting_is_dropped(server, monkeypatch):
    mic = MagicMock(muted=False)
    server.mic_analyzer = mic

    async def recognize(session_id, audio):
        mic.muted = True  # the user pressed mute while STT was running
        return MagicMock(text="secret words")

    controller = MagicMock(on_recognized=AsyncMock())
    monkeypatch.setattr(server, "stt", MagicMock(recognize=recognize))
    monkeypatch.setattr(server, "controller", controller)

    await run_server.handle_mic_audio(server, b"\x00\x00")

    controller.on_recognized.assert_not_awaited()


async def test_opening_a_stuck_microphone_does_not_block_the_server(server):
    release = threading.Event()
    with patch.object(run_server, "MicAnalyzer") as mic_cls:
        mic_cls.return_value.start.side_effect = lambda: release.wait(2)
        task = asyncio.create_task(run_server.start_microphone(server))
        await asyncio.sleep(0.05)
        assert not task.done(), "the event loop was blocked while the device opened"
        release.set()
        await task

    assert server.mic_analyzer is mic_cls.return_value


@pytest.mark.parametrize("method,path", [
    ("GET", "/tts/speakers?provider=aivisspeech"),
    ("POST", "/speech/stt/start"),
    ("POST", "/speech/start"),
    ("DELETE", "/speech/models/some-model"),
])
async def test_engine_routes_wait_for_an_engine_operation_in_progress(server, monkeypatch, method, path):
    lock = asyncio.Lock()
    monkeypatch.setattr(server, "engine_lock", lock)
    ready = {"ready": False}
    transport = httpx.ASGITransport(app=run_server.app)
    with patch("routers.speech_router.get_speech_status", return_value=ready), \
         patch("routers.speech_router.remove_speech_model", return_value={}):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async with lock:
                request = asyncio.create_task(client.request(method, path))
                await asyncio.sleep(0.2)
                assert not request.done(), "the route did not wait for the engine lock"
            await request


async def test_startup_holds_the_engine_lock_while_starting(server, monkeypatch):
    monkeypatch.setattr(server, "engine_lock", asyncio.Lock())
    held = []

    async def start():
        held.append(server.engine_lock.locked())

    manager = MagicMock(start=start)
    with patch.object(run_server, "build_tts_engine_manager", return_value=manager), \
         patch.object(run_server, "MicAnalyzer"):
        await run_server.start_runtime(server)

    assert held == [True]


@pytest.mark.parametrize("kind", ["tts", "stt"])
async def test_startup_does_not_replace_an_engine_started_meanwhile(server, kind):
    server.config.settings["stt"] = {"provider": "speech_cpp", "providers": {}}
    existing = MagicMock()
    setattr(server, f"{kind}_engine_manager", existing)
    with patch.object(run_server, f"build_{kind}_engine_manager") as build, \
         patch.object(run_server, "get_speech_status", return_value={"ready": True}):
        await getattr(run_server, f"start_{kind}_engine")(server)

    build.assert_not_called()


@pytest.mark.parametrize("recognizer_name", ["local", "speech_cpp"])
async def test_recognizers_do_not_log_the_transcript(caplog, recognizer_name):
    from core.stt import LocalSpeechRecognizer, SpeechCppRecognizer

    class Fake(LocalSpeechRecognizer):
        def _do_transcribe(self, audio_float32):
            return "secretwords"

    if recognizer_name == "local":
        recognizer = Fake()
    else:
        recognizer = SpeechCppRecognizer()
        recognizer.transcribe = AsyncMock(return_value="secretwords")

    with caplog.at_level("DEBUG"):
        result = await recognizer.recognize("s", b"\x00\x00" * 160)

    assert result.text == "secretwords"
    assert "secretwords" not in caplog.text


def test_runtime_config_applies_mute_to_running_mic(monkeypatch):
    srv = run_server.parcera_server
    config = MagicMock()
    config.get.side_effect = lambda key, default=None: {"vad": {"start_muted": True}}.get(key, default)
    mic = MagicMock(_mic_device=None)
    monkeypatch.setattr(srv, "config", config)
    monkeypatch.setattr(srv, "mic_analyzer", mic)
    monkeypatch.setattr(srv, "twitch_service", MagicMock(sync_client=AsyncMock()))

    srv.apply_runtime_config()

    mic.set_muted.assert_called_with(True)


def test_parent_watch_shuts_down_when_parent_disappears():
    shutdown = MagicMock()
    with patch.object(run_server.os, "getppid", side_effect=[123, 123, 1]), \
         patch.object(run_server.time, "sleep"):
        run_server.watch_parent(123, shutdown)

    shutdown.assert_called_once()
