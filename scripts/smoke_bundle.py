"""Checks that the bundled site-packages can run what the app needs.

The build succeeds even when the dependency trimming removed something that is
imported at runtime, so run this with the bundled interpreter (smoke_bundle.sh).
"""
import importlib.util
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
    # silero_vad itself imports torch, which is a stub in the bundle.
    import numpy as np
    import onnxruntime

    package = Path(importlib.util.find_spec("silero_vad").origin).parent
    session = onnxruntime.InferenceSession(
        str(package / "data" / "silero_vad.onnx"), providers=["CPUExecutionProvider"]
    )
    probability = session.run(None, {
        "input": np.zeros((1, 576), dtype=np.float32),
        "state": np.zeros((2, 1, 128), dtype=np.float32),
        "sr": np.array(16000, dtype=np.int64),
    })[0]
    assert probability.item() < 0.1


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
