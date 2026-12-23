"""Everything the app drops is logged once, with a reason and, where known, the text."""
import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.filters import ResponseWeightFilter
from core.ignore import IgnoreReason
from core.wrappers import ParceraSTTWrapper
from services.twitch_service import TwitchService


def ignored(caplog):
    return [(r.data["reason"], r.data.get("text")) for r in caplog.records if r.name == "parcera.ignored"]


@pytest.fixture(autouse=True)
def _levels(caplog):
    caplog.set_level(logging.DEBUG)


def recognizer(text=None, error=None):
    mock = MagicMock()
    mock.recognize = AsyncMock(return_value=MagicMock(text=text), side_effect=error)
    return mock


@pytest.mark.asyncio
async def test_busy_input_is_logged_without_text(caplog):
    wrapper = ParceraSTTWrapper(recognizer("x"), is_busy_handler=lambda _: True)

    await wrapper.recognize("s", b"\x00\x00")

    assert ignored(caplog) == [("ai_busy", None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs,reason",
    [({"text": ""}, "empty_result"), ({"error": RuntimeError("boom")}, "stt_error")],
)
async def test_recognition_without_text_is_logged(caplog, kwargs, reason):
    await ParceraSTTWrapper(recognizer(**kwargs)).recognize("s", b"\x00\x00")

    assert ignored(caplog) == [(reason, None)]


@pytest.mark.asyncio
async def test_filtered_text_keeps_the_text_and_the_filters_reason(caplog):
    response_filter = ResponseWeightFilter(ignore_sentences=["ごしちょうありがとうございました"])
    wrapper = ParceraSTTWrapper(recognizer("ごしちょうありがとうございました。"), response_filter=response_filter)

    result = await wrapper.recognize("s", b"\x00\x00")

    assert result.text == ""
    assert ignored(caplog) == [("ignore_sentence", "ごしちょうありがとうございました。")]


def test_filter_names_short_text():
    response_filter = ResponseWeightFilter()

    assert response_filter.should_respond("あ") is False
    assert response_filter.last_reason is IgnoreReason.SHORT_TEXT


def twitch_service(**twitch):
    server = MagicMock()
    server.config.get.return_value = twitch
    server.is_busy.return_value = False
    return TwitchService(server)


@pytest.mark.asyncio
async def test_twitch_cooldowns_and_full_queue_are_logged(caplog):
    service = twitch_service(user_cooldown=60, global_cooldown=0, max_queue_size=1)
    await service.enqueue("a", "first")
    await service.enqueue("b", "second")
    service.last_user_response_times["b"] = asyncio.get_event_loop().time()
    await service.enqueue("b", "third")

    assert ignored(caplog) == [("queue_full", "first"), ("user_cooldown", "third")]


@pytest.mark.asyncio
async def test_twitch_chat_filters_are_logged(caplog):
    from core.twitch_client import TwitchClient

    client = TwitchClient("id", "secret-value")
    client.update_settings(wake_word="ねえ", ignored_users=["bot"], ng_words=["だめ"])

    def message(name, text):
        msg = MagicMock(text=text, bits=0, emotes=None, first=False)
        msg.user.name = name
        msg.user.display_name = name
        msg.user.badges = {}
        return msg

    await client._on_chat_message(message("bot", "hi"))
    await client._on_chat_message(message("user", "だめです"))
    await client._on_chat_message(message("user", "こんにちは"))

    assert ignored(caplog) == [("ignored_user", "hi"), ("ng_word", "だめです"), ("no_wake_word", "こんにちは")]
