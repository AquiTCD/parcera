"""FIFO ticket-based playback coordinator for serializing AI and Twitch TTS audio."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import io
import logging
import time
from typing import Deque, Iterable, Literal, Optional, Set
import uuid
import wave

logger = logging.getLogger(__name__)

PlaybackKind = Literal["ai", "tts"]
# Longest a reply may take to generate. A stalled request would otherwise hold its
# slot forever, blocking all playback and keeping the microphone closed.
AI_TURN_TIMEOUT_SEC = 90


def calculate_wav_duration_seconds(wav_bytes: bytes, default_sec: float = 5.0) -> float:
    """Calculate playback duration in seconds from WAV bytes.

    Falls back to ``default_sec`` when the buffer is empty or cannot be parsed.
    """
    if not wav_bytes:
        return 0.0
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frame_rate = wf.getframerate()
            frame_count = wf.getnframes()
            if frame_rate > 0 and frame_count >= 0:
                duration = frame_count / float(frame_rate)
                # Guard against streaming/unknown WAV headers (e.g. 0x7FFFFFFF frames)
                if duration > 300.0:
                    return default_sec
                return duration
    except Exception:
        pass
    return default_sec


@dataclass
class PlaybackTicket:
    kind: PlaybackKind
    utterance_id: str
    ready_event: asyncio.Event = field(default_factory=asyncio.Event)
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    expected_acks: Set[str] = field(default_factory=set)
    playback_started: bool = False
    total_audio_duration: float = 0.0
    active: bool = False
    active_at: float = 0.0  # time.monotonic() when this slot reached the front
    cancelled: bool = False
    finished: bool = False
    dropped: bool = False  # pushed out of a full queue


class PlaybackCoordinator:
    """Single FIFO queue coordinating AI turns and Twitch comment TTS playback.

    Callers reserve a ticket on arrival (before LLM/TTS synthesis completes) so
    playback order strictly matches arrival order regardless of synthesis speed.
    """

    _is_playback_coordinator: bool = True

    def __init__(self, safety_margin_sec: float = 2.5, default_timeout_sec: float = 10.0):
        self.safety_margin_sec = safety_margin_sec
        self.default_timeout_sec = default_timeout_sec
        self._queue: Deque[PlaybackTicket] = deque()

    @property
    def active_ticket(self) -> Optional[PlaybackTicket]:
        return self._queue[0] if self._queue else None

    @property
    def queue_size(self) -> int:
        return len(self._queue)

    @property
    def is_playing(self) -> bool:
        return bool(self._queue)

    def ai_occupied(self) -> bool:
        """An AI answer is being made or played. Comment read-aloud does not count.

        Safe to call from the audio thread.
        """
        return any(t.kind == "ai" for t in list(self._queue))

    def count_pending_tts(self) -> int:
        return sum(1 for t in self._queue if not t.active and t.kind == "tts" and not t.cancelled)

    def _promote_next(self) -> None:
        while self._queue and self._queue[0].cancelled:
            self._queue.popleft()
        if self._queue:
            head = self._queue[0]
            if not head.active:
                head.active = True
                head.active_at = time.monotonic()
                head.ready_event.set()

    def reserve(
        self,
        kind: PlaybackKind,
        utterance_id: Optional[str] = None,
        max_tts_queue_size: int = 0,
    ) -> PlaybackTicket:
        """Reserve a FIFO slot immediately.

        If ``kind == 'tts'`` and ``max_tts_queue_size > 0``, oldest pending
        (inactive) TTS tickets are cancelled and dropped so AI turns are never lost.
        """
        if kind == "tts" and max_tts_queue_size > 0:
            while self.count_pending_tts() >= max_tts_queue_size:
                dropped: Optional[PlaybackTicket] = None
                for t in self._queue:
                    if not t.active and t.kind == "tts" and not t.cancelled:
                        dropped = t
                        break
                if dropped is None:
                    break
                dropped.cancelled = True
                dropped.dropped = True
                dropped.finished = True
                dropped.ready_event.set()
                dropped.done_event.set()
                try:
                    self._queue.remove(dropped)
                except ValueError:
                    pass
                logger.info(
                    "PlaybackCoordinator: Dropped oldest pending TTS ticket %s (max=%d)",
                    dropped.utterance_id,
                    max_tts_queue_size,
                )

        ticket = PlaybackTicket(
            kind=kind,
            utterance_id=utterance_id or uuid.uuid4().hex,
        )
        self._queue.append(ticket)
        self._promote_next()
        return ticket

    async def wait_turn(self, ticket: PlaybackTicket) -> bool:
        """Wait until this ticket reaches the front of the FIFO queue.

        Returns ``False`` if the ticket was cancelled while waiting.
        """
        await ticket.ready_event.wait()
        return not ticket.cancelled

    def add_audio_duration(self, ticket: PlaybackTicket, wav_bytes: bytes) -> float:
        dur = calculate_wav_duration_seconds(wav_bytes, default_sec=self.default_timeout_sec)
        ticket.total_audio_duration += dur
        return dur

    def begin_playback(self, ticket: PlaybackTicket, expected_acks: Iterable[str]) -> None:
        """Register client IDs expected to send ``playback_done`` for this ticket."""
        ticket.expected_acks = {cid for cid in expected_acks if cid}
        ticket.playback_started = True
        if not ticket.expected_acks:
            ticket.done_event.set()

    def notify_done(self, utterance_id: str, client_id: Optional[str] = None) -> bool:
        """Record a ``playback_done`` acknowledgement from a client."""
        active = self.active_ticket
        if active is None or active.utterance_id != utterance_id:
            return False

        if client_id is None:
            active.expected_acks.clear()
            active.done_event.set()
            return True

        if client_id in active.expected_acks:
            active.expected_acks.discard(client_id)
            if not active.expected_acks:
                active.done_event.set()
            return True

        return False

    def on_client_disconnected(self, client_id: str) -> None:
        """Remove a disconnected client from the active ticket's expected ACKs."""
        active = self.active_ticket
        if active is None or not client_id:
            return
        if client_id in active.expected_acks:
            active.expected_acks.discard(client_id)
            if not active.expected_acks:
                logger.debug(
                    "PlaybackCoordinator: Releasing ticket %s after last client %s disconnected",
                    active.utterance_id,
                    client_id,
                )
                active.done_event.set()

    async def wait_playback_done(
        self,
        ticket: PlaybackTicket,
        timeout: Optional[float] = None,
    ) -> bool:
        """Wait for all expected ACKs or safety timeout.

        Returns ``True`` if completed normally (or skipped with 0 clients),
        ``False`` on timeout.
        """
        if ticket.cancelled:
            return True
        if not ticket.playback_started or not ticket.expected_acks:
            return True

        wait_timeout = (
            timeout
            if timeout is not None
            else (
                (ticket.total_audio_duration if ticket.total_audio_duration > 0 else self.default_timeout_sec)
                + self.safety_margin_sec
            )
        )
        try:
            await asyncio.wait_for(ticket.done_event.wait(), timeout=wait_timeout)
            return True
        except asyncio.TimeoutError:
            logger.warning(
                "PlaybackCoordinator: Timeout (%.2fs) waiting for playback_done on %s (remaining=%s)",
                wait_timeout,
                ticket.utterance_id,
                sorted(ticket.expected_acks),
            )
            return False

    def finish_ticket(self, ticket: PlaybackTicket) -> None:
        """Release a ticket and promote the next pending item (safe to call repeatedly)."""
        if ticket.finished:
            return
        ticket.finished = True
        ticket.cancelled = ticket.cancelled or not ticket.playback_started
        ticket.done_event.set()

        if self._queue and self._queue[0] is ticket:
            self._queue.popleft()
            self._promote_next()
        else:
            try:
                self._queue.remove(ticket)
            except ValueError:
                pass
