import asyncio
from unittest.mock import MagicMock

import pytest

from src.core.first_comment import FirstCommentTracker
from src.services.twitch_overlay_service import TwitchOverlayService


def test_reset_per_stream_and_survive_restart(tmp_path):
    path = tmp_path / "seen.json"
    tracker = FirstCommentTracker(path)
    tracker.set_stream("s1")
    assert tracker.observe("u1") is True
    assert tracker.observe("u1") is False

    restarted = FirstCommentTracker(path)
    restarted.set_stream("s1")
    assert restarted.observe("u1") is False

    restarted.set_stream("s2")  # Stream changed without a stream.online event.
    assert restarted.observe("u1") is True


def test_lagging_stream_list_never_forgets(tmp_path):
    tracker = FirstCommentTracker(tmp_path / "seen.json")
    tracker.set_stream("old")
    tracker.set_stream("new")  # stream.online arrives first...
    tracker.observe("u1")

    for lagging in (None, None, "old", None, "new"):  # ...while polls lag behind.
        tracker.set_stream(lagging)
        assert tracker.observe("u1") is False


def test_offline_is_not_saved_and_broken_file_is_ignored(tmp_path):
    path = tmp_path / "seen.json"
    offline = FirstCommentTracker(path)
    offline.set_stream(None)
    offline.observe("u1")
    assert not path.exists()

    path.write_text("{broken")
    tracker = FirstCommentTracker(path)
    tracker.set_stream("s1")
    assert tracker.observe("u1") is True


def _service(tmp_path, events=None):
    server = MagicMock()
    server.config.settings = {"twitch": {"overlay": {"events": events or {}}}}
    service = TwitchOverlayService(server, seen_path=tmp_path / "seen.json")
    shown = []

    def show_event(key, values, override=None):
        if (events or {}).get(key, {}).get("enabled") is False:
            return "disabled"
        shown.append(key)
        return "sent"

    service.show_event = show_event
    return service, shown


def _comment(user_id="1", first=False, broadcaster=False):
    return {"user_id": user_id, "display_name": "Viewer", "first": first, "is_broadcaster": broadcaster}


@pytest.mark.anyio
async def test_comment_waits_for_the_stream_state(tmp_path):
    service, shown = _service(tmp_path)
    service.tracker.set_stream("s1")
    service.tracker.observe("1")
    service.tracker = FirstCommentTracker(tmp_path / "seen.json")  # Restarted, state unknown.

    task = asyncio.create_task(service.handle_first_comment(_comment()))
    await asyncio.sleep(0.02)
    service.set_stream("s1")
    await task

    assert shown == []


@pytest.mark.anyio
async def test_card_choice(tmp_path):
    service, shown = _service(tmp_path)
    service.set_stream(None)
    await service.handle_first_comment(_comment("b", broadcaster=True))
    await service.handle_first_comment(_comment("n", first=True))
    await service.handle_first_comment(_comment("n"))
    await service.handle_first_comment(_comment("o"))
    assert shown == ["first_ever", "first_in_stream"]


@pytest.mark.anyio
async def test_disabled_first_ever_falls_back(tmp_path):
    service, shown = _service(tmp_path, {"first_ever": {"enabled": False}})
    service.set_stream(None)
    await service.handle_first_comment(_comment("n", first=True))
    assert shown == ["first_in_stream"]
