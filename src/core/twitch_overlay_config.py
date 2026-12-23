"""Resolve `twitch.overlay` settings into the payload the overlay page renders.

Every value is checked here and falls back to its default, so a bad entry can
never break validation of the rest of the settings.
"""

import re
import uuid
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

DEFAULT_MESSAGES = {
    "follow": "{name}さん、フォローありがとう！",
    "subscribe": "{name}さん、サブスクありがとう！",
    "resubscribe": "{name}さん、{months}か月目のサブスクありがとう！",
    "gift": "{name}さんが{count}個のサブスクをギフト！",
    "raid": "{name}さんが{viewers}人でレイド！",
    "bits": "{name}さん、{count}ビッツありがとう！",
    "first_in_stream": "{name}さん、いらっしゃい！",
    "first_ever": "{name}さん、はじめまして！",
}
EVENT_KEYS = tuple(DEFAULT_MESSAGES)
TRANSITIONS = ("fade", "pop", "slide_up", "slide_down")
PRESET_SOUNDS = ("chime", "bell", "pop", "sparkle", "fanfare")
NO_SOUND = "none"

DEFAULT_PORT = 8676
DEFAULT_VOLUME = 0.6
DEFAULT_DURATION_SECONDS = 5.0
MAX_ASSET_BYTES = 20 * 1024 * 1024
# The message: how far down the source (0 top, 100 bottom), its color, and its
# size as a share of the source's shorter side.
DEFAULT_TEXT_POSITION = 90
DEFAULT_TEXT_COLOR = "#ffffff"
DEFAULT_TEXT_SIZE = 6
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")

_PLACEHOLDER = re.compile(r"\{(name|viewers|months|count)\}")


def _is_riff(head: bytes, form: bytes) -> bool:
    return head[:4] == b"RIFF" and head[8:12] == form


_ASSET_TYPES = {
    "image": {
        ".png": lambda head: head.startswith(b"\x89PNG\r\n\x1a\n"),
        ".gif": lambda head: head.startswith((b"GIF87a", b"GIF89a")),
        ".webp": lambda head: _is_riff(head, b"WEBP"),
    },
    "sound": {
        ".wav": lambda head: _is_riff(head, b"WAVE"),
        ".mp3": lambda head: head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0),
    },
}


def validate_asset(path: Any, kind: str) -> Optional[Path]:
    """Return the file if it really is an asset of this kind, else None."""
    if kind not in _ASSET_TYPES or not isinstance(path, str) or not path:
        return None
    if path.startswith(("//", "\\\\")):  # UNC paths would reach out to another host.
        return None
    candidate = Path(path).expanduser()
    check = _ASSET_TYPES[kind].get(candidate.suffix.lower())
    try:
        if check is None or not candidate.is_file() or candidate.stat().st_size > MAX_ASSET_BYTES:
            return None
        with candidate.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    return candidate if check(head) else None


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _number(value: Any, default: float, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value) if low <= value <= high else default


def event_settings(settings: Mapping[str, Any], key: str) -> Dict[str, Any]:
    overlay = _dict(_dict(settings.get("twitch")).get("overlay"))
    return _dict(_dict(overlay.get("events")).get(key))


def resolve_overlay_event(
    settings: Mapping[str, Any],
    key: str,
    values: Mapping[str, Any],
    override: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Build an `overlay_event` payload, or None when the event is switched off.

    `override` carries unsaved message / sound / transition values from a test button.
    """
    if key not in DEFAULT_MESSAGES:
        return None
    overlay = _dict(_dict(settings.get("twitch")).get("overlay"))
    config = event_settings(settings, key)
    if override is not None:
        config = {**config, **{k: v for k, v in override.items() if k in ("message", "sound", "transition") and v is not None}}
    elif config.get("enabled") is False:
        return None

    template = config.get("message")
    if not isinstance(template, str):
        template = DEFAULT_MESSAGES[key]
    message = _PLACEHOLDER.sub(
        lambda m: "" if values.get(m.group(1)) is None else str(values[m.group(1)]), template
    )

    event_id = uuid.uuid4().hex
    port = _dict(settings.get("app")).get("port") or DEFAULT_PORT

    def asset_url(path: Any, kind: str) -> Optional[str]:
        asset = validate_asset(path, kind)
        if asset is None:
            return None
        return (f"http://127.0.0.1:{port}/config/overlay-asset/{key}/{kind}"
                f"?v={asset.stat().st_mtime_ns}&e={event_id}")

    sound = config.get("sound") or PRESET_SOUNDS[0]
    preset = sound if sound in PRESET_SOUNDS else None
    sound_url = None
    if preset is None and sound != NO_SOUND:
        # A custom file; unsaved files are not served, so tests use the saved one.
        sound_url = asset_url(event_settings(settings, key).get("sound"), "sound")
        if sound_url is None:
            preset = PRESET_SOUNDS[0]

    transition = config.get("transition")
    # Shared by every event; a test button may carry unsaved values.
    text = {**overlay, **{k: v for k, v in (override or {}).items() if k.startswith("text_") and v is not None}}
    color = text.get("text_color")
    return {
        "text_position": _number(text.get("text_position"), DEFAULT_TEXT_POSITION, 0, 100),
        "text_color": color if isinstance(color, str) and _HEX_COLOR.fullmatch(color) else DEFAULT_TEXT_COLOR,
        "text_size": _number(text.get("text_size"), DEFAULT_TEXT_SIZE, 2, 20),
        "type": "overlay_event",
        "event_id": event_id,
        "key": key,
        "message": message,
        "image_url": asset_url(config.get("image"), "image"),
        "sound": preset,
        "sound_url": sound_url,
        "volume": _number(overlay.get("volume"), DEFAULT_VOLUME, 0.0, 1.0),
        "transition": transition if transition in TRANSITIONS else TRANSITIONS[0],
        "duration_ms": int(_number(overlay.get("duration_seconds"), DEFAULT_DURATION_SECONDS, 1.0, 60.0) * 1000),
    }
