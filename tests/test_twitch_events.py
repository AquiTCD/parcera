import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from twitchAPI.type import EventSubSubscriptionConflict

from src.core.twitch_client import TwitchClient

LISTENERS = [
    "listen_channel_follow_v2",
    "listen_channel_raid",
    "listen_channel_subscribe",
    "listen_channel_subscription_message",
    "listen_channel_subscription_gift",
    "listen_channel_cheer",
    "listen_stream_online",
]


def _client():
    client = TwitchClient("id", "secret")
    client.SUBSCRIBE_HOLD_SECONDS = 0.05
    client.EVENTSUB_RETRY_INTERVAL = 0.001
    client.on_event_callback = AsyncMock()
    return client


def _event(**fields):
    data = MagicMock()
    for key, value in fields.items():
        setattr(data.event, key, value)
    return data


def _user(**extra):
    return {"user_id": "1", "user_login": "taro", "user_name": "たろう", **extra}


def _dispatched(client):
    return [call.args for call in client.on_event_callback.await_args_list]


@pytest.mark.anyio
async def test_every_listener_is_registered_and_only_failures_retry():
    client = _client()
    client.eventsub = MagicMock()
    for name in LISTENERS:
        setattr(client.eventsub, name, AsyncMock())
    client.eventsub.listen_channel_cheer = AsyncMock(side_effect=[RuntimeError("x"), None])
    client.eventsub.listen_channel_raid = AsyncMock(side_effect=EventSubSubscriptionConflict("dup"))
    client.get_me = AsyncMock(return_value=MagicMock(id="9"))

    await client._subscription_worker()

    for name in LISTENERS:
        expected = 2 if name == "listen_channel_cheer" else 1
        assert getattr(client.eventsub, name).await_count == expected, name
    assert client.missing_subscriptions == []


@pytest.mark.anyio
async def test_permanently_failing_listener_is_reported():
    client = _client()
    client.EVENTSUB_RETRIES = 2
    client.eventsub = MagicMock()
    for name in LISTENERS:
        setattr(client.eventsub, name, AsyncMock())
    client.eventsub.listen_channel_cheer = AsyncMock(side_effect=RuntimeError("scope"))
    client.get_me = AsyncMock(return_value=MagicMock(id="9"))

    await client._subscription_worker()

    assert client.missing_subscriptions == ["cheer"]


@pytest.mark.anyio
@pytest.mark.parametrize("resub_first", [True, False])
async def test_resubscribe_wins_over_subscribe_in_either_order(resub_first):
    client = _client()
    message = MagicMock(text="ただいま")
    sub = _event(**_user(tier="1000", is_gift=False))
    resub = _event(**_user(tier="1000", cumulative_months=12, message=message))

    calls = [(client._on_resubscribe, resub), (client._on_subscribe, sub)]
    for handler, data in calls if resub_first else reversed(calls):
        await handler(data)
    await asyncio.sleep(0.1)

    assert [kind for kind, _ in _dispatched(client)] == ["resubscribe"]
    assert _dispatched(client)[0][1]["months"] == 12


@pytest.mark.anyio
async def test_lone_subscribe_is_delivered_after_the_hold():
    client = _client()
    await client._on_subscribe(_event(**_user(tier="1000", is_gift=False)))
    client.on_event_callback.assert_not_called()
    await asyncio.sleep(0.1)
    assert _dispatched(client)[0][0] == "subscribe"


@pytest.mark.anyio
async def test_gift_recipients_are_skipped_and_anonymous_gifter_is_named():
    client = _client()
    await client._on_subscribe(_event(**_user(tier="1000", is_gift=True)))
    await client._on_gift(_event(user_id=None, user_login=None, user_name=None, total=5, is_anonymous=True, tier="1000"))
    await asyncio.sleep(0.1)

    assert _dispatched(client) == [("gift", {
        "user_id": None, "user_login": None, "user_name": "匿名さん", "count": 5, "tier": "1000",
    })]


@pytest.mark.anyio
async def test_events_apply_ignored_login_and_ng_words():
    client = _client()
    client.update_settings(ignored_users=["taro"], ng_words=["ばか"])

    await client._on_follow(_event(**_user()))
    await client._on_follow(_event(user_id="2", user_login="x", user_name="ばか"))
    client.on_event_callback.assert_not_called()

    await client._on_cheer(_event(user_id="3", user_login="jiro", user_name="じろう", bits=100, message="ばか", is_anonymous=False))
    assert _dispatched(client)[0][1]["message"] == ""
