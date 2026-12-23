"""
MicAnalyzer: sounddevice-based microphone capture for OBS Browser Source support.

Captures audio from the system microphone, then:
1. Broadcasts user_lipsync events (vowel + amplitude + speaking) to all WS clients
2. Feeds audio to the STT pipeline via a simple energy-based VAD

The ``amplitude`` field carries the raw linear RMS so the frontend peak meter
reflects the actual physical level — allowing users to calibrate
``vad.volume_db_threshold`` against what they see on the meter.
The ``speaking`` field is the VAD decision at the Python threshold, freeing
the frontend from running a redundant amplitude comparison.
"""

import asyncio
import logging
from collections import deque
from typing import Any, Coroutine, Optional, Callable

import numpy as np

from core import silero_vad
from core.ignore import IgnoreReason, log_ignored
from core.logsetup import log_event

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
CHUNK_FRAMES = 512  # ~32ms per callback at 16kHz
SILENCE_CHUNKS_TO_FLUSH = 15  # ~480ms of post-speech silence before STT trigger
MIN_SPEECH_CHUNKS = 5         # ~160ms minimum speech to reject brief noise spikes
MAX_SPEECH_CHUNKS = 300       # ~9.6s max before forcing an early STT flush
PREROLL_CHUNKS = 8            # ~0.25s kept from before speech is detected
END_THRESHOLD_MARGIN_DB = 6.0  # speech ends this far below the level that starts it
# How long that lower level keeps an utterance open by itself (~1s): room noise
# can sit there for ever.
MAX_MARGIN_CHUNKS = 31
SILERO_START, SILERO_END = 0.5, 0.35  # speech probability that starts / keeps an utterance

# Spectral centroid boundaries (Hz) for Japanese vowel classification.
# Matches the thresholds used in ui/renderer/lib/audio.ts VOWEL_BOUNDARIES_HZ.
_VOWEL_BOUNDARIES_HZ = {'u': 600, 'o': 1500, 'a': 3000, 'e': 5000}


def _log_shadow(scores: list, missed_by_volume: bool) -> None:
    seconds = len(scores) * CHUNK_FRAMES / SAMPLE_RATE
    highest = max(scores)
    log_event(
        logging.getLogger("parcera.vad"),
        "trace",
        ("Silero heard speech the volume VAD missed" if missed_by_volume else "Silero scores for an utterance")
        + f": {seconds:.2f}s, max {highest:.2f}",
        max_probability=round(highest, 3),
        mean_probability=round(sum(scores) / len(scores), 3),
        duration_sec=round(seconds, 2),
        missed_by_volume=missed_by_volume,
        visible=False,
    )


