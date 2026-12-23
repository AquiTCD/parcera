"""What still has to be downloaded before the chosen speech.cpp providers can run."""
from __future__ import annotations

from typing import Any, Dict

from core.speech_runtime import (
    DEFAULT_STT_MODEL,
    DEFAULT_TTS_MODEL,
    get_speech_status,
    is_platform_supported,
)


def with_engine_state(status: Dict[str, Any], server: Any, installing: bool) -> Dict[str, Any]:
    """Add which installed engines are not running, so setup can be finished later."""
    starting = server.engine_lock.locked()
    for item in status["items"]:
        manager = getattr(server, f"{item['role']}_engine_manager", None)
        item["stopped"] = (
            item["installed"]
            and not starting
            and (
                manager is None
                or item["role"] in server.engine_errors
                or getattr(server, f"current_{item['role']}_provider") != "speech_cpp"
            )
        )
    return {**status, "installing": installing, "starting": starting}


def speech_setup_status(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Only providers set to speech_cpp are listed; other engines need nothing from us."""
    items = []
    binary_installed = True
    for role in ("tts", "stt"):
        root = settings.get(role) or {}
        if root.get("provider", "speech_cpp") != "speech_cpp":
            continue
        cfg = (root.get("providers") or {}).get("speech_cpp") or {}
        model = DEFAULT_TTS_MODEL if role == "tts" else cfg.get("model_spec") or DEFAULT_STT_MODEL
        status = get_speech_status(cfg, [model])
        binary_installed = binary_installed and status["binary_installed"]
        items.append({"role": role, "model": model, "installed": status["models"][0]["installed"]})

    return {
        "platform_supported": is_platform_supported(),
        "binary_installed": binary_installed,
        "items": items,
        "needed": not binary_installed or any(not item["installed"] for item in items),
    }
