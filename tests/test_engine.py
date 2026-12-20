import os
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from src.core import engine
from src.core.engine import TTSEngineManager, resolve_engine_path


def test_resolve_engine_path_expands_tilde():
    assert resolve_engine_path("~/engines/run") == os.path.join(os.path.expanduser("~"), "engines", "run")


def test_resolve_engine_path_keeps_absolute_path():
    assert resolve_engine_path("/Applications/Foo.app/run") == "/Applications/Foo.app/run"


@pytest.mark.parametrize("empty", ["", None])
def test_resolve_engine_path_passes_through_empty(empty):
    assert resolve_engine_path(empty) == empty


def test_manager_stores_expanded_path():
    manager = TTSEngineManager("~/engines/run", "http://127.0.0.1:10101")
    assert manager.engine_path == os.path.join(os.path.expanduser("~"), "engines", "run")


def test_start_timeout_is_one_minute():
    assert engine.START_TIMEOUT_SEC == 60


async def test_start_launches_expanded_path(tmp_path):
    exe = tmp_path / "run"
    exe.write_text("")
    manager = TTSEngineManager(str(exe), "http://127.0.0.1:10101")
    manager.is_running = AsyncMock(side_effect=[False, True])
    proc = MagicMock()
    with patch("src.core.engine.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
        await manager.start()
    assert spawn.call_args.args[0] == str(exe)


async def test_start_waits_up_to_timeout_then_raises(tmp_path):
    exe = tmp_path / "run"
    exe.write_text("")
    manager = TTSEngineManager(str(exe), "http://127.0.0.1:10101")
    manager.is_running = AsyncMock(return_value=False)
    sleeps = []

    async def fake_sleep(sec):
        sleeps.append(sec)

    with patch("src.core.engine.asyncio.create_subprocess_exec", AsyncMock(return_value=MagicMock())), \
         patch("src.core.engine.asyncio.sleep", fake_sleep):
        with pytest.raises(RuntimeError, match="60 seconds"):
            await manager.start()
    assert sum(sleeps) == 60


async def test_start_raises_when_engine_missing(tmp_path):
    manager = TTSEngineManager(str(tmp_path / "nope"), "http://127.0.0.1:10101")
    manager.is_running = AsyncMock(return_value=False)
    with pytest.raises(FileNotFoundError):
        await manager.start()
