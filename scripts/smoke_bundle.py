"""Checks that the bundled site-packages can run what the app needs.

The build succeeds even when the dependency trimming removed something that is
imported at runtime, so run this with the bundled interpreter (smoke_bundle.sh).
"""
import sys
import tempfile
import traceback
from pathlib import Path


def server_imports():
    sys.path.insert(0, str(Path.cwd() / "src"))
    import run_server  # noqa: F401  builds the server with the default settings


def local_llm_imports():
    import mlx_lm.lora  # noqa: F401  used by training
    from mlx_lm.utils import load_tokenizer
    from tokenizers import Tokenizer, models
    from transformers import PreTrainedTokenizerFast

    tokenizer = Tokenizer(models.WordLevel({"<unk>": 0, "a": 1}, unk_token="<unk>"))
    with tempfile.TemporaryDirectory() as directory:
        PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="<unk>").save_pretrained(directory)
        assert load_tokenizer(Path(directory)).encode("a") == [1]


def silero_inference():
    import time

    import numpy as np

    sys.path.insert(0, str(Path.cwd() / "src"))
    from core import silero_vad

    vad = silero_vad.load()
    assert vad is not None
    chunk = np.zeros(silero_vad.CHUNK_SAMPLES, dtype=np.float32)
    started = time.perf_counter()
    probabilities = [vad.probability(chunk) for _ in range(100)]
    assert max(probabilities) < 0.1
    assert (time.perf_counter() - started) / 100 < 0.005


failed = []
for check in (server_imports, local_llm_imports, silero_inference):
    try:
        check()
        print(f"ok   {check.__name__}")
    except Exception:
        traceback.print_exc()
        print(f"FAIL {check.__name__}")
        failed.append(check.__name__)

sys.exit(1 if failed else 0)
