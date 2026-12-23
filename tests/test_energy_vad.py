"""Energy VAD: keep the start of speech, ride over dips, and always finish."""
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from core.mic_analyzer import CHUNK_FRAMES, SAMPLE_RATE, MicAnalyzer

START_DB = -30.0
PREROLL_CHUNKS = 8  # 0.256s


def chunk(db):
    return np.full((CHUNK_FRAMES, 1), int(32768 * 10 ** (db / 20)), dtype=np.int16)


LOUD, DIP, QUIET = chunk(-20), chunk(-33), chunk(-60)


@pytest.fixture
def mic():
    analyzer = MicAnalyzer(MagicMock())
    analyzer.set_threshold_db(START_DB)
    analyzer.set_timing(silence_sec=0.48, max_sec=9.6)
    analyzer.set_stt_callback(MagicMock())
    return analyzer


def drive(mic, data, count):
    with patch("asyncio.run_coroutine_threadsafe"):
        for _ in range(count):
            mic._audio_callback(data, CHUNK_FRAMES, None, None)


def sent_chunks(mic):
    """Length, in chunks, of each utterance handed to STT."""
    return [len(c.args[0]) // (2 * CHUNK_FRAMES) for c in mic._stt_callback.call_args_list]


def test_the_sound_just_before_speech_is_included(mic):
    drive(mic, QUIET, 40)
    drive(mic, LOUD, 10)
    drive(mic, QUIET, 15)

    assert sent_chunks(mic) == [PREROLL_CHUNKS + 10 + 15]
    assert mic._stt_callback.call_args.args[0][:2] == QUIET.tobytes()[:2]


def test_a_dip_just_below_the_start_level_does_not_cut_speech(mic):
    drive(mic, LOUD, 10)
    drive(mic, DIP, 40)
    drive(mic, LOUD, 10)
    drive(mic, QUIET, 15)

    assert sent_chunks(mic) == [10 + 40 + 10 + 15]


def test_a_level_below_the_start_threshold_does_not_start_speech(mic):
    drive(mic, DIP, 100)
    drive(mic, QUIET, 40)

    mic._stt_callback.assert_not_called()


def test_a_short_noise_does_not_fire(mic):
    drive(mic, LOUD, 2)
    drive(mic, QUIET, 40)

    mic._stt_callback.assert_not_called()


def test_sound_that_never_drops_still_finishes(mic):
    drive(mic, LOUD, 300)

    assert sent_chunks(mic) == [300]


def test_room_noise_just_below_the_threshold_does_not_hold_speech_open(mic):
    drive(mic, LOUD, 10)
    drive(mic, DIP, 1000)

    (length,) = sent_chunks(mic)
    assert length <= 10 + 50  # under two seconds after the speech, not the 9.6s cap


def test_audio_heard_while_muted_is_not_prepended(mic):
    mic.set_muted(True)
    drive(mic, DIP, 20)
    mic.set_muted(False)
    drive(mic, LOUD, 10)
    drive(mic, QUIET, 15)

    assert sent_chunks(mic) == [10 + 15]


@pytest.mark.parametrize("silence_sec,max_sec", [(1.0, 5.0), (0.2, 20.0)])
def test_the_configured_times_are_used(mic, silence_sec, max_sec):
    per_chunk = CHUNK_FRAMES / SAMPLE_RATE
    mic.set_timing(silence_sec=silence_sec, max_sec=max_sec)

    drive(mic, LOUD, 10)
    drive(mic, QUIET, round(silence_sec / per_chunk) - 1)
    mic._stt_callback.assert_not_called()
    drive(mic, QUIET, 1)
    assert len(sent_chunks(mic)) == 1

    drive(mic, LOUD, round(max_sec / per_chunk))
    assert len(sent_chunks(mic)) == 2


@pytest.mark.asyncio
async def test_settings_saved_while_the_device_opens_are_applied(monkeypatch):
    import run_server

    saved = {"vad": {"volume_db_threshold": -45.0, "max_duration": 5.0, "start_muted": True},
             "app": {"mic_device_id": "USB Mic"}}
    server = MagicMock()
    server.config.settings = {"vad": {}, "app": {}}
    starts = []

    class SlowMic(MicAnalyzer):
        def start(self):
            starts.append(self._mic_device)
            server.config.settings = saved  # saved while the permission prompt is up
            return True

        def stop(self):
            pass

    monkeypatch.setattr(run_server, "MicAnalyzer", SlowMic)
    await run_server.start_microphone(server)

    mic = server.mic_analyzer
    assert (mic._threshold_db, mic.muted, mic._mic_device) == (-45.0, True, "USB Mic")
    assert mic._max_chunks == round(5.0 / (CHUNK_FRAMES / SAMPLE_RATE))
    assert starts == [None, "USB Mic"]


def test_saved_settings_reach_the_microphone():
    import run_server

    server = MagicMock()
    server.vad = object()  # a VAD without any of the attributes
    server.config.get.side_effect = lambda key, default=None: {
        "vad": {"volume_db_threshold": -41.0, "silence_duration_threshold": 0.7, "max_duration": 12.0},
    }.get(key, default)
    server.mic_analyzer._mic_device = None

    run_server.ParceraServer.apply_runtime_config(server)

    server.mic_analyzer.set_threshold_db.assert_called_with(-41.0)
    server.mic_analyzer.set_timing.assert_called_with(silence_sec=0.7, max_sec=12.0)
