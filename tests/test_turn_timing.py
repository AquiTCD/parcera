"""The timing line tells how much sooner a reply could have started if it were streamed."""
import asyncio
import io
import logging
import wave
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.playback_coordinator import PlaybackCoordinator

STEP = 0.05


def make_server():
    server = MagicMock()
    server.mic_analyzer.muted = False
    server.mic_turn_deadline = 0.0
    server.playback_coordinator = PlaybackCoordinator()
    server.stt.recognize = AsyncMock(return_value=MagicMock(text="hello there"))
    server.controller.on_recognized = AsyncMock(return_value=True)
    server.controller.on_response = AsyncMock()
    server._broadcast_json = AsyncMock()
    server.get_ai_playback_clients.return_value = []
    server.llm.model = "some-model"
    return server


def two_sentences():
    async def invoke(request):
        for text in ("one.", "two."):
            await asyncio.sleep(STEP)
            yield MagicMock(type="chunk", text=text, audio_data=b"wav")
        yield MagicMock(type="final", text="one.two.", audio_data=None)

    return invoke


def timing(caplog):
    return [r.data for r in caplog.records if r.name == "parcera.timing"]


@pytest.mark.asyncio
async def test_a_turn_logs_when_audio_was_ready_and_sent(caplog):
    import run_server

    caplog.set_level(logging.INFO)
    server = make_server()
    server.aiavatar_server.sts.invoke = two_sentences()

    await run_server.handle_mic_audio(server, b"audio")

    [data] = timing(caplog)
    assert data["stt_sec"] <= data["first_audio_ready_sec"]
    assert data["first_audio_ready_sec"] < data["all_audio_ready_sec"]
    assert data["all_audio_ready_sec"] <= data["first_audio_sent_sec"]
    # The first sentence waited for the second one.
    assert data["streaming_gain_sec"] >= STEP * 0.8
    assert data["audio_chunks"] == 2
    assert data["llm_model"] == "some-model"
    assert data["tts"] == "MagicMock"


@pytest.mark.asyncio
async def test_time_spent_behind_read_aloud_is_not_counted_as_gain(caplog):
    import run_server

    caplog.set_level(logging.INFO)
    server = make_server()
    server.aiavatar_server.sts.invoke = two_sentences()
    coord = server.playback_coordinator
    read_aloud = coord.reserve("tts")

    async def finish_later():
        await asyncio.sleep(STEP * 4)
        coord.finish_ticket(read_aloud)

    await asyncio.gather(run_server.handle_mic_audio(server, b"audio"), finish_later())

    [data] = timing(caplog)
    assert data["streaming_gain_sec"] < STEP * 0.8


def wav(seconds):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(1000)
        wf.writeframes(b"\x00\x00" * int(seconds * 1000))
    return buf.getvalue()


@pytest.mark.parametrize("ready, gaps", [
    ([1.0, 2.0], (0.0, 0.0)),    # the second sentence is ready before the first ends
    ([1.0, 4.5], (1.5, 1.5)),    # the first ends at 3.0 and the second comes at 4.5
    ([1.0, 4.0, 7.0], (2.0, 1.0)),
])
def test_silence_between_sentences_is_predicted_for_streaming(ready, gaps):
    import run_server

    chunks = [(at, wav(2.0)) for at in ready]

    assert run_server._streaming_gaps(chunks, turn_granted=0.0) == pytest.approx(gaps)


def test_silence_is_unknown_when_a_length_cannot_be_read():
    import run_server

    assert run_server._streaming_gaps([(1.0, b"not a wav")], turn_granted=0.0) == (None, None)


@pytest.mark.asyncio
async def test_a_turn_answered_by_the_fallback_names_its_model(caplog):
    import run_server

    caplog.set_level(logging.INFO)
    server = make_server()
    server.llm._active_turn_is_secondary = True
    server.llm.secondary.model = "fallback-model"
    server.aiavatar_server.sts.invoke = two_sentences()

    await run_server.handle_mic_audio(server, b"audio")

    assert timing(caplog)[0]["llm_model"] == "fallback-model"


@pytest.mark.asyncio
async def test_a_later_turn_does_not_change_the_model_named(caplog):
    import run_server

    caplog.set_level(logging.INFO)
    server = make_server()
    server.llm._active_turn_is_secondary = True
    server.llm.secondary.model = "fallback-model"
    server.aiavatar_server.sts.invoke = two_sentences()

    async def another_turn_starts(message):
        if message["type"] != "thinking":
            server.llm._active_turn_is_secondary = False

    server._broadcast_json.side_effect = another_turn_starts

    await run_server.handle_mic_audio(server, b"audio")

    assert timing(caplog)[0]["llm_model"] == "fallback-model"


@pytest.mark.asyncio
async def test_a_failing_timing_line_does_not_break_the_turn(caplog, monkeypatch):
    import run_server

    monkeypatch.setattr(run_server, "_log_turn_timing", MagicMock(side_effect=RuntimeError("boom")))
    server = make_server()
    server.aiavatar_server.sts.invoke = two_sentences()
    server.get_ai_playback_clients.return_value = [("parcera-session", None)]
    server.playback_coordinator.wait_playback_done = AsyncMock()

    await run_server.handle_mic_audio(server, b"audio")

    server.playback_coordinator.wait_playback_done.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_reply_without_audio_logs_no_timing(caplog):
    import run_server

    caplog.set_level(logging.INFO)
    server = make_server()

    async def invoke(request):
        yield MagicMock(type="final", text="", audio_data=None)

    server.aiavatar_server.sts.invoke = invoke

    await run_server.handle_mic_audio(server, b"audio")

    assert timing(caplog) == []
