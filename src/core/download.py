import io
import logging
import os
from tqdm.auto import tqdm

logger = logging.getLogger(__name__)


class LoggingTqdm(tqdm):
    """A tqdm subclass that captures progress for SSE streaming."""

    # Class-level shared state for the current download
    _current_progress: dict | None = None

    def __init__(self, *args, **kwargs):
        # Prevent "Unknown argument" error by removing non-tqdm arguments
        # that huggingface_hub might pass down.
        kwargs.pop("name", None)

        kwargs["disable"] = False
        kwargs.setdefault("unit", "B")
        kwargs.setdefault("unit_scale", True)
        # Discard visual output — progress is tracked via _current_progress dict
        # for SSE polling. Writing to stdout floods the sidecar pipe on large
        # models (e.g. Gemma 4) and causes [Errno 32] Broken pipe.
        # io.StringIO() avoids the FD leak that open(os.devnull) would cause
        # when tqdm creates many instances (one per shard on multi-file models).
        kwargs["file"] = io.StringIO()
        super().__init__(*args, **kwargs)

    def update(self, n=1):
        super().update(n)
        # Safely check for total attribute
        total = getattr(self, "total", None)
        if total and total > 0:
            pct = int(self.n / total * 100)
            mb_done = self.n / (1024 * 1024)
            mb_total = total / (1024 * 1024)
            desc = getattr(self, "desc", "file")
            LoggingTqdm._current_progress = {
                "progress": pct,
                "downloaded_mb": round(mb_done, 1),
                "total_mb": round(mb_total, 1),
                "file": desc,
            }

    @classmethod
    def get_progress(cls) -> dict | None:
        return cls._current_progress

    @classmethod
    def reset_progress(cls):
        cls._current_progress = None


def check_model_cached(model_name: str) -> bool:
    """Check if a HuggingFace model (e.g. mlx-community/gemma-2-9b-it-4bit) is cached."""
    from huggingface_hub import scan_cache_dir
    try:
        # Check for actual weight files, not just metadata (config.json can exist without weights)
        for repo in scan_cache_dir().repos:
            if repo.repo_id == model_name:
                for revision in repo.revisions:
                    if any(f.file_name.endswith(".safetensors") for f in revision.files):
                        return True
        return False
    except Exception:
        return False


def download_model_with_progress(model_name: str) -> str:
    """
    Download a HuggingFace (MLX) model with progress tracking.
    Progress is stored in LoggingTqdm._current_progress for SSE polling.
    """
    from huggingface_hub import snapshot_download

    LoggingTqdm.reset_progress()
    logger.info(f"Starting download of HuggingFace model: {model_name}")
    # Suppress HF's own progress bar output to avoid SIGPIPE / BrokenPipeError
    # when downloading large models with many shards. Progress is tracked via
    # LoggingTqdm._current_progress for SSE polling instead.
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    try:
        model_path = snapshot_download(
            repo_id=model_name,
            tqdm_class=LoggingTqdm,
            max_workers=1,
        )
        logger.info(f"HuggingFace model '{model_name}' download complete at {model_path}.")
        return model_path
    except Exception as e:
        logger.error(f"HuggingFace download error: {e}")
        raise
    finally:
        os.environ.pop("HF_HUB_DISABLE_PROGRESS_BARS", None)
