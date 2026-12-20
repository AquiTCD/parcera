"""Shared runtime & optional installer for nyosegawa/speech.cpp (TTS + STT)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from core.platform_utils import IS_MACOS, app_support_base

logger = logging.getLogger(__name__)

SPEECH_CPP_REPO = "nyosegawa/speech.cpp"
DEFAULT_SPEECH_CPP_VERSION = "0.20.0"
DEFAULT_TTS_MODEL = "irodori-tts-v5-pdd4"
DEFAULT_STT_MODEL = "haas-ja-v1.5"

SAFE_MODEL_SPEC_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,63}$")
SAFE_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][a-zA-Z0-9.-]+)?$")
_PCT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)%")

ProgressCallback = Callable[[Dict[str, Any]], None]


def default_speech_dir() -> Path:
    """Return the shared Parcera speech.cpp root inside Application Support."""
    return Path(app_support_base("Parcera")) / "speech"


def default_speech_binary_path() -> Path:
    """Return the default path to the managed speech.cpp executable."""
    return default_speech_dir() / "bin" / "speech"


def default_speech_models_dir() -> Path:
    """Return the default SPEECH_MODEL_DIR shared by TTS and STT models."""
    return default_speech_dir() / "models"


def default_speech_voices_dir() -> Path:
    """Return the default directory for saved *.voice.gguf presets."""
    return default_speech_dir() / "voices"


def validate_model_spec(model_spec: str) -> str:
    """Validate a speech.cpp catalog model spec like 'irodori-tts-v5-pdd4' or 'haas-ja-v1.5:q4_k'."""
    cleaned = (model_spec or "").strip()
    if not SAFE_MODEL_SPEC_RE.match(cleaned):
        raise ValueError(f"Invalid speech.cpp model spec: {model_spec!r}")
    return cleaned


def validate_version(version: str) -> str:
    cleaned = (version or "").strip().lstrip("v")
    if not SAFE_VERSION_RE.match(cleaned):
        raise ValueError(f"Invalid speech.cpp version: {version!r}")
    return cleaned


def _resolve_path(value: Optional[str], fallback: Path) -> Path:
    if value:
        return Path(os.path.expanduser(value))
    return fallback


def is_platform_supported() -> bool:
    """Return True when a prebuilt speech.cpp release archive is available for this OS/arch."""
    if not IS_MACOS:
        return False
    machine = platform.machine().lower()
    if machine == "arm64":
        return True
    # Detect Apple Silicon running under Rosetta 2
    try:
        out = subprocess.check_output(
            ["sysctl", "-n", "hw.optional.arm64"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return out == "1"
    except Exception:
        return False


def get_release_asset_name(version: str) -> str:
    ver = validate_version(version)
    return f"speech-{ver}-macos-arm64-metal.zip"


def parse_sha256sums(text: str, filename: str) -> Optional[str]:
    """Extract the expected lowercase SHA-256 hex digest for filename from SHA256SUMS."""
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            digest, name = parts[0].lower(), parts[1].lstrip("*")
            if name == filename and re.fullmatch(r"[0-9a-f]{64}", digest):
                return digest
    return None


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_speech_binary(archive_path: Path, dest_path: Path) -> None:
    """Safely extract the 'speech' executable from a release zip and atomically install it."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "r") as zf:
        candidates = [
            info
            for info in zf.infolist()
            if not info.is_dir() and Path(info.filename).name == "speech"
        ]
        if not candidates:
            raise RuntimeError("Release archive does not contain a 'speech' executable.")
        member = candidates[0]
        # Guard against path traversal in member name
        if ".." in Path(member.filename).parts:
            raise RuntimeError(f"Unsafe archive entry path: {member.filename}")

        fd, tmp_name = tempfile.mkstemp(prefix=".speech-", dir=str(dest_path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out, zf.open(member, "r") as src:
                shutil.copyfileobj(src, out)
            mode = tmp_path.stat().st_mode
            tmp_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            os.replace(tmp_path, dest_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise


def _verify_binary_runs(binary_path: Path) -> Optional[str]:
    """Run `speech --version` and return the version string, or None on failure."""
    try:
        res = subprocess.run(
            [str(binary_path), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            return (res.stdout or res.stderr).strip() or "unknown"
    except Exception as e:
        logger.warning(f"Failed to verify speech binary '{binary_path}': {e}")
    return None


def _read_models_json(binary_path: Path, model_dir: Path) -> List[Dict[str, Any]]:
    """Query `speech models --json` for installed/available model states."""
    if not binary_path.exists():
        return []
    env = os.environ.copy()
    env["SPEECH_MODEL_DIR"] = str(model_dir)
    try:
        res = subprocess.run(
            [str(binary_path), "models", "--json"],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        payload = json.loads(res.stdout)
        models = payload.get("models") if isinstance(payload, dict) else payload
        return models if isinstance(models, list) else []
    except Exception as e:
        logger.warning(f"Failed to read speech models catalog: {e}")
        return []


def _find_model_file(models: List[Dict[str, Any]], model_spec: str) -> Optional[Dict[str, Any]]:
    """Match a model spec ('irodori-tts-v5-pdd4' or 'name:type') in `speech models --json` output."""
    if ":" in model_spec:
        want_name, want_type = model_spec.split(":", 1)
    else:
        want_name, want_type = model_spec, None

    for entry in models:
        if not isinstance(entry, dict) or str(entry.get("name") or "") != want_name:
            continue
        target_type = want_type or str(entry.get("type") or "")
        files = entry.get("files")
        if isinstance(files, list):
            for f in files:
                if isinstance(f, dict) and str(f.get("type") or "") == target_type:
                    return {
                        "task": entry.get("task"),
                        "type": f.get("type"),
                        "fetched": bool(f.get("fetched")),
                        "size_bytes": f.get("size"),
                    }
        # Fallback for flat mock entries
        if "fetched" in entry:
            return {
                "task": entry.get("task"),
                "type": target_type or None,
                "fetched": bool(entry.get("fetched")),
                "size_bytes": entry.get("size_bytes") or entry.get("size"),
            }
    return None


def get_speech_status(
    provider_cfg: Optional[dict] = None,
    required_models: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Return installation status of the shared speech.cpp binary and requested models."""
    cfg = provider_cfg or {}
    binary_path = _resolve_path(cfg.get("engine_path"), default_speech_binary_path())
    model_dir = _resolve_path(cfg.get("model_dir"), default_speech_models_dir())
    models_to_check = [validate_model_spec(m) for m in (required_models or [DEFAULT_TTS_MODEL])]

    binary_installed = binary_path.exists() and os.access(binary_path, os.X_OK)
    binary_version = _verify_binary_runs(binary_path) if binary_installed else None
    catalog = _read_models_json(binary_path, model_dir) if binary_installed else []

    model_statuses: List[Dict[str, Any]] = []
    for spec in models_to_check:
        info = _find_model_file(catalog, spec)
        model_statuses.append(
            {
                "name": spec,
                "installed": bool(info["fetched"]) if info else False,
                "size_bytes": info.get("size_bytes") if info else None,
                "task": info.get("task") if info else None,
                "type": info.get("type") if info else None,
            }
        )

    all_models_installed = bool(model_statuses) and all(m["installed"] for m in model_statuses)
    return {
        "platform_supported": is_platform_supported(),
        "recommended_version": DEFAULT_SPEECH_CPP_VERSION,
        "binary_installed": binary_installed,
        "binary_path": str(binary_path),
        "binary_version": binary_version,
        "model_dir": str(model_dir),
        "voices_dir": str(model_dir.parent / "voices"),
        "models": model_statuses,
        "ready": binary_installed and all_models_installed,
    }


def _download_file(url: str, dest: Path, on_progress: Optional[ProgressCallback] = None, step: str = "binary") -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"Refusing non-HTTPS download URL: {url}")

    with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as res:
        res.raise_for_status()
        total = int(res.headers.get("content-length") or 0)
        done = 0
        last_pct = -1
        with dest.open("wb") as f:
            for chunk in res.iter_bytes(chunk_size=128 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if on_progress and total > 0:
                    pct = int(done * 100 / total)
                    if pct != last_pct:
                        last_pct = pct
                        on_progress(
                            {
                                "step": step,
                                "progress": pct,
                                "downloaded_mb": round(done / (1024 * 1024), 1),
                                "total_mb": round(total / (1024 * 1024), 1),
                                "message": f"Downloading {step}: {pct}%",
                            }
                        )


def install_speech_binary(
    dest_path: Optional[Path] = None,
    version: str = DEFAULT_SPEECH_CPP_VERSION,
    on_progress: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """Download, verify SHA-256, extract, and smoke-check the official speech.cpp macOS binary."""
    if not is_platform_supported():
        raise RuntimeError("Automatic speech.cpp binary download is currently supported on Apple Silicon macOS only.")

    ver = validate_version(version)
    target = dest_path or default_speech_binary_path()
    asset_name = get_release_asset_name(ver)
    base_url = f"https://github.com/{SPEECH_CPP_REPO}/releases/download/v{ver}"
    asset_url = f"{base_url}/{asset_name}"
    sums_url = f"{base_url}/SHA256SUMS"

    if on_progress:
        on_progress({"step": "binary", "progress": 0, "message": "Fetching checksums..."})

    sums_res = httpx.get(sums_url, follow_redirects=True, timeout=30.0)
    sums_res.raise_for_status()
    expected_sha256 = parse_sha256sums(sums_res.text, asset_name)
    if not expected_sha256:
        raise RuntimeError(f"Could not find SHA-256 entry for {asset_name} in SHA256SUMS.")

    with tempfile.TemporaryDirectory(prefix="parcera-speech-") as tmp_dir:
        zip_path = Path(tmp_dir) / asset_name
        _download_file(asset_url, zip_path, on_progress=on_progress, step="binary")

        actual_sha256 = compute_sha256(zip_path)
        if actual_sha256 != expected_sha256:
            raise RuntimeError(
                f"SHA-256 mismatch for {asset_name}: expected {expected_sha256}, got {actual_sha256}"
            )

        _extract_speech_binary(zip_path, target)

    installed_ver = _verify_binary_runs(target)
    if not installed_ver:
        target.unlink(missing_ok=True)
        raise RuntimeError("Downloaded speech binary failed to execute '--version'.")

    if on_progress:
        on_progress({"step": "binary", "progress": 100, "message": f"Installed speech.cpp {installed_ver}"})

    return {"binary_path": str(target), "version": installed_ver}


def pull_speech_model(
    model_spec: str,
    binary_path: Optional[Path] = None,
    model_dir: Optional[Path] = None,
    on_progress: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """Download a model using `speech pull` into SPEECH_MODEL_DIR with stderr progress parsing."""
    spec = validate_model_spec(model_spec)
    bin_path = binary_path or default_speech_binary_path()
    target_model_dir = model_dir or default_speech_models_dir()

    if not bin_path.exists():
        raise FileNotFoundError(f"speech binary not found at {bin_path}")

    target_model_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["SPEECH_MODEL_DIR"] = str(target_model_dir)

    if on_progress:
        on_progress({"step": "model", "model": spec, "progress": 0, "message": f"Downloading {spec}..."})

    proc = subprocess.Popen(
        [str(bin_path), "pull", spec],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    last_pct = -1
    tail_lines: List[str] = []
    assert proc.stderr is not None
    # speech pull updates progress using '\r' or '\n'
    buf = ""
    while True:
        ch = proc.stderr.read(1)
        if not ch:
            if buf.strip():
                tail_lines.append(buf.strip())
            break
        if ch in ("\r", "\n"):
            line = buf.strip()
            buf = ""
            if not line:
                continue
            tail_lines.append(line)
            if len(tail_lines) > 20:
                tail_lines.pop(0)
            match = _PCT_RE.search(line)
            if match and on_progress:
                pct = min(100, int(float(match.group(1))))
                if pct != last_pct:
                    last_pct = pct
                    on_progress(
                        {
                            "step": "model",
                            "model": spec,
                            "progress": pct,
                            "message": line,
                        }
                    )
        else:
            buf += ch

    stdout = proc.stdout.read().strip() if proc.stdout else ""
    rc = proc.wait()
    if rc != 0:
        detail = "\n".join(tail_lines[-5:]) or f"exit code {rc}"
        raise RuntimeError(f"Failed to download model '{spec}': {detail}")

    if on_progress:
        on_progress({"step": "model", "model": spec, "progress": 100, "message": f"Model {spec} ready"})

    return {"model": spec, "path": stdout}


def remove_speech_model(
    model_spec: str,
    binary_path: Optional[Path] = None,
    model_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Remove a downloaded model using `speech rm`."""
    spec = validate_model_spec(model_spec)
    bin_path = binary_path or default_speech_binary_path()
    target_model_dir = model_dir or default_speech_models_dir()

    if not bin_path.exists():
        raise FileNotFoundError(f"speech binary not found at {bin_path}")

    env = os.environ.copy()
    env["SPEECH_MODEL_DIR"] = str(target_model_dir)
    res = subprocess.run(
        [str(bin_path), "rm", spec],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip() or f"speech rm exited with {res.returncode}")
    return {"removed": True, "model": spec}


def remove_speech_binary(binary_path: Optional[Path] = None) -> Dict[str, Any]:
    """Remove the speech binary if it exists."""
    target = binary_path or default_speech_binary_path()
    if target.exists():
        target.unlink()
        return {"removed": True, "binary_path": str(target)}
    return {"removed": False, "binary_path": str(target)}
