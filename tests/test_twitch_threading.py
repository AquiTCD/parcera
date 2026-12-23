import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.twitch_client import TwitchClient
from src.core.ws_sender import WsSender


def _run_in_foreign_loop(coro_factory):
    """Run a coroutine on a separate thread and loop, like twitchAPI does."""
    thread = threading.Thread(target=lambda: asyncio.run(coro_factory()))
    thread.start()
    return thread


@pytest.mark.anyio
async def test_handlers_from_foreign_thread_run_on_main_loop():
    client = TwitchClient("id", "secret")
    client.bind_main_loop()
    main_loop = asyncio.get_running_loop()
    seen = []

    async def on_message(name, text):
        seen.append(asyncio.get_running_loop())

    client.on_message_callback = on_message
    msg = MagicMock()
    msg.user.name = "viewer"
    msg.user.display_name = "Viewer"
    msg.text = "hello"

    handler = client._on_main_loop(client._on_chat_message)
    thread = _run_in_foreign_loop(lambda: handler(msg))
    for _ in range(100):
        if seen:
            break
        await asyncio.sleep(0.01)
    thread.join(timeout=2)

    assert seen == [main_loop]


@pytest.mark.anyio
async def test_foreign_handler_exception_is_logged(caplog):
    client = TwitchClient("id", "secret")
    client.bind_main_loop()

    async def boom(_data):
        raise RuntimeError("boom")

    thread = _run_in_foreign_loop(lambda: client._on_main_loop(boom)(None))
    for _ in range(100):
        if "boom" in caplog.text:
            break
        await asyncio.sleep(0.01)
    thread.join(timeout=2)

    assert "boom" in caplog.text


@pytest.mark.anyio
async def test_ws_sender_serializes_concurrent_sends():
    active = 0
    overlapped = False

    async def send_json(_payload):
        nonlocal active, overlapped
        active += 1
        overlapped = overlapped or active > 1
        await asyncio.sleep(0.01)
        active -= 1

    ws = MagicMock()
    ws.send_json = send_json
    sender = WsSender(ws)
    await asyncio.gather(*(sender.send_json({"n": i}) for i in range(5)))

    assert overlapped is False


@pytest.mark.anyio
async def test_ws_sender_closes_unresponsive_socket():
    async def never_returns(_payload):
        await asyncio.sleep(10)

    ws = MagicMock()
    ws.send_json = never_returns
    ws.close = AsyncMock()
    sender = WsSender(ws, timeout=0.05)

    with pytest.raises(asyncio.TimeoutError):
        await sender.send_json({})
    ws.close.assert_awaited()
