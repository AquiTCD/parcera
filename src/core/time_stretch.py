"""Pitch-preserving speed change for synthesized speech (WSOLA).

speech.cpp's own `speed` shortens the time the model has to speak in: it mostly
removes silence, speaks only slightly faster and can cut off the last sound.
Parcera synthesizes at normal speed and changes the speed here instead.
"""
import asyncio
import io
import logging
import wave
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

# Above 1.5 the result audibly degrades.
MIN_SPEED = 0.5
MAX_SPEED = 1.5


def time_stretch(samples: np.ndarray, sample_rate: int, rate: float) -> np.ndarray:
    """Mono 16-bit samples played `rate` times as fast, at the same pitch."""
    frame = int(sample_rate * 0.030) // 2 * 2
    hop = frame // 2
    search = int(sample_rate * 0.010)
    # The last 60 ms are copied as they are, so the last sound is never dropped or cut.
    # The extra `hop` is where the stretched part fades into them.
    tail = frame * 2 + hop
    length = int(round(len(samples) / rate))
    # Everything before the tail is stretched evenly, so it meets the tail without a jump.
    tail_start = len(samples) - tail
    tail_at = length - tail
    # In a very short clip the rest would have to take up all of the change.
    if rate == 1.0 or len(samples) < frame * 6 or tail_start > tail_at * 1.75:
        return samples

    # Periodic Hann: two windows half a frame apart sum to exactly 1.
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame) / frame)
    x = np.concatenate([np.zeros(search), samples.astype(np.float64), np.zeros(frame * 2 + search)])
    out = np.zeros(length + search)
    weight = np.zeros(length + search)

    def best_offset(region, target):
        """Where in `region` the waveform looks most like `target`."""
        score = np.correlate(region, target, mode="valid")
        energy = np.convolve(region ** 2, np.ones(len(target)), mode="valid")
        return int(np.argmax(score / np.sqrt(energy + 1e-9)))

    previous = None
    previous_at = 0
    # Evenly spaced, so the step into the copied part is no longer than any other.
    steps = -(-tail_at // hop)
    for at in (tail_at * i // steps for i in range(steps)):
        start = min(int(round(at * tail_start / tail_at)), tail_start) + search
        if previous is not None:
            # Pick the offset whose waveform best continues the previous frame.
            region = x[start - search:start + search + frame]
            start += best_offset(region, x[previous + hop:previous + hop + frame]) - search
        shape = window.copy()
        if previous is None:
            shape[:hop] = 1.0
        out[at:at + frame] += x[start:start + frame] * shape
        weight[at:at + frame] += shape
        previous, previous_at = start, at

    # The tail's samples are fixed, so move where it lands instead (by up to 10 ms),
    # to where it continues the previous frame. Otherwise a vowel partly cancels itself.
    start = tail_start + search
    continuation = previous + tail_at - previous_at
    region = x[continuation - search:continuation + search + hop]
    at = tail_at - search + best_offset(region, x[start:start + hop])
    out[at:at + hop] += x[start:start + hop] * window[:hop]
    weight[at:at + hop] += window[:hop]
    out[at + hop:at + tail] = x[start + hop:start + tail]
    weight[at + hop:at + tail] = 1.0

    out = out[:at + tail] / np.maximum(weight[:at + tail], 1e-9)
    return np.clip(np.round(out), -32768, 32767).astype(np.int16)


async def change_wav_speed_off_loop(data: bytes, speed: Optional[float]) -> bytes:
    """`change_wav_speed` in a worker thread, so other work is not held up."""
    if speed is None or float(speed) == 1.0 or not data:
        return data
    return await asyncio.to_thread(change_wav_speed, data, speed)


def change_wav_speed(data: bytes, speed: Optional[float]) -> bytes:
    """A mono 16-bit WAV at `speed`, limited to MIN_SPEED..MAX_SPEED.

    Anything that cannot be changed is returned as it came.
    """
    if speed is None or not data:
        return data
    rate = min(max(float(speed), MIN_SPEED), MAX_SPEED)
    if rate == 1.0:
        return data
    try:
        with wave.open(io.BytesIO(data)) as source:
            if source.getnchannels() != 1 or source.getsampwidth() != 2:
                logger.warning("Speech speed left unchanged: the audio is not mono 16-bit.")
                return data
            sample_rate = source.getframerate()
            pcm = source.readframes(source.getnframes())
            # A truncated reply can end in half a sample.
            samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16)
    except (wave.Error, EOFError, ValueError) as e:
        logger.warning(f"Speech speed left unchanged: the audio could not be read ({e}).")
        return data

    changed = time_stretch(samples, sample_rate, rate)
    if changed is samples:
        return data
    buf = io.BytesIO()
    with wave.open(buf, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(changed.tobytes())
    return buf.getvalue()
