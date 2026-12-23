"""Python side of the app log.

Every record leaves this process as one JSON line on stdout; the Tauri side
writes the files. Records are formatted by the caller and written by a
listener thread, so audio callbacks never wait on the pipe.
"""

import atexit
import json
import logging
import logging.handlers
import os
import queue
import re
import sys
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Optional

# Our own packages log everything; libraries only from INFO up.
_OWN_LOGGERS = ("core", "services", "routers", "parcera", "run_server", "__main__")

# These print tokens or request URLs below the level given here.
_LIBRARY_LEVELS = {
    "twitchAPI": logging.INFO,
    "uvicorn.error": logging.INFO,
    "uvicorn.access": logging.WARNING,
    "httpx": logging.WARNING,
    "httpcore": logging.WARNING,
    "openai": logging.WARNING,
}

_MIN_SECRET_LEN = 8
_MASK = "***"
_SECRET_KEYS = {"api_key", "client_secret", "access_token", "refresh_token"}
_SECRET_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"""(\b(?:key|api_key|apikey|access_token|refresh_token|client_secret)=)[^&\s"']+""",
        r"""((?:api_key|client_secret|access_token|refresh_token)["']?\s*:\s*["'])[^"']+""",
        r"""(oauth:)[a-z0-9]+""",
        r"""(authorization["']?\s*[:=]\s*["']?(?:(?:bearer|oauth|basic|token)\s+)?)[^\s"',}]+""",
        r"""(\bbearer\s+)[a-z0-9._~+/\-]{8,}=*""",
    )
]

#: Id of the utterance being handled. A task keeps its own value, so every
#: line logged while processing one utterance carries it.
current_uid: ContextVar[Optional[str]] = ContextVar("parcera_uid", default=None)

_secrets: set = set()
_queue_handler: Optional[logging.Handler] = None
_listener: Optional[logging.handlers.QueueListener] = None


def register_secret(value: Any) -> None:
    if isinstance(value, str) and len(value) >= _MIN_SECRET_LEN:
        _secrets.add(value)


def register_secrets(settings: Any) -> None:
    """Register every secret-named string anywhere in a settings tree."""
    if isinstance(settings, dict):
        for key, value in settings.items():
            if key in _SECRET_KEYS and isinstance(value, str):
                register_secret(value)
            else:
                register_secrets(value)
    elif isinstance(settings, list):
        for item in settings:
            register_secrets(item)


def register_env_secrets() -> None:
    for name, value in os.environ.items():
        if name.endswith(("_API_KEY", "_SECRET", "_TOKEN")):
            register_secret(value)


def redact(text: str) -> str:
    # Longest first: replacing a prefix of a longer secret would expose the rest.
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, _MASK)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(rf"\g<1>{_MASK}", text)
    return text


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {
            str(k): _MASK if k in _SECRET_KEYS and v else _redact_value(v) for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value))


def _is_own(name: str) -> bool:
    return name.split(".")[0] in _OWN_LOGGERS


def _category(record: logging.LogRecord) -> str:
    if record.name == "parcera.chat":
        return "conversation"
    if "twitch" in record.name.lower():
        return "integration"
    if not _is_own(record.name):
        return "external"
    if "config" in record.name:
        return "config"
    if record.levelno <= logging.DEBUG:
        return "trace"
    return "lifecycle"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        extra = getattr(record, "data", None)
        # A library may use `data` for something of its own.
        data = dict(extra) if isinstance(extra, dict) else ({"data": extra} if extra else {})
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        line = {
            "ts": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "cat": getattr(record, "cat", None) or _category(record),
            "src": record.name,
            "msg": redact(record.getMessage()),
        }
        uid = getattr(record, "uid", None) or current_uid.get()
        if uid:
            line["uid"] = uid
        if data:
            line["data"] = _redact_value(data)
        # A lone surrogate must not cost us the line.
        return json.dumps(line, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8")


class _QueueHandler(logging.handlers.QueueHandler):
    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        line = self.format(record)
        return logging.makeLogRecord({"msg": line, "levelno": record.levelno, "name": record.name})


def log_event(
    logger: logging.Logger,
    cat: str,
    msg: str,
    *,
    level: int = logging.INFO,
    uid: Optional[str] = None,
    **data: Any,
) -> None:
    """Log with an explicit category and structured fields."""
    logger.log(level, msg, extra={"cat": cat, "uid": uid, "data": data})


def _log_uncaught(exc_type, exc, traceback) -> None:
    logging.getLogger("run_server").critical("Uncaught exception", exc_info=(exc_type, exc, traceback))


def setup_logging(stream=None) -> None:
    """Send all logging to `stream` (stdout) as JSON lines. Later calls do nothing."""
    global _queue_handler, _listener
    if _listener is not None:
        return

    register_env_secrets()
    records: queue.SimpleQueue = queue.SimpleQueue()
    _queue_handler = _QueueHandler(records)
    _queue_handler.setFormatter(JsonFormatter())
    output = logging.StreamHandler(stream or sys.stdout)
    output.setFormatter(logging.Formatter("%(message)s"))
    _listener = logging.handlers.QueueListener(records, output)
    _listener.start()

    root = logging.getLogger()
    root.handlers = [_queue_handler]
    root.setLevel(logging.INFO)
    for name in _OWN_LOGGERS:
        logging.getLogger(name).setLevel(logging.DEBUG)
    for name, level in _LIBRARY_LEVELS.items():
        logging.getLogger(name).setLevel(level)
    logging.captureWarnings(True)
    sys.excepthook = _log_uncaught


def flush_logs() -> None:
    """Block until everything logged so far has been written."""
    if _listener is not None:
        _listener.stop()
        _listener.start()


def shutdown_logging() -> None:
    global _queue_handler, _listener
    if _listener is None:
        return
    _listener.stop()
    logging.getLogger().removeHandler(_queue_handler)
    for name in _OWN_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    sys.excepthook = sys.__excepthook__
    logging.captureWarnings(False)
    _secrets.clear()
    _queue_handler = _listener = None


atexit.register(flush_logs)
