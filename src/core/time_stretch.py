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
    if rate == 1.0 or len(samples) < frame * 6:
        return samples

    length = int(round(len(samples) / rate))
    # Periodic Hann: two windows half a frame apart sum to exactly 1.
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame) / frame)
    x = np.concatenate([np.zeros(search), samples.astype(np.float64), np.zeros(frame * 2 + search)])
    out = np.zeros(length)
    weight = np.zeros(length)
    # Everything before the tail is stretched evenly, so it meets the tail without a jump.
    tail_start = len(samples) - tail
    tail_at = length - tail

    previous = None
    # Evenly spaced, so the step into the copied part is no longer than any other.
    steps = -(-tail_at // hop)
    for at in (tail_at * i // steps for i in range(steps + 1)):
        final = at == tail_at
        wanted = tail_start if final else min(int(round(at * tail_start / tail_at)), tail_start)
        start = wanted + search
        if previous is not None and not final:
            # Pick the offset whose waveform best continues the previous frame.
            target = x[previous + hop:previous + hop + frame]
            region = x[start - search:start + search + frame]
            score = np.correlate(region, target, mode="valid")
            energy = np.convolve(region ** 2, np.ones(frame), mode="valid")
            start += int(np.argmax(score / np.sqrt(energy + 1e-9))) - search
        if final:
            size = tail
            shape = np.ones(size)
            shape[:hop] = window[:hop]
        else:
            # No stretched frame may reach past the fade, into the copied part.
            size = min(frame, tail_at + hop - at)
            shape = window[:size].copy()
            if previous is None:
                shape[:hop] = 1.0
        out[at:at + size] += x[start:start + size] * shape
        weight[at:at + size] += shape
        previous = start

    out /= np.maximum(weight, 1e-9)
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
