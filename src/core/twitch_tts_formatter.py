"""Pure comment formatting and filtering utilities for Twitch comment TTS."""

from __future__ import annotations

import re
from typing import Any, List, Mapping, Optional, Tuple, Union

from core.schema import TwitchTTSSettings

_URL_RE = re.compile(r"https?://\S+")
_WHITESPACE_RE = re.compile(r"\s+")


def _cfg_get(cfg: Union[Mapping[str, Any], TwitchTTSSettings, None], key: str, default: Any) -> Any:
    if cfg is None:
        return default
    if isinstance(cfg, Mapping):
        val = cfg.get(key, default)
        return default if val is None else val
    val = getattr(cfg, key, default)
    return default if val is None else val


def _strip_twitch_emotes(text: str, emotes: Any) -> str:
    """Remove emote character spans using twitchAPI 4.5.0 ChatMessage.emotes format.

    Expected format: {emote_id: [{"start_position": "0", "end_position": "4"}, ...]}
    Positions are 0-based inclusive strings. Invalid or out-of-range spans are ignored.
    """
    if not isinstance(emotes, dict) or not text:
        return text

    text_len = len(text)
    ranges: List[Tuple[int, int]] = []
    for positions in emotes.values():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if not isinstance(pos, dict):
                continue
            raw_start = pos.get("start_position")
            raw_end = pos.get("end_position")
            if raw_start is None or raw_end is None:
                continue
            try:
                start = int(raw_start)
                end_exclusive = int(raw_end) + 1
            except (TypeError, ValueError):
                continue
            if start < 0 or end_exclusive <= start or start >= text_len:
                continue
            ranges.append((start, min(end_exclusive, text_len)))

    if not ranges:
        return text

    # Merge overlapping/adjacent ranges, then remove from back to front.
    ranges.sort(key=lambda r: (r[0], r[1]))
    merged: List[Tuple[int, int]] = [ranges[0]]
    for start, end in ranges[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))

    result = text
    for start, end in reversed(merged):
        result = result[:start] + " " + result[end:]
    return result


def format_twitch_comment(
    user_name: Optional[str],
    text: str,
    cfg: Union[Mapping[str, Any], TwitchTTSSettings, None] = None,
    emotes: Any = None,
) -> Optional[str]:
    """Format and filter a Twitch chat comment for TTS playback.

    Returns ``None`` if the comment should be skipped.
    """
    if not isinstance(text, str):
        return None

    ignore_commands = bool(_cfg_get(cfg, "ignore_commands", True))
    if ignore_commands:
        stripped = text.lstrip()
        if stripped.startswith("!") or stripped.startswith("！"):
            return None

    body = text

    strip_emotes = bool(_cfg_get(cfg, "strip_emotes", True))
    if strip_emotes:
        body = _strip_twitch_emotes(body, emotes)

    replace_urls = bool(_cfg_get(cfg, "replace_urls", True))
    if replace_urls:
        url_replacement = str(_cfg_get(cfg, "url_replacement", "URL省略"))
        body = _URL_RE.sub(lambda _: url_replacement, body)

    body = _WHITESPACE_RE.sub(" ", body).strip()
    if not body:
        return None

    max_chars = int(_cfg_get(cfg, "max_chars", 80))
    if max_chars > 0 and len(body) > max_chars:
        suffix = str(_cfg_get(cfg, "truncation_suffix", "以下略"))
        body = body[:max_chars] + suffix

    read_user_name = bool(_cfg_get(cfg, "read_user_name", True))
    clean_user = user_name.strip() if isinstance(user_name, str) else ""
    if read_user_name and clean_user:
        name_format = str(_cfg_get(cfg, "name_format", "{user}さん、{text}"))
        return re.sub(
            r"\{user\}|\{text\}",
            lambda m: clean_user if m.group(0) == "{user}" else body,
            name_format,
        )

    return body
