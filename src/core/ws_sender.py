"""Serialized, time-limited sends for a WebSocket shared by several producers."""

import asyncio
from typing import Any

DEFAULT_SEND_TIMEOUT = 10.0


class WsSender:
    def __init__(self, websocket: Any, timeout: float = DEFAULT_SEND_TIMEOUT):
        self.websocket = websocket
        self._timeout = timeout
        self._lock = asyncio.Lock()

    async def send_json(self, payload: dict) -> None:
        async with self._lock:
            try:
                await asyncio.wait_for(self.websocket.send_json(payload), self._timeout)
            except asyncio.TimeoutError:
                # A cancelled send may leave a partial frame, so the socket is unusable.
                await self.close(code=1011, reason="send timeout")
                raise

    async def close(self, code: int = 1000, reason: str = "") -> None:
        try:
            await asyncio.wait_for(self.websocket.close(code=code, reason=reason), self._timeout)
        except Exception:
            pass
