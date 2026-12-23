"""Why something said or received got no reaction."""

import logging
from enum import Enum
from typing import Optional

from core.logsetup import log_event

logger = logging.getLogger("parcera.ignored")


class IgnoreReason(str, Enum):
    MUTED = "muted"
    TOO_SHORT_AUDIO = "too_short_audio"
    AI_BUSY = "ai_busy"
    AI_BUSY_TWITCH = "ai_busy_twitch"
    AI_BUSY_TRAINING = "ai_busy_training"
    IGNORE_SENTENCE = "ignore_sentence"
    SHORT_TEXT = "short_text"
    PROBABILITY = "probability"
    EMPTY_RESULT = "empty_result"
    STT_ERROR = "stt_error"
    NG_WORD = "ng_word"
    IGNORED_USER = "ignored_user"
    USER_COOLDOWN = "user_cooldown"
    GLOBAL_COOLDOWN = "global_cooldown"
    QUEUE_FULL = "queue_full"
    EXPIRED = "expired"
    NO_WAKE_WORD = "no_wake_word"
    REACT_DISABLED = "react_disabled"
    BITS_DUPLICATE = "bits_duplicate"
    DUPLICATE_EVENT = "duplicate_event"
    TTS_PROVIDER_NOT_SPEECH_CPP = "tts_provider_not_speech_cpp"
    TTS_DISABLED = "tts_disabled"
    TTS_VOICE_NOT_CONFIGURED = "tts_voice_not_configured"
    TTS_TRAINING_BUSY = "tts_training_busy"
    TTS_FILTERED_EMPTY = "tts_filtered_empty"
    TTS_COORDINATOR_UNAVAILABLE = "tts_coordinator_unavailable"
    TTS_NO_CLIENT = "tts_no_client"


def log_ignored(
    reason: IgnoreReason,
    text: Optional[str] = None,
    *,
    source: str = "mic",
    user: Optional[str] = None,
) -> None:
    data = {"reason": reason.value, "source": source, "visible": False}
    if text is not None:
        data["text"] = text
    if user is not None:
        data["user"] = user
    detail = " ".join(part for part in (f"<{user}>" if user else None, text) if part)
    log_event(logger, "trace", f"Ignored ({reason.value}) {source}: {detail}".rstrip(": "), **data)
