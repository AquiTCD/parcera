"""Silero VAD: the model hears speech, and the microphone can be switched to it."""
import logging
import shutil
import subprocess
import time
import wave
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from core import silero_vad
from core.mic_analyzer import CHUNK_FRAMES, MicAnalyzer

SILENCE = np.zeros(CHUNK_FRAMES, dtype=np.float32)


def speech_chunks(tmp_path):
    """Real speech from the macOS voice, so no recording is kept in the repository."""
    if not (shutil.which("say") and shutil.which("afconvert")):
        pytest.skip("needs macOS `say`")
    aiff, wav = tmp_path / "speech.aiff", tmp_path / "speech.wav"
    subprocess.run(["say", "-o", str(aiff), "Hello, this is a test of the voice detector."], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)], check=True)
    with wave.open(str(wav)) as audio:
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype=np.int16)
    count = len(samples) // CHUNK_FRAMES
    return samples[: count * CHUNK_FRAMES].astype(np.float32).reshape(count, CHUNK_FRAMES) / 32768.0


def test_speech_scores_high_and_silence_low(tmp_path):
    vad = silero_vad.load()
    assert max(vad.probability(c) for c in speech_chunks(tmp_path)) > 0.9

    vad.reset()
    assert max(vad.probability(SILENCE) for _ in range(20)) < 0.1


def test_inference_is_far_faster_than_a_chunk():
    vad = silero_vad.load()
    started = time.perf_counter()
    for _ in range(100):
        vad.probability(SILENCE)
    assert (time.perf_counter() - started) / 100 < 0.005


def test_a_model_that_cannot_load_is_not_fatal(tmp_path):
    assert silero_vad.load(tmp_path / "missing.onnx") is None


# ── Microphone ──────────────────────────────────────────────────────────────


class FakeSilero:
    """Scores each chunk with its first sample, so tests can script probabilities."""

    def __init__(self):
        self.resets = 0

    def probability(self, chunk):
        return float(chunk[0]) * 2  # 16384 -> 1.0

    def reset(self):
        self.resets += 1


def chunk(probability, db_level=-60):
    data = np.full((CHUNK_FRAMES, 1), int(32768 * 10 ** (db_level / 20)), dtype=np.int16)
    data[0] = int(probability * 16384)
    return data


@pytest.fixture
def fake(monkeypatch):
    model = FakeSilero()
    monkeypatch.setattr(silero_vad, "load", lambda *a: model)
    return model


def microphone(engine="silero", shadow=False):
    mic = MicAnalyzer(MagicMock())
    mic.set_threshold_db(-30)
    mic.set_timing(silence_sec=0.48, max_sec=9.6)
    mic.set_stt_callback(MagicMock())
    mic.set_engine(engine, shadow)
    return mic


def drive(mic, data, count):
    with patch("asyncio.run_coroutine_threadsafe"):
        for _ in range(count):
            mic._audio_callback(data, CHUNK_FRAMES, None, None)


def test_silero_engine_follows_the_model_not_the_volume(fake):
    mic = microphone()
    drive(mic, chunk(0.0, db_level=-10), 40)  # loud, but not speech
    drive(mic, chunk(0.0), 20)
    mic._stt_callback.assert_not_called()

    drive(mic, chunk(0.8), 10)  # quiet, but speech
    drive(mic, chunk(0.4), 30)  # above the end level: still the same utterance
    mic._stt_callback.assert_not_called()
    drive(mic, chunk(0.0), 20)
    mic._stt_callback.assert_called_once()


def test_the_model_forgets_when_audio_is_skipped_or_the_engine_changes(fake):
    mic = microphone()
    drive(mic, chunk(0.0), 3)
    before = fake.resets
    mic.set_muted(True)
    drive(mic, chunk(0.0), 3)
    mic.set_muted(False)
    drive(mic, chunk(0.0), 3)
    assert fake.resets == before + 1

    mic.set_engine("energy", False)
    mic.set_engine("silero", False)
    drive(mic, chunk(0.0), 3)
    assert fake.resets == before + 2


def test_a_model_that_cannot_load_leaves_the_volume_vad(monkeypatch):
    monkeypatch.setattr(silero_vad, "load", lambda *a: None)
    mic = microphone()
    drive(mic, chunk(0.0, db_level=-10), 10)
    drive(mic, chunk(0.0), 20)

    mic._stt_callback.assert_called_once()


def test_an_inference_error_falls_back_to_the_volume_vad(fake):
    mic = microphone()
    fake.probability = MagicMock(side_effect=RuntimeError("bad"))
    drive(mic, chunk(0.0, db_level=-10), 10)
    drive(mic, chunk(0.0), 20)

    mic._stt_callback.assert_called_once()


def test_shadow_mode_records_scores_without_changing_what_is_sent(fake, caplog):
    caplog.set_level(logging.DEBUG)
    mic = microphone(engine="energy", shadow=True)
    drive(mic, chunk(0.6, db_level=-10), 10)
    drive(mic, chunk(0.0), 20)
    drive(mic, chunk(0.9), 10)  # too quiet for the volume VAD
    drive(mic, chunk(0.0), 20)

    mic._stt_callback.assert_called_once()
    records = [r for r in caplog.records if r.name == "parcera.vad"]
    assert [r.cat for r in records] == ["trace", "trace"]
    assert records[0].data["max_probability"] == pytest.approx(0.6, abs=0.01)
    assert records[1].data["missed_by_volume"] is True
