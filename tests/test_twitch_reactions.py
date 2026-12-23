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


@pytest.mark.anyio
async def test_new_events_reach_the_ai_with_their_details():
    service, callback = await _event_callback({})
    await callback("resubscribe", {"user_name": "a", "months": 12, "message": "ただいま"})
    await callback("gift", {"user_name": "b", "count": 5})
    await callback("bits", {"user_name": "c", "count": 100, "message": "調子どう？"})

    sent = [(c.args[1], c.kwargs["event_type"]) for c in service.enqueue.await_args_list]
    assert sent == [
        ("Resubscription: 12 months. Message: ただいま", "resubscribe"),
        ("Gifted 5 subscriptions", "gift"),
        ("Cheered 100 bits. Message: 調子どう？", "bits"),
    ]


@pytest.mark.anyio
async def test_resub_and_gift_follow_the_subscribe_toggle():
    service, callback = await _event_callback({"react_to_subscribe": False, "react_to_bits": False})
    for event_type in ("resubscribe", "gift", "bits"):
        await callback(event_type, {"user_name": "a"})
    service.enqueue.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("missing, expected_calls", [([], 0), (["cheer"], 1)])
async def test_cheer_chat_is_left_to_the_cheer_event_only_when_subscribed(missing, expected_calls):
    from src.core.twitch_client import TwitchClient

    client = TwitchClient("id", "secret")
    client.react_to_bits = True
    client.is_eventsub_started = True
    client.missing_subscriptions = missing
    client.on_message_callback = AsyncMock()
    message = MagicMock()
    message.user.name = "viewer"
    message.text = "Cheer100"
    message.bits = 100

    await client._on_chat_message(message)

    assert client.on_message_callback.await_count == expected_calls


@pytest.mark.anyio
async def test_disabling_stops_eventsub_even_while_subscribing():
    server = MagicMock()
    server.config.settings = {"twitch": {"enabled": False}}
    server.twitch_client.is_chat_started = False
    server.twitch_client.is_eventsub_started = False  # Worker has not finished.
    server.twitch_client.stop_eventsub = AsyncMock()

    await TwitchService(server).sync_client()

    server.twitch_client.stop_eventsub.assert_awaited_once()