class MicAnalyzer:
    """
    Captures microphone audio via sounddevice and performs two duties:
    - Broadcasts ``user_lipsync`` JSON events to all connected WebSocket clients
      (used by both OBS Browser Source and the Tauri User Window).
    - Runs a lightweight energy-based VAD and feeds detected utterances to the
      STT pipeline.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._stream: Optional[Any] = None
        self._mic_device: Optional[str] = None
        # Default threshold tuned for typical system microphone without browser AGC.
        # Users adjust vad.volume_db_threshold in settings to match their meter reading.
        self._threshold_db: float = -35.0

        # VAD state
        self._vad_buffer: list[bytes] = []
        self._is_speaking: bool = False
        self._silence_count: int = 0
        self._speech_chunk_count: int = 0  # chunks above the start threshold
        self._margin_chunks: int = 0       # chunks since the level was last above it
        self._total_chunks: int = 0
        self._preroll: deque[bytes] = deque(maxlen=PREROLL_CHUNKS)
        self._silence_limit: int = SILENCE_CHUNKS_TO_FLUSH
        self._max_chunks: int = MAX_SPEECH_CHUNKS

        # Silero: used when selected, or alongside the volume VAD in shadow mode.
        self._engine: str = "energy"
        self._shadow: bool = False
        self._silero: Optional[silero_vad.SileroVad] = None
        self._restart: bool = False       # engine or stream changed
        self._model_stale: bool = False   # audio was skipped
        self._shadow_scores: list[float] = []
        self._missed_scores: list[float] = []

        # Written by the event loop, read by the audio thread. Only the audio thread
        # touches the VAD state.
        self.muted: bool = False
        self._busy_gate: Callable[[], bool] = lambda: False
        # Quiet chunks seen while closed; enough of them ends one dropped utterance.
        self._blocked_quiet: int = SILENCE_CHUNKS_TO_FLUSH

        # Callbacks (set before calling start())
        self._stt_callback: Optional[Callable[[bytes], Coroutine[Any, Any, None]]] = None
        self._broadcast_callback: Optional[Callable[[dict], Coroutine[Any, Any, None]]] = None

    # ── Configuration ─────────────────────────────────────────────────────────

    def set_stt_callback(self, callback: Callable[[bytes], Coroutine[Any, Any, None]]) -> None:
        self._stt_callback = callback

    def set_broadcast_callback(self, callback: Callable[[dict], Coroutine[Any, Any, None]]) -> None:
        self._broadcast_callback = callback

    def set_threshold_db(self, db: float) -> None:
        self._threshold_db = db

    def set_engine(self, engine: str, shadow: bool) -> None:
        """Choose "energy" or "silero"; `shadow` also scores energy VAD audio with Silero."""
        if (engine == "silero" or shadow) and self._silero is None:
            self._silero = silero_vad.load()
        chosen = "silero" if engine == "silero" and self._silero is not None else "energy"
        if chosen != self._engine:
            self._restart = True
        self._engine = chosen
        self._shadow = bool(shadow) and chosen == "energy" and self._silero is not None

    def set_mic_device(self, device: Optional[str]) -> None:
        self._mic_device = None if (not device or device == 'default') else device

    def _log_blocked(self, speaking: bool) -> None:
        """Log each utterance dropped by the gate once, not once per chunk."""
        if not speaking:
            self._blocked_quiet += 1
            return
        if self._blocked_quiet >= SILENCE_CHUNKS_TO_FLUSH:
            log_ignored(IgnoreReason.AI_BUSY)
        self._blocked_quiet = 0

    def set_busy_gate(self, is_busy: Callable[[], bool]) -> None:
        """While `is_busy` is true, audio is dropped before STT (PRD "First-Wins").

        Called from the audio thread. It also keeps the AI from hearing itself.
        """
        self._busy_gate = is_busy

    def set_muted(self, muted: bool) -> None:
        """While muted, audio is never buffered or sent to STT."""
        self.muted = bool(muted)

    def set_timing(self, silence_sec: float, max_sec: float) -> None:
        """How much silence ends an utterance, and the longest one may run."""
        per_chunk = CHUNK_FRAMES / SAMPLE_RATE
        self._silence_limit = max(1, round(silence_sec / per_chunk))
        self._max_chunks = max(MIN_SPEECH_CHUNKS, round(max_sec / per_chunk))

    def _reset_vad(self) -> None:
        self._vad_buffer = []
        self._preroll.clear()
        self._is_speaking = False
        self._silence_count = 0
        self._speech_chunk_count = 0
        self._margin_chunks = 0
        self._total_chunks = 0
        self._shadow_scores: list[float] = []
        self._missed_scores: list[float] = []

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> bool:
        """Open the input device. False if it could not be opened (already logged)."""
        try:
            import sounddevice as sd  # type: ignore[import-untyped]  # lazy import — optional dependency
            self._restart = True  # nothing from an earlier stream carries over
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype='int16',
                blocksize=CHUNK_FRAMES,
                device=self._mic_device,
                callback=self._audio_callback,
            )
            self._stream.start()
            logger.info(
                f"MicAnalyzer started (device={self._mic_device or 'default'}, "
                f"threshold={self._threshold_db}dB)"
            )
        except Exception as e:
            logger.error(f"MicAnalyzer failed to start: {e}")
            return False
        return True

    def stop(self) -> None:
        if self._stream:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as e:
                logger.warning(f"MicAnalyzer stop error: {e}")
            self._stream = None
            logger.info("MicAnalyzer stopped")

    # ── Audio Processing (sounddevice callback — runs in a C thread) ──────────

    def _audio_callback(self, indata, frames, time, status) -> None:
        audio_int16 = indata[:, 0].copy()  # mono, shape (frames,), dtype int16
        audio_float = audio_int16.astype(np.float32) / 32768.0

        rms = float(np.sqrt(np.mean(audio_float ** 2)))
        db = 20.0 * np.log10(max(rms, 1e-10))
        speaking = bool(db > self._threshold_db)

        # --- Lipsync broadcast ---
        # amplitude = raw linear RMS so the frontend peak meter shows the
        # physical signal level, making vad.volume_db_threshold calibratable.
        vowel = self._estimate_vowel(audio_float, rms)
        if self._broadcast_callback:
            asyncio.run_coroutine_threadsafe(
                self._broadcast_callback({
                    "type": "user_lipsync",
                    "vowel": vowel,
                    "amplitude": rms,
                    "speaking": speaking,
                }),
                self._loop,
            )

        # --- Energy VAD for STT ---
        if self.muted:
            if self._is_speaking:
                log_ignored(IgnoreReason.MUTED)
            self._skip_audio()
        elif self._busy_gate():
            self._log_blocked(speaking)
            self._skip_audio()
        elif self._stt_callback:
            self._blocked_quiet = SILENCE_CHUNKS_TO_FLUSH
            if self._restart:
                self._restart = False
                self._skip_audio()
            probability = self._score(audio_float)
            if self._engine == "silero" and probability is not None:
                speaking = probability >= SILERO_START
                ongoing = probability >= SILERO_END
            else:
                # Once started, only a clearly lower level counts as silence.
                self._margin_chunks = 0 if speaking or not self._is_speaking else self._margin_chunks + 1
                ongoing = (db > self._threshold_db - END_THRESHOLD_MARGIN_DB
                           and self._margin_chunks <= MAX_MARGIN_CHUNKS)
                if self._shadow and probability is not None:
                    self._record_shadow(probability, speaking)
            self._detect_speech(audio_int16.tobytes(), speaking, ongoing)

    def _skip_audio(self) -> None:
        """Drop the utterance in progress; the next audio does not follow on."""
        self._reset_vad()
        self._model_stale = True

    def _score(self, audio: np.ndarray) -> Optional[float]:
        silero = self._silero
        if silero is None or not (self._engine == "silero" or self._shadow):
            return None
        try:
            if self._model_stale:
                self._model_stale = False
                silero.reset()
            return silero.probability(audio)
        except Exception as e:
            logger.warning(f"Silero VAD failed, using the volume VAD: {e}")
            self._silero, self._engine, self._shadow = None, "energy", False
            return None

    def _record_shadow(self, probability: float, speaking: bool) -> None:
        """Collect what Silero thought, next to what the volume VAD did."""
        if self._is_speaking or speaking:
            self._shadow_scores.append(probability)
            self._missed_scores = []
        elif probability >= SILERO_START or (self._missed_scores and probability >= SILERO_END):
            self._missed_scores.append(probability)
        elif self._missed_scores:
            if len(self._missed_scores) >= MIN_SPEECH_CHUNKS:
                _log_shadow(self._missed_scores, missed_by_volume=True)
            self._missed_scores = []

    def _detect_speech(self, data: bytes, speaking: bool, ongoing: bool) -> None:
        """`speaking` can start an utterance; `ongoing` is enough to keep it going."""
        if not self._is_speaking:
            if not speaking:
                self._preroll.append(data)
                return
            # Speech begins quietly: keep what came just before it.
            self._is_speaking = True
            self._vad_buffer = list(self._preroll)
            self._preroll.clear()

        self._vad_buffer.append(data)
        self._total_chunks += 1
        if speaking:
            self._speech_chunk_count += 1
        if ongoing:
            self._silence_count = 0
        else:
            self._silence_count += 1

        if self._silence_count >= self._silence_limit or self._total_chunks >= self._max_chunks:
            self._finish_utterance()

    def _finish_utterance(self) -> None:
        if self._shadow_scores:
            _log_shadow(self._shadow_scores, missed_by_volume=False)
        if self._speech_chunk_count >= MIN_SPEECH_CHUNKS:
            audio_data = b''.join(self._vad_buffer)
            logger.debug(
                f"VAD flush: {self._speech_chunk_count} speech chunks "
                f"({len(audio_data) // 2 / SAMPLE_RATE:.2f}s)"
            )
            asyncio.run_coroutine_threadsafe(self._stt_callback(audio_data), self._loop)
        else:
            log_ignored(IgnoreReason.TOO_SHORT_AUDIO)
        self._reset_vad()

    # ── Vowel Estimation ──────────────────────────────────────────────────────

    def _estimate_vowel(self, audio: np.ndarray, rms: float) -> str:
        if rms < 0.005:
            return 'n'

        fft = np.abs(np.fft.rfft(audio))
        freqs = np.fft.rfftfreq(len(audio), d=1.0 / SAMPLE_RATE)
        total = float(np.sum(fft))
        if total < 1e-10:
            return 'n'

        centroid = float(np.dot(freqs, fft)) / total

        if centroid < _VOWEL_BOUNDARIES_HZ['u']:
            return 'u'
        if centroid < _VOWEL_BOUNDARIES_HZ['o']:
            return 'o'
        if centroid < _VOWEL_BOUNDARIES_HZ['a']:
            return 'a'
        if centroid < _VOWEL_BOUNDARIES_HZ['e']:
            return 'e'
        return 'i'
