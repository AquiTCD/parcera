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
    if rate == 1.0 or len(samples) < frame * 2:
        return samples

    length = int(round(len(samples) / rate))
    # Periodic Hann: two windows half a frame apart sum to exactly 1.
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame) / frame)
    x = np.concatenate([np.zeros(search), samples.astype(np.float64), np.zeros(frame * 2 + search + int(hop * rate))])
    out = np.zeros(length)
    weight = np.zeros(length)
    last_start = len(samples) - frame
    last_at = length - frame

    previous = None
    for at in list(range(0, last_at - hop // 2, hop)) + [last_at]:
        # The final frame ends both input and output, so the last sound is never dropped.
        final = at == last_at
        wanted = last_start if final else min(int(round(at * rate)), last_start)
        start = wanted + search
        if previous is not None and not final:
            # Pick the offset whose waveform best continues the previous frame.
            target = x[previous + hop:previous + hop + frame]
            region = x[start - search:start + search + frame]
            score = np.correlate(region, target, mode="valid")
            energy = np.convolve(region ** 2, np.ones(frame), mode="valid")
            start += int(np.argmax(score / np.sqrt(energy + 1e-9))) - search
        shape = window.copy()
        if previous is None:
            shape[:hop] = 1.0
        if final:
            shape[hop:] = 1.0
        out[at:at + frame] += x[start:start + frame] * shape
        weight[at:at + frame] += shape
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
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype=np.int16)
    except (wave.Error, EOFError) as e:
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
