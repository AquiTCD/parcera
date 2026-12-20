import asyncio
import io
import wave

import pytest

from src.core.playback_coordinator import PlaybackCoordinator, calculate_wav_duration_seconds


def _make_wav(duration_sec: float, sample_rate: int = 48000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def test_calculate_wav_duration_seconds():
    wav = _make_wav(0.5, sample_rate=48000)
    assert calculate_wav_duration_seconds(wav) == pytest.approx(0.5, abs=0.01)
    assert calculate_wav_duration_seconds(b"") == 0.0
    assert calculate_wav_duration_seconds(b"not-a-wav", default_sec=3.0) == 3.0

    # Streaming/unknown WAV header with absurd duration falls back to default_sec
    fake_stream = bytearray(wav)
    # Patch data chunk size and RIFF size to simulate huge frame count
    import struct
    data_idx = fake_stream.index(b"data")
    fake_stream[data_idx + 4 : data_idx + 8] = struct.pack("<I", 0x7FFFFF00)
    assert calculate_wav_duration_seconds(bytes(fake_stream), default_sec=4.0) == 4.0


@pytest.mark.asyncio
async def test_fifo_ticket_order_even_if_second_synthesizes_faster():
    coord = PlaybackCoordinator(safety_margin_sec=0.5)
    events = []

    # Reserve TTS first (slow synth), then AI second (fast synth).
    t_tts = coord.reserve("tts", utterance_id="tts-1")
    t_ai = coord.reserve("ai", utterance_id="ai-1")

    async def run_tts():
        try:
            await asyncio.sleep(0.05)  # slower synthesis
            ok = await coord.wait_turn(t_tts)
            assert ok is True
            events.append("tts_start")
            coord.begin_playback(t_tts, ["obs-tts"])
            await asyncio.sleep(0.02)
            coord.notify_done("tts-1", "obs-tts")
            await coord.wait_playback_done(t_tts)
            events.append("tts_end")
        finally:
            coord.finish_ticket(t_tts)

    async def run_ai():
        try:
            # Faster synthesis — reaches wait_turn before TTS finishes synth
            ok = await coord.wait_turn(t_ai)
            assert ok is True
            events.append("ai_start")
            coord.begin_playback(t_ai, ["parcera-session"])
            coord.notify_done("ai-1", "parcera-session")
            await coord.wait_playback_done(t_ai)
            events.append("ai_end")
        finally:
            coord.finish_ticket(t_ai)

    await asyncio.gather(run_tts(), run_ai())
    assert events == ["tts_start", "tts_end", "ai_start", "ai_end"]


@pytest.mark.asyncio
async def test_multiple_clients_expected_acks_and_disconnect_release():
    coord = PlaybackCoordinator(safety_margin_sec=0.5)
    t_ai = coord.reserve("ai", utterance_id="ai-multi")
    assert await coord.wait_turn(t_ai) is True

    coord.begin_playback(t_ai, ["parcera-session", "obs-ai-1"])
    wait_task = asyncio.create_task(coord.wait_playback_done(t_ai, timeout=1.0))

    # First client done -> still waiting for obs-ai-1
    assert coord.notify_done("ai-multi", "parcera-session") is True
    await asyncio.sleep(0.02)
    assert not wait_task.done()

    # Second client disconnects -> releases immediately
    coord.on_client_disconnected("obs-ai-1")
    result = await asyncio.wait_for(wait_task, timeout=0.5)
    assert result is True
    coord.finish_ticket(t_ai)


@pytest.mark.asyncio
async def test_zero_clients_skips_immediately_and_timeout_releases():
    coord = PlaybackCoordinator(safety_margin_sec=0.05)

    t0 = coord.reserve("tts", utterance_id="tts-zero")
    assert await coord.wait_turn(t0) is True
    coord.begin_playback(t0, [])
    assert await asyncio.wait_for(coord.wait_playback_done(t0), timeout=0.1) is True
    coord.finish_ticket(t0)

    t1 = coord.reserve("tts", utterance_id="tts-timeout")
    assert await coord.wait_turn(t1) is True
    coord.add_audio_duration(t1, _make_wav(0.05))
    coord.begin_playback(t1, ["obs-tts"])
    # No playback_done sent -> safety timeout frees it without deadlock
    assert await coord.wait_playback_done(t1) is False
    coord.finish_ticket(t1)
    assert coord.queue_size == 0


@pytest.mark.asyncio
async def test_max_tts_queue_drops_oldest_pending_tts_without_touching_ai():
    coord = PlaybackCoordinator()
    t_active = coord.reserve("tts", utterance_id="tts-active", max_tts_queue_size=2)
    t_ai = coord.reserve("ai", utterance_id="ai-safe")
    t_p1 = coord.reserve("tts", utterance_id="tts-p1", max_tts_queue_size=2)
    t_p2 = coord.reserve("tts", utterance_id="tts-p2", max_tts_queue_size=2)
    # Adding 3rd pending TTS drops tts-p1 (oldest pending TTS), keeps ai-safe and tts-p2
    t_p3 = coord.reserve("tts", utterance_id="tts-p3", max_tts_queue_size=2)

    assert t_active.cancelled is False
    assert t_ai.cancelled is False
    assert t_p1.cancelled is True
    assert t_p2.cancelled is False
    assert t_p3.cancelled is False

    assert await coord.wait_turn(t_p1) is False

    coord.finish_ticket(t_active)
    assert await coord.wait_turn(t_ai) is True
    coord.finish_ticket(t_ai)
    assert await coord.wait_turn(t_p2) is True
    coord.finish_ticket(t_p2)
    assert await coord.wait_turn(t_p3) is True
    coord.finish_ticket(t_p3)
    assert coord.queue_size == 0
