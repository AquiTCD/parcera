"""Who has already commented in the current stream."""

import json
import logging
import os
from pathlib import Path
from typing import Optional, Set

logger = logging.getLogger(__name__)

class FirstCommentTracker:
    def __init__(self, path: Path):
        self._path = path
        self._seen: Set[str] = set()
        self._stream_id: Optional[str] = None
        self._replaced_ids: Set[str] = set()
        self.resolved = False  # False until we know whether a stream is live.

    def set_stream(self, stream_id: Optional[str]) -> None:
        """Apply the latest known stream id; None means no stream was reported.

        The stream list lags behind stream.online: it can come back empty, or
        still name the previous stream. Only an id never seen before resets.
        """
        self.resolved = True
        if stream_id is None or stream_id == self._stream_id or stream_id in self._replaced_ids:
            return
        if self._stream_id is not None:
            self._replaced_ids.add(self._stream_id)
        self._stream_id = stream_id
        self._seen = self._load(stream_id)

    def observe(self, user_id: str) -> bool:
        """Record a commenter and return True on their first comment of the stream."""
        if user_id in self._seen:
            return False
        self._seen.add(user_id)
        self._save()
        return True

    def _load(self, stream_id: str) -> Set[str]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if data.get("stream_id") == stream_id:
                return {str(user) for user in data.get("users", [])}
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning(f"Ignoring unreadable first-comment file: {e}")
        return set()

    def _save(self) -> None:
        if self._stream_id is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._path.with_suffix(".tmp")
            temp.write_text(json.dumps({"stream_id": self._stream_id, "users": sorted(self._seen)}), encoding="utf-8")
            os.replace(temp, self._path)
        except OSError as e:
            logger.warning(f"Failed to save first-comment file: {e}")
