"""Voice preset (.voice.gguf) management for speech.cpp / Irodori-TTS v5."""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import random
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core.engine import resolve_engine_path
from core.speech_runtime import default_speech_models_dir

logger = logging.getLogger(__name__)

SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")
SAFE_SESSION_RE = re.compile(r"^[a-f0-9]{32}$")
SAFE_CANDIDATE_RE = re.compile(r"^cand_[0-9]+$")

DEFAULT_PREVIEW_TEXT = "やっほー！今日もいい天気じゃん！ゲームでも雑談でも、何でも気軽に話しかけてね！"


def validate_voice_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not SAFE_NAME_RE.match(cleaned):
        raise ValueError("Voice name must be 1-32 chars of letters, numbers, '_' or '-'.")
    return cleaned


def resolve_voices_dir(provider_cfg: dict) -> Path:
    model_dir = Path(resolve_engine_path(provider_cfg.get("model_dir") or str(default_speech_models_dir())))
    return model_dir.parent / "voices"


def _resolve_model_dir(provider_cfg: dict) -> Path:
    return Path(resolve_engine_path(provider_cfg.get("model_dir") or str(default_speech_models_dir())))


def _resolve_model_alias(provider_cfg: dict) -> str:
    args = provider_cfg.get("args") or []
    if isinstance(args, list) and len(args) >= 2 and args[0] == "serve":
        return str(args[1])
    return "irodori-tts-v5-pdd4"


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def apply_voice_to_args(args: List[str], name: str, voice_path: str) -> List[str]:
    """Return new args list with --add-voice <name>=<voice_path> upserted."""
    out: List[str] = []
    i = 0
    replaced = False
    prefix = f"{name}="
    while i < len(args):
        token = str(args[i])
        if token == "--add-voice" and i + 1 < len(args):
            spec = str(args[i + 1])
            if spec.startswith(prefix):
                out.extend(["--add-voice", f"{name}={voice_path}"])
                replaced = True
            else:
                out.extend([token, spec])
            i += 2
            continue
        out.append(token)
        i += 1
    if not replaced:
        out.extend(["--add-voice", f"{name}={voice_path}"])
    return out


def remove_voice_from_args(args: List[str], name: str) -> List[str]:
    """Return new args list without --add-voice <name>=..."""
    out: List[str] = []
    i = 0
    prefix = f"{name}="
    while i < len(args):
        token = str(args[i])
        if token == "--add-voice" and i + 1 < len(args):
            spec = str(args[i + 1])
            if spec.startswith(prefix):
                i += 2
                continue
            out.extend([token, spec])
            i += 2
            continue
        out.append(token)
        i += 1
    return out


def list_voices(provider_cfg: dict) -> List[Dict[str, Any]]:
    """List saved *.voice.gguf files across voices_dir and model_dir."""
    voices_dir = resolve_voices_dir(provider_cfg)
    model_dir = _resolve_model_dir(provider_cfg)
    seen: Dict[str, Dict[str, Any]] = {}

    for directory in (voices_dir, model_dir):
        if not directory.exists():
            continue
        for p in sorted(directory.glob("*.voice.gguf")):
            stem = p.name[: -len(".voice.gguf")]
            if not SAFE_NAME_RE.match(stem) or stem in seen:
                continue
            try:
                size_bytes = p.stat().st_size
            except OSError:
                continue
            seen[stem] = {
                "name": stem,
                "path": str(p),
                "size_bytes": size_bytes,
            }
    return list(seen.values())


def delete_voice(provider_cfg: dict, name: str) -> bool:
    """Delete <name>.voice.gguf if it exists inside voices_dir or model_dir."""
    safe_name = validate_voice_name(name)
    voices_dir = resolve_voices_dir(provider_cfg)
    model_dir = _resolve_model_dir(provider_cfg)

    for directory in (voices_dir, model_dir):
        target = directory / f"{safe_name}.voice.gguf"
        if target.exists() and _is_within(target, directory):
            target.unlink()
            return True
    return False


def cleanup_preview_session(provider_cfg: dict, session_id: str) -> None:
    if not SAFE_SESSION_RE.match(session_id or ""):
        return
    tmp_dir = resolve_voices_dir(provider_cfg) / ".tmp" / session_id
    if tmp_dir.exists() and _is_within(tmp_dir, resolve_voices_dir(provider_cfg) / ".tmp"):
        shutil.rmtree(tmp_dir, ignore_errors=True)


