import asyncio
import os
import pytest
from collections import deque
from unittest.mock import AsyncMock, MagicMock, patch

from src.core import engine
from src.core.engine import (
    TTSEngineManager,
    build_tts_engine_manager,
    get_tts_health_path,
    resolve_engine_path,
)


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
    proc.returncode = None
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

    proc = MagicMock()
    proc.returncode = None
    with patch("src.core.engine.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)), \
         patch("src.core.engine.asyncio.sleep", fake_sleep):
        with pytest.raises(RuntimeError, match="60 seconds"):
            await manager.start()
    assert sum(sleeps) == 60


async def test_start_raises_when_engine_missing(tmp_path):
    manager = TTSEngineManager(str(tmp_path / "nope"), "http://127.0.0.1:10101")
    manager.is_running = AsyncMock(return_value=False)
    with pytest.raises(FileNotFoundError):
        await manager.start()


def test_get_tts_health_path_defaults():
    assert get_tts_health_path("aivisspeech", {}) == "/version"
    assert get_tts_health_path("speech_cpp", {}) == "/health"
    assert get_tts_health_path("speech_cpp", {"health_path": "/ready"}) == "/ready"


def test_build_tts_engine_manager_speech_cpp():
    manager = build_tts_engine_manager(
        "speech_cpp",
        {
            "engine_path": "~/bin/speech",
            "api_url": "http://127.0.0.1:18080/",
            "model_dir": "~/models",
            "args": ["serve", "irodori-tts-v5-pdd4"],
        },
    )
    assert manager is not None
    assert manager.engine_path == os.path.join(os.path.expanduser("~"), "bin", "speech")
    assert manager.api_url == "http://127.0.0.1:18080"
    assert manager.health_path == "/health"
    assert manager.args == ["serve", "irodori-tts-v5-pdd4"]
    assert manager.env == {"SPEECH_MODEL_DIR": os.path.join(os.path.expanduser("~"), "models")}


def test_build_tts_engine_manager_returns_none_without_path():
    assert build_tts_engine_manager("speech_cpp", {"api_url": "http://127.0.0.1:18080"}) is None


def test_build_tts_engine_manager_skips_missing_add_voice(tmp_path):
    existing = tmp_path / "ok.voice.gguf"
    existing.write_bytes(b"ok")
    missing = tmp_path / "gone.voice.gguf"
    manager = build_tts_engine_manager(
        "speech_cpp",
        {
            "engine_path": "~/bin/speech",
            "api_url": "http://127.0.0.1:18080",
            "args": [
                "serve",
                "irodori-tts-v5-pdd4",
                "--add-voice",
                f"gone={missing}",
                "--add-voice",
                f"ok={existing}",
            ],
        },
    )
    assert manager is not None
    assert manager.args == ["serve", "irodori-tts-v5-pdd4", "--add-voice", f"ok={existing}"]


def _stream(data: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return reader


async def test_engine_output_is_drained_into_the_log(tmp_path, caplog):
    """An unread pipe fills up and blocks the engine."""
    exe = tmp_path / "speech"
    exe.write_text(
        "#!/bin/sh\n"
        "i=0; while [ $i -lt 3000 ]; do echo \"out $i\"; echo \"progress $i ........................\" >&2; i=$((i+1)); done\n"
        "printf '\\rlast-line\\n'\n"
    )
    exe.chmod(0o755)
    manager = TTSEngineManager(str(exe), "http://127.0.0.1:18099", health_path="/health")
    manager.is_running = AsyncMock(return_value=False)
    caplog.set_level("DEBUG")

    with pytest.raises(RuntimeError, match="exited early with code 0"):
        await asyncio.wait_for(manager.start(), 20)

    lines = [r.getMessage() for r in caplog.records if r.name.endswith("engine.output")]
    assert any("out 2999" in line for line in lines)
    assert any("last-line" in line for line in lines)


async def test_an_error_printed_onto_a_progress_bar_is_kept():
    from src.core.engine import _drain

    # A bar ends with a carriage return; a crash message ends the line it lands on.
    data = b"loading:  42%|###  | 3/9libc++abi: failed to allocate buffer\n"
    tail = deque(maxlen=10)

    await _drain(_stream(data), tail)

    assert "failed to allocate buffer" in tail[0]


async def test_unfinished_progress_bars_are_not_logged(caplog):
    from src.core.engine import _drain

    data = (
        b"emitting double-array:   1% |      |\r"
        b"emitting double-array:  42% |###   |\r"
        b"emitting double-array: 100% |######|\n"
        b"cpu usage 40%\n"
    )
    caplog.set_level("DEBUG")
    tail = deque(maxlen=10)

    await _drain(_stream(data), tail)

    lines = [r.getMessage() for r in caplog.records]
    assert lines == ["emitting double-array: 100% |######|", "cpu usage 40%"]
    assert list(tail) == lines


async def test_start_detects_early_crash_with_stderr(tmp_path):
    exe = tmp_path / "speech"
    exe.write_text("")
    manager = TTSEngineManager(str(exe), "http://127.0.0.1:18080", health_path="/health", args=["serve"])
    manager.is_running = AsyncMock(return_value=False)

    proc = MagicMock()
    proc.returncode = 2
    proc.stdout = _stream(b"")
    proc.stderr = _stream(b"bad model flag\n")

    with patch("src.core.engine.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
        with pytest.raises(RuntimeError, match="exited early with code 2: bad model flag"):
            await manager.start()

    assert spawn.call_args.args[:2] == (str(exe), "serve")
    assert manager.process is None


async def test_stop_kills_on_timeout():
    manager = TTSEngineManager("/bin/true", "http://127.0.0.1:18080")
    proc = MagicMock()
    proc.terminate = MagicMock()
    proc.kill = MagicMock()
    proc.wait = AsyncMock(side_effect=[TimeoutError(), 0])
    manager.process = proc

    await manager.stop()
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()
    assert manager.process is None


@pytest.mark.parametrize("occupant_is_ours", [True, False])
async def test_start_replaces_only_our_own_leftover_engine(tmp_path, occupant_is_ours):
    exe = tmp_path / "speech"
    exe.write_text("")
    manager = TTSEngineManager(str(exe), "http://127.0.0.1:18080", args=["serve"], replace_leftover=True)
    manager.is_running = AsyncMock(return_value=True)
    command = f"{exe} serve m" if occupant_is_ours else "/Applications/Other.app/speech serve m"
    # A second, unrelated program listens on the same port at another address.
    manager._listeners = MagicMock(return_value=[(11, command), (22, "/usr/bin/other-server")])
    manager._evict_port_occupant = AsyncMock()
    proc = MagicMock()
    proc.returncode = None

    with patch("src.core.engine.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
        await manager.start()

    if occupant_is_ours:
        manager._evict_port_occupant.assert_awaited_once_with([11])
    else:
        manager._evict_port_occupant.assert_not_awaited()
    assert spawn.await_count == int(occupant_is_ours)


async def test_stop_tolerates_an_engine_that_already_exited():
    manager = TTSEngineManager("/bin/true", "http://127.0.0.1:18080")
    proc = MagicMock()
    proc.terminate = MagicMock(side_effect=ProcessLookupError)
    proc.wait = AsyncMock(return_value=0)
    manager.process = proc

    await manager.stop()

    assert manager.process is None


def test_only_speech_cpp_engines_replace_leftovers():
    speech = build_tts_engine_manager("speech_cpp", {"engine_path": "~/bin/speech"})
    aivis = build_tts_engine_manager("aivisspeech", {"engine_path": "~/bin/run"})
    stt = engine.build_stt_engine_manager("speech_cpp", {"engine_path": "~/bin/speech"})
    assert (speech.replace_leftover, aivis.replace_leftover, stt.replace_leftover) == (True, False, True)


async def test_start_evicts_stale_server_missing_expected_voice(tmp_path):
    exe = tmp_path / "speech"
    exe.write_text("")
    manager = TTSEngineManager(
        str(exe),
        "http://127.0.0.1:18080",
        health_path="/health",
        args=["serve", "irodori-tts-v5-pdd4", "--add-voice", "ParceraV2=/tmp/v2.voice.gguf"],
    )
    manager.is_running = AsyncMock(side_effect=[True, True])
    manager._loaded_voices = AsyncMock(return_value={"none", "parcera"})
    manager._evict_port_occupant = AsyncMock()
    proc = MagicMock()
    proc.returncode = None

    with patch("src.core.engine.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
        await manager.start()

    manager._evict_port_occupant.assert_awaited_once()
    spawn.assert_awaited_once()
