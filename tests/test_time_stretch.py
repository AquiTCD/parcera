"""speech.cpp synthesizes at normal speed; Parcera changes the speed without moving the pitch."""
import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import numpy as np
import pytest

from core.time_stretch import change_wav_speed, time_stretch
from core.tts import OpenAICompatibleTTS

SR = 48000


def tone(seconds, freq=220.0, amp=8000.0):
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def wav(samples, channels=1, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(SR)
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def seconds(data):
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / w.getframerate()


def peak_freq(x):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.argmax(spec) * SR / len(x)


@pytest.mark.parametrize("rate", [0.5, 0.8, 1.3, 1.5])
def test_length_follows_the_rate_and_pitch_does_not(rate):
    out = time_stretch(tone(2.0), SR, rate)
    assert abs(len(out) / SR - 2.0 / rate) <= 0.01  # the end may land 10 ms off
    assert abs(peak_freq(out) - 220.0) < 2.0
    assert out.dtype == np.int16


def test_volume_is_steady():
    out = time_stretch(tone(2.0), SR, 1.3).astype(float)
    block = SR // 50
    rms = [np.sqrt(np.mean(out[i:i + block] ** 2)) for i in range(block, len(out) - 2 * block, block)]
    assert min(rms) > 0.85 * max(rms)


def test_the_very_last_milliseconds_are_kept():
    for extra in range(0, 1500, 97):  # any length, so frames do not happen to line up
        x = np.zeros(SR + extra, dtype=np.int16)
        x[-240:] = tone(0.005, freq=1000.0)
        out = time_stretch(x, SR, 1.3).astype(float)
        assert np.abs(out[-240:]).max() > 6000, extra


@pytest.mark.parametrize("rate", [0.5, 0.8, 1.1, 1.2, 1.3, 1.5])
def test_the_last_60_ms_come_out_untouched(rate):
    noise = np.random.default_rng(0).integers(-8000, 8000, SR * 2).astype(np.int16)
    last = SR * 60 // 1000
    for extra in range(0, 1500, 97):
        x = noise[:SR + extra]

        assert np.array_equal(time_stretch(x, SR, rate)[-last:], x[-last:]), extra


@pytest.mark.parametrize("rate", [1.1, 1.3, 1.5])
@pytest.mark.parametrize("burst_ms", [20, 30])
def test_a_consonant_length_sound_near_the_end_survives(rate, burst_ms):
    burst = tone(burst_ms / 1000, freq=1000.0)
    for before_ms in range(0, 200, 5):
        for extra in range(0, 1500, 211):
            x = np.zeros(SR + extra, dtype=np.int16)
            end = len(x) - SR * before_ms // 1000
            x[end - len(burst):end] = burst
            out = time_stretch(x, SR, rate).astype(float)
            assert np.abs(out).max() > 4000, (before_ms, extra)


def voice(samples, pitch):
    t = np.arange(samples) / SR
    return sum(4000 / k * np.sin(2 * np.pi * pitch * k * t) for k in (1, 2, 3)).astype(np.int16)


@pytest.mark.parametrize("rate", [0.8, 1.2, 1.5])
@pytest.mark.parametrize("pitch", [120, 180, 250])
def test_a_vowel_does_not_dip_where_the_copied_end_joins(rate, pitch):
    period = SR // pitch
    for extra in range(0, 1500, 97):
        out = time_stretch(voice(SR + extra, pitch), SR, rate).astype(float)
        level = lambda at: np.sqrt(np.mean(out[at:at + period] ** 2))
        usual = np.median([level(at) for at in range(SR // 10, len(out) - SR // 5, period)])
        join = range(len(out) - SR // 10, len(out) - SR // 20, period // 8)

        assert min(level(at) for at in join) > 0.8 * usual, extra


def test_a_clip_too_short_to_stretch_evenly_is_left_alone():
    short = voice(SR // 5, 180)  # 200 ms: the rest would have to run at more than twice the speed

    assert time_stretch(short, SR, 1.5) is short
    assert len(time_stretch(voice(SR // 2, 180), SR, 1.5)) < SR // 2


def test_an_odd_number_of_bytes_is_not_turned_into_silence():
    source = wav(tone(1.0)) [:-1]

    assert abs(seconds(change_wav_speed(source, 1.25)) - 0.8) < 0.01


def test_wav_is_changed_and_speed_is_limited_to_the_supported_range():
    source = wav(tone(3.0))
    assert abs(seconds(change_wav_speed(source, 1.5)) - 2.0) < 0.01
    assert abs(seconds(change_wav_speed(source, 2.0)) - 2.0) < 0.01  # capped at 1.5
    assert abs(seconds(change_wav_speed(source, 0.1)) - 6.0) < 0.01  # floored at 0.5


@pytest.mark.parametrize("data, speed", [
    (wav(tone(1.0)), None),
    (wav(tone(1.0)), 1.0),
    (b"RIFFfakewav", 1.3),
    (b"", 1.3),
    (wav(tone(1.0), channels=2), 1.3),
    (wav(tone(0.01)), 1.3),
])
def test_what_cannot_or_need_not_change_is_returned_as_is(data, speed):
    assert change_wav_speed(data, speed) == data


def engine_returning(data):
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = MagicMock(content=data, raise_for_status=MagicMock())
    return client


@pytest.mark.anyio
async def test_replies_are_synthesized_at_normal_speed_then_changed():
    source = wav(tone(3.0))
    tts = OpenAICompatibleTTS(base_url="http://x", speed=1.5, continue_speech=True)
    tts.http_client = engine_returning(source)

    out = await tts.synthesize("こんにちは")

    assert "speed" not in tts.http_client.post.call_args.kwargs["json"]
    assert abs(seconds(out) - 2.0) < 0.01
    # The next sentence continues from what the engine made, not from the changed audio.
    import base64

    assert base64.b64decode(tts._last_audio_b64) == source


@pytest.mark.anyio
async def test_a_format_that_cannot_be_changed_still_asks_the_engine_for_the_speed():
    tts = OpenAICompatibleTTS(base_url="http://x", speed=1.3, response_format="mp3")
    tts.http_client = engine_returning(b"mp3")

    assert await tts.synthesize("こんにちは") == b"mp3"
    assert tts.http_client.post.call_args.kwargs["json"]["speed"] == 1.3


@pytest.mark.anyio
async def test_read_aloud_uses_its_own_speed():
    from services.twitch_tts_service import TwitchTTSService

    service = TwitchTTSService(SimpleNamespace())
    client = engine_returning(wav(tone(3.0)))
    with patch.object(service, "_get_http_client", return_value=client):
        out = await service.synthesize_comment("こんにちは", {"voice": "v", "speed": 1.5}, {})

    assert "speed" not in client.post.call_args.kwargs["json"]
    assert abs(seconds(out) - 2.0) < 0.01


@pytest.mark.anyio
async def test_test_playback_sounds_like_the_real_thing():
    from routers.tts_router import _synthesize_speech_cpp_wav

    client = engine_returning(wav(tone(3.0)))
    client.__aenter__.return_value = client
    with patch("routers.tts_router.httpx.AsyncClient", return_value=client):
        out = await _synthesize_speech_cpp_wav({}, "こんにちは", "v", 1.5)

    assert "speed" not in client.post.call_args.kwargs["json"]
    assert abs(seconds(out) - 2.0) < 0.01
