"""Silero VAD on onnxruntime.

`import silero_vad` is not used: it imports torch, which is an empty stub in the
bundled app. Only the model file is taken from the package.
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 512
# The model expects the end of the previous chunk in front of each one. Fed only
# the 512 new samples it raises nothing and never detects speech.
CONTEXT_SAMPLES = 64


def model_path() -> Path:
    spec = importlib.util.find_spec("silero_vad")
    if spec is None or not spec.origin:
        raise FileNotFoundError("the silero_vad package is not installed")
    return Path(spec.origin).parent / "data" / "silero_vad.onnx"


class SileroVad:
    """Speech probability per 32ms chunk. Not thread-safe: one caller at a time."""

    def __init__(self, path: Path) -> None:
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self._session = onnxruntime.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._rate = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        """Forget what was heard; call when the audio is no longer continuous."""
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(CONTEXT_SAMPLES, dtype=np.float32)

    def probability(self, chunk: np.ndarray) -> float:
        """`chunk`: 512 float32 samples in [-1, 1] at 16kHz."""
        samples = np.concatenate((self._context, chunk)).astype(np.float32)
        output, self._state = self._session.run(
            None, {"input": samples[None, :], "state": self._state, "sr": self._rate}
        )
        self._context = samples[-CONTEXT_SAMPLES:]
        return float(output[0][0])


def load(path: Optional[Path] = None) -> Optional[SileroVad]:
    """The detector, or None (with a warning) if it cannot be used."""
    try:
        return SileroVad(path or model_path())
    except Exception as e:
        logger.warning(f"Silero VAD is unavailable, using the volume VAD: {e}")
        return None
