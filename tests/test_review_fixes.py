"""Regressions found in review: mic gating, secrets, utterance ids, unlogged drops."""
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from core import logsetup
from core.mic_analyzer import CHUNK_FRAMES, MicAnalyzer
from core.playback_coordinator import PlaybackCoordinator

LOUD = np.full((CHUNK_FRAMES, 1), 8000, dtype=np.int16)
SILENT = np.zeros((CHUNK_FRAMES, 1), dtype=np.int16)


def ignored(caplog):
    return [r.data["reason"] for r in caplog.records if r.name == "parcera.ignored"]


@pytest.fixture(autouse=True)
def _levels(caplog):
    caplog.set_level(logging.DEBUG)


def mic_analyzer():
    mic = MicAnalyzer(MagicMock())
    mic.set_threshold_db(-30)
    mic.set_stt_callback(MagicMock())
    return mic


def drive(mic, chunk, count):
    with patch("asyncio.run_coroutine_threadsafe"):
        for _ in range(count):
            mic._audio_callback(chunk, CHUNK_FRAMES, None, None)


def test_audio_heard_while_the_ai_is_busy_never_reaches_stt(caplog):
    mic = mic_analyzer()
    busy = True
    mic.set_busy_gate(lambda: busy)
    drive(mic, LOUD, 20)
    busy = False
    drive(mic, SILENT, 40)  # the tail of the AI's voice must not flush

    mic._stt_callback.assert_not_called()
    assert ignored(caplog) == ["ai_busy"]


def test_muting_mid_speech_is_logged(caplog):
    mic = mic_analyzer()
    drive(mic, LOUD, 5)
    mic.set_muted(True)
    drive(mic, LOUD, 5)

    assert ignored(caplog) == ["muted"]


def test_coordinator_is_occupied_while_the_ai_answers_or_audio_plays():
    coord = PlaybackCoordinator()
    assert coord.ai_occupied() is False

    # Comment read-aloud never closes the mic: the streamer keeps talking over it.
    tts = coord.reserve("tts")
    coord.begin_playback(tts, ["client"])
    assert coord.ai_occupied() is False
    coord.finish_ticket(tts)

    ai = coord.reserve("ai")
    assert coord.ai_occupied() is True
    coord.finish_ticket(ai)
    assert coord.ai_occupied() is False


@pytest.mark.asyncio
async def test_the_mic_stays_closed_for_a_whole_turn():
    import run_server

    server = MagicMock()
    server.mic_analyzer.muted = False
    server.mic_turn_deadline = 0.0
    server.playback_coordinator = PlaybackCoordinator()
    server.stt.recognize = AsyncMock(return_value=MagicMock(text="hello there"))
    server.controller.on_recognized = AsyncMock(return_value=True)
    server._broadcast_json = AsyncMock()
    server.get_ai_playback_clients.return_value = []
    blocked = []

    async def invoke(request):
        blocked.append(run_server.mic_is_blocked(server))
        yield MagicMock(type="chunk", text="hi", audio_data=None)

    server.aiavatar_server.sts.invoke = invoke
    await run_server.handle_mic_audio(server, b"audio")

    assert blocked == [True]
    assert run_server.mic_is_blocked(server) is False


@pytest.mark.asyncio
async def test_a_stalled_llm_does_not_keep_the_mic_closed(monkeypatch):
    import asyncio

    import run_server

    monkeypatch.setattr(run_server, "AI_TURN_TIMEOUT_SEC", 0.05)
    server = MagicMock()
    server.mic_analyzer.muted = False
    server.mic_turn_deadline = 0.0
    server.playback_coordinator = PlaybackCoordinator()
    server.stt.recognize = AsyncMock(return_value=MagicMock(text="hello there"))
    server.controller.on_recognized = AsyncMock(return_value=True)
    server._broadcast_json = AsyncMock()

    async def never_replies(request):
        await asyncio.Event().wait()
        yield

    server.aiavatar_server.sts.invoke = never_replies
    await asyncio.wait_for(run_server.handle_mic_audio(server, b"audio"), 5)

    assert run_server.mic_is_blocked(server) is False
    assert server.playback_coordinator.queue_size == 0
    # The UI was told "thinking"; without an end it ignores the turns that follow.
    thinking, end = [c.args[0] for c in server._broadcast_json.await_args_list]
    assert (end["type"], end["utterance_id"]) == ("error", thinking["utterance_id"])


