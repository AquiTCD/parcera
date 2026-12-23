from unittest.mock import AsyncMock, MagicMock

import pytest

from src.services.twitch_service import TwitchService


async def _event_callback(twitch_settings):
    server = MagicMock()
    server.config.settings = {"twitch": {"enabled": True, **twitch_settings}}
    server.twitch_client.is_chat_started = True
    server.twitch_client.is_eventsub_started = True
    service = TwitchService(server)
    service.enqueue = AsyncMock()
    await service.sync_client()
    return service, server.twitch_client.on_event_callback


@pytest.mark.anyio
@pytest.mark.parametrize("event_type", ["follow", "subscribe", "raid"])
async def test_disabled_reaction_is_not_sent_to_ai(event_type):
    service, callback = await _event_callback({f"react_to_{event_type}": False})
    await callback(event_type, {"user_name": "viewer"})
    service.enqueue.assert_not_called()


@pytest.mark.anyio
async def test_reaction_defaults_to_enabled():
    service, callback = await _event_callback({})
    await callback("follow", {"user_name": "viewer"})
    service.enqueue.assert_awaited_once()