async def generate_voice_previews(
    provider_cfg: dict,
    voice_caption: str,
    tag: str = "",
    text: str = "",
    count: int = 3,
) -> Dict[str, Any]:
    """Generate candidate WAV previews using the running speech.cpp server."""
    caption = (voice_caption or "").strip()
    if not caption:
        raise ValueError("voice_caption is required.")
    count = max(1, min(int(count), 4))

    api_url = str(provider_cfg.get("api_url", "http://127.0.0.1:18080")).rstrip("/")
    model = str(provider_cfg.get("model", "Irodori-TTS-v5-Small-PDD-4step"))
    codec_decoder = provider_cfg.get("codec_decoder") or "w768-48k"
    sample_text = (text or "").strip() or DEFAULT_PREVIEW_TEXT
    clean_tag = (tag or "").strip()
    full_text = f"{clean_tag}{sample_text}" if clean_tag else sample_text

    voices_dir = resolve_voices_dir(provider_cfg)
    session_id = uuid.uuid4().hex
    session_dir = voices_dir / ".tmp" / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    candidates: List[Dict[str, Any]] = []
    rng = random.SystemRandom()
    seeds = [rng.randint(1, 999999) for _ in range(count)]

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            for idx, seed in enumerate(seeds):
                cand_id = f"cand_{idx}"
                payload: Dict[str, Any] = {
                    "model": model,
                    "input": full_text,
                    "voice": "none",
                    "voice_caption": caption,
                    "codec_decoder": codec_decoder,
                    "response_format": "wav",
                    "seed": seed,
                }
                res = await client.post(f"{api_url}/v1/audio/speech", json=payload)
                res.raise_for_status()
                wav_bytes = res.content
                (session_dir / f"{cand_id}.wav").write_bytes(wav_bytes)
                candidates.append(
                    {
                        "id": cand_id,
                        "seed": seed,
                        "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
                    }
                )
    except Exception:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise

    return {
        "session_id": session_id,
        "text": sample_text,
        "candidates": candidates,
    }


async def commit_voice_preview(
    provider_cfg: dict,
    session_id: str,
    candidate_id: str,
    name: str,
) -> Dict[str, Any]:
    """Convert selected candidate WAV into <name>.voice.gguf and remove temp files."""
    if not SAFE_SESSION_RE.match(session_id or ""):
        raise ValueError("Invalid session_id.")
    if not SAFE_CANDIDATE_RE.match(candidate_id or ""):
        raise ValueError("Invalid candidate_id.")
    safe_name = validate_voice_name(name)

    voices_dir = resolve_voices_dir(provider_cfg)
    tmp_root = voices_dir / ".tmp"
    session_dir = tmp_root / session_id
    selected_wav = session_dir / f"{candidate_id}.wav"

    if not selected_wav.exists() or not _is_within(selected_wav, tmp_root):
        raise FileNotFoundError("Preview candidate not found or expired.")

    engine_path = resolve_engine_path(provider_cfg.get("engine_path"))
    if not engine_path or not os.path.exists(engine_path):
        raise FileNotFoundError(f"speech.cpp binary not found at {engine_path}")

    model_dir = _resolve_model_dir(provider_cfg)
    model_alias = _resolve_model_alias(provider_cfg)
    voices_dir.mkdir(parents=True, exist_ok=True)
    out_path = voices_dir / f"{safe_name}.voice.gguf"

    env = os.environ.copy()
    env["SPEECH_MODEL_DIR"] = str(model_dir)

    try:
        proc = await asyncio.create_subprocess_exec(
            engine_path,
            "voice",
            model_alias,
            str(selected_wav),
            str(out_path),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()[-400:]
            raise RuntimeError(f"speech voice failed (code {proc.returncode}): {err}")
    finally:
        if session_dir.exists() and _is_within(session_dir, tmp_root):
            shutil.rmtree(session_dir, ignore_errors=True)

    return {
        "name": safe_name,
        "path": str(out_path),
        "size_bytes": out_path.stat().st_size,
        "args": apply_voice_to_args(list(provider_cfg.get("args") or []), safe_name, str(out_path)),
    }