@pytest.mark.asyncio
async def test_a_stalled_twitch_reply_also_tells_the_ui_it_ended(monkeypatch):
    import asyncio

    from services import twitch_service

    monkeypatch.setattr(twitch_service, "AI_TURN_TIMEOUT_SEC", 0.05)
    server = MagicMock()
    server.playback_coordinator = PlaybackCoordinator()
    bridge = AsyncMock()
    server.aiavatar_server.websockets.get.return_value = bridge

    async def never_replies(request):
        await asyncio.Event().wait()
        yield

    server.aiavatar_server.sts.invoke = never_replies
    service = twitch_service.TwitchService(server)
    await asyncio.wait_for(service._invoke_response("viewer", "hello"), 5)

    thinking, end = [c.args[0] for c in bridge.send_json.await_args_list]
    assert (end["type"], end["utterance_id"]) == ("error", thinking["utterance_id"])


def test_each_utterance_dropped_while_closed_is_logged(caplog):
    mic = mic_analyzer()
    mic.set_busy_gate(lambda: True)
    for _ in range(3):
        drive(mic, LOUD, 20)
        drive(mic, SILENT, 40)

    assert ignored(caplog) == ["ai_busy"] * 3


def test_dropped_tts_ticket_is_marked():
    coord = PlaybackCoordinator()
    coord.reserve("tts")  # head, already active
    pending = coord.reserve("tts")
    coord.reserve("tts", max_tts_queue_size=1)

    assert pending.dropped is True


@pytest.mark.parametrize("order", [("abcdefgh12", "abcdefgh12-the-rest"), ("abcdefgh12-the-rest", "abcdefgh12")])
def test_a_secret_that_prefixes_another_does_not_expose_the_rest(order):
    for secret in order:
        logsetup.register_secret(secret)
    try:
        assert logsetup.redact("key is abcdefgh12-the-rest") == "key is ***"
    finally:
        logsetup._secrets.clear()


def test_env_secrets_can_be_registered_after_setup(monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "from-dotenv-123456")
    logsetup.register_env_secrets()
    try:
        assert logsetup.redact("from-dotenv-123456") == "***"
    finally:
        logsetup._secrets.clear()


@pytest.mark.asyncio
async def test_token_refreshed_during_sign_in_is_masked():
    from core.twitch_client import TwitchClient

    twitch = MagicMock()
    twitch.close = AsyncMock()

    async def authenticate(**kwargs):
        # twitchAPI refreshes an expired token inside this call.
        await twitch.user_auth_refresh_callback("new-access-token", "new-refresh-token")

    twitch.set_user_authentication = authenticate
    with patch("core.twitch_client.Twitch", AsyncMock(return_value=twitch)):
        await TwitchClient("id", "secret-value").initialize("old-access-token", "old-refresh-token")
    try:
        assert logsetup.redact("new-access-token new-refresh-token") == "*** ***"
    finally:
        logsetup._secrets.clear()


@pytest.mark.asyncio
async def test_each_queued_twitch_event_gets_its_own_id_from_the_first_line():
    import asyncio

    from services.twitch_service import TwitchService

    server = MagicMock()
    server.config.get.return_value = {"user_cooldown": 0, "global_cooldown": 0, "response_speed": "instant"}
    server.is_busy.return_value = False
    service = TwitchService(server)
    seen = []

    async def respond(*args, **kwargs):
        seen.append(logsetup.current_uid.get())

    service._invoke_response = respond
    await service.enqueue("a", "one")
    await service.enqueue("b", "two")
    task = asyncio.create_task(service.process_queue())
    await asyncio.wait_for(service.queue.join(), 5)
    task.cancel()

    assert len(set(seen)) == 2 and all(seen)
