"""Delivery of Twitch data to the OBS browser sources."""

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Set

from core.first_comment import FirstCommentTracker
from core.platform_utils import app_support_base
from core.twitch_overlay_config import resolve_overlay_event
from core.ws_sender import WsSender

logger = logging.getLogger(__name__)

PAGE_BACKLOG = 100
STREAM_STATE_WAIT_SECONDS = 5.0


class _PageClient:
    """One browser source, written to from its own queue."""

    def __init__(self, websocket: Any):
        self.sender = WsSender(websocket)
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=PAGE_BACKLOG)
        self.task = asyncio.create_task(self._write())

    async def _write(self):
        try:
            while True:
                await self.sender.send_json(await self.queue.get())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.info(f"Browser source send failed: {e}")

    def push(self, payload: Dict[str, Any]) -> None:
        if self.task.done():
            return
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(payload)


class TwitchOverlayService:
    def __init__(self, server: Any, seen_path: Optional[Path] = None):
        self.server = server
        self.tracker = FirstCommentTracker(
            seen_path or Path(app_support_base("Parcera")) / "twitch_first_comments.json"
        )
        self._stream_known = asyncio.Event()
        self._comment_clients: Dict[Any, _PageClient] = {}
        self._event_clients: Dict[Any, _PageClient] = {}
        self._sends: Set[asyncio.Task] = set()

    def add_comment_client(self, websocket: Any) -> None:
        client = _PageClient(websocket)
        self._comment_clients[websocket] = client
        client.push(self._comment_settings())
        # A replaced page that was offline when the reader left still has to hear it.
        if getattr(self.server, "_tts_ws", None) is None:
            client.push({"type": "reader_free"})

    def reader_freed(self) -> None:
        """Let a page that was replaced as the reader take the reading back."""
        self._push_all(self._comment_clients, {"type": "reader_free"})

    def remove_comment_client(self, websocket: Any) -> None:
        self._remove(self._comment_clients, websocket)

    def add_event_client(self, websocket: Any) -> None:
        self._event_clients[websocket] = _PageClient(websocket)

    def remove_event_client(self, websocket: Any) -> None:
        self._remove(self._event_clients, websocket)

    @staticmethod
    def _remove(clients: Dict[Any, _PageClient], websocket: Any) -> None:
        client = clients.pop(websocket, None)
        if client is not None:
            client.task.cancel()

    @staticmethod
    def _push_all(clients: Dict[Any, _PageClient], payload: Dict[str, Any]) -> None:
        """Queue for every page without waiting on any of them."""
        for client in clients.values():
            client.push(payload)

    @property
    def has_comment_viewers(self) -> bool:
        return bool(self._comment_clients)

    @property
    def shows_comments(self) -> bool:
        twitch = self.server.config.settings.get("twitch") or {}
        return twitch.get("show_comments", True) is not False

    def _comment_settings(self) -> Dict[str, Any]:
        """How the comment page should look; it cannot read the settings itself."""
        twitch = self.server.config.settings.get("twitch") or {}
        return {
            "type": "settings",
            "visible": self.shows_comments,
            "background": twitch.get("comment_background", 0.65),
            "font_size": twitch.get("comment_font_size", 28),
            "start": "bottom" if twitch.get("comment_start") == "bottom" else "top",
        }

    def broadcast_comment(self, name: str, text: str, seconds: Optional[int] = None) -> None:
        """Add a row to the list. With `seconds` it removes itself (test comments)."""
        payload = {"type": "comment", "name": name, "text": text}
        if seconds:
            payload["seconds"] = seconds
        # Sent while hidden too: the page keeps them for when the list comes back.
        self._push_all(self._comment_clients, payload)

    def apply_settings(self) -> None:
        self._push_all(self._comment_clients, self._comment_settings())

    def set_stream(self, stream_id: Optional[str]) -> None:
        self.tracker.set_stream(stream_id)
        self._stream_known.set()

    async def handle_first_comment(self, comment: Mapping[str, Any]) -> None:
        """Show a welcome card for a viewer's first comment."""
        user_id = comment.get("user_id")
        if not user_id or comment.get("is_broadcaster"):
            return
        if not self.tracker.resolved:
            try:
                await asyncio.wait_for(self._stream_known.wait(), STREAM_STATE_WAIT_SECONDS)
            except asyncio.TimeoutError:
                self.set_stream(None)
        first_in_stream = self.tracker.observe(str(user_id))
        values = {"name": comment.get("display_name")}
        first_ever = bool(comment.get("first"))
        if first_ever and self.show_event("first_ever", values) != "disabled":
            return
        if first_in_stream:
            self.show_event("first_in_stream", values)

    def spawn_first_comment(self, comment: Mapping[str, Any]) -> None:
        task = asyncio.create_task(self.handle_first_comment(comment))
        self._sends.add(task)
        task.add_done_callback(self._sends.discard)

    def show_event(
        self, key: str, values: Mapping[str, Any], override: Optional[Mapping[str, Any]] = None
    ) -> str:
        """Send an event card to the overlay page. Returns "sent", "disabled" or "not_connected".

        Events are dropped when the page is not connected, never replayed later.
        """
        payload = resolve_overlay_event(self.server.config.settings, key, values, override)
        if payload is None:
            return "disabled"
        if not self._event_clients:
            return "not_connected"
        self._push_all(self._event_clients, payload)
        return "sent"

    async def close(self) -> None:
        clients = list(self._comment_clients.values()) + list(self._event_clients.values())
        tasks = [client.task for client in clients] + list(self._sends)
        self._comment_clients.clear()
        self._event_clients.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
