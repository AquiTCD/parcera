"""Settings changes apply without a restart, and a failed switch keeps what worked."""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from core import engine_switch


def make_server(**settings):
    server = MagicMock()
    server.config.get.side_effect = lambda key, default=None: settings.get(key, default)
    server.engine_lock = asyncio.Lock()
    server.reload_generation = 0
    server.engine_errors = {}
    server.current_tts_provider = "aivisspeech"
    server.current_stt_provider = "google"
    server.current_llm_hash = json.dumps(settings.get("llm", {}), sort_keys=True)
    server.tts.close = AsyncMock()
    server.tts_engine_manager.stop = AsyncMock()
    server.tts_engine_manager.api_url = "http://127.0.0.1:10101"
    server.stt_engine_manager = None
    server.reload_llm = AsyncMock()
    return server


def make_manager(monkeypatch, events, fail=None, ready=True):
    manager = MagicMock()

    async def start():
        events.append("start new")
        if fail:
            raise RuntimeError(fail)

    manager.api_url = "http://127.0.0.1:18080"
    manager.start = start
    manager.stop = AsyncMock(side_effect=lambda: events.append("stop new"))
    monkeypatch.setattr(engine_switch, "build_tts_engine_manager", lambda *a: manager)
    monkeypatch.setattr(engine_switch, "get_speech_status", lambda *a: {"ready": ready})
    return manager


SPEECH = {"tts": {"provider": "speech_cpp"}, "stt": {"provider": "google"}}


@pytest.mark.asyncio
async def test_the_old_engine_stops_only_after_the_new_one_runs(monkeypatch):
    events = []
    server = make_server(**SPEECH)
    old = server.tts_engine_manager
    old.stop.side_effect = lambda: events.append("stop old")
    manager = make_manager(monkeypatch, events)

    assert await engine_switch.apply_providers(server) == {}

    assert events == ["start new", "stop old"]
    assert server.tts_engine_manager is manager
    assert server.current_tts_provider == "speech_cpp"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [{"fail": "port in use"}, {"ready": False}])
async def test_a_switch_that_fails_keeps_the_old_voice(monkeypatch, failure):
    server = make_server(**SPEECH)
    old_manager, old_tts = server.tts_engine_manager, server.tts
    make_manager(monkeypatch, [], **failure)

    errors = await engine_switch.apply_providers(server)

    assert "tts" in errors
    assert server.tts_engine_manager is old_manager and server.tts is old_tts
    assert server.current_tts_provider == "aivisspeech"
    old_manager.stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_llm_changed_together_with_tts_is_applied(monkeypatch):
    server = make_server(llm={"provider": "openai"}, **SPEECH)
    server.current_llm_hash = "something else"
    make_manager(monkeypatch, [])

    await engine_switch.apply_providers(server)

    server.reload_llm.assert_awaited_once()


@pytest.mark.asyncio
async def test_of_two_quick_saves_only_the_latest_is_applied(monkeypatch):
    server = make_server(**SPEECH)
    applied = []

    async def apply(s):
        applied.append(s.reload_generation)
        return {}

    monkeypatch.setattr(engine_switch, "apply_providers", apply)
    async with server.engine_lock:  # an engine operation is in the way
        first = asyncio.create_task(engine_switch.apply_latest(server))
        second = asyncio.create_task(engine_switch.apply_latest(server))
        await asyncio.sleep(0)

    assert await first is None
    assert await second == {}
    assert applied == [2]


@pytest.mark.asyncio
@pytest.mark.parametrize("path,role", [("/speech/start", "tts"), ("/speech/stt/start", "stt")])
async def test_starting_after_a_download_also_switches_the_provider(monkeypatch, path, role):
    """The switch failed earlier for want of files, so the old client is still in use."""
    from routers import speech_router

    switched = []

    async def switch(server, provider_cfg=None):
        switched.append(role)

    monkeypatch.setattr(speech_router, "get_speech_status", lambda *a: {"ready": True})
    monkeypatch.setattr(speech_router, f"switch_{role}", switch)
    server = make_server(tts={"provider": "speech_cpp"}, stt={"provider": "speech_cpp"})
    server.config.settings = {"tts": {"provider": "speech_cpp"}, "stt": {"provider": "speech_cpp"}}
    endpoint = next(
        r.endpoint for r in speech_router.create_speech_router(lambda: server).routes if r.path == path
    )

    assert await endpoint(None) == {"started": True}
    assert switched == [role]


class FakeEngine:
    """Stands in for TTSEngineManager; `running` plays the part of the process."""

    def __init__(self, events, name, path="/bin/engine", url="http://127.0.0.1:10101",
                 args=None, fail=False, on_start=None):
        self.engine_path, self.api_url, self.args = path, url, list(args or [])
        self.health_path, self.env = "/version", None
        self.events, self.name, self.fail, self.on_start = events, name, fail, on_start
        self.running = False

    async def start(self):
        self.events.append(f"start {self.name}")
        self.running = True
        if self.on_start:
            await self.on_start()
        if self.fail:
            raise RuntimeError("did not come up")

    async def stop(self):
        self.events.append(f"stop {self.name}")
        self.running = False


def make_engine_server(monkeypatch, settings, running=None, wanted=None, provider="aivisspeech"):
    server = make_server(**settings)
    # The dict itself, so a test can change the settings mid-switch.
    server.config.get.side_effect = lambda key, default=None: settings.get(key, default)
    server.pending_engines = set()
    server.applied_engines, server.failed_engines = {}, {}
    server.current_tts_provider = provider
    server.tts_engine_manager = running
    if running:
        running.running = True
    monkeypatch.setattr(engine_switch, "build_tts_engine_manager", lambda *a: wanted)
    monkeypatch.setattr(engine_switch, "get_speech_status", lambda *a: {"ready": True})
    return server


def tts(provider, **provider_cfg):
    return {"tts": {"provider": provider, "providers": {provider: provider_cfg}},
            "stt": {"provider": "google"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("answers", [True, False])
async def test_an_engine_the_user_runs_must_answer_before_the_switch(monkeypatch, answers):
    events, probed = [], []
    old = FakeEngine(events, "old")
    server = make_engine_server(monkeypatch, tts("voicevox"), running=old)
    old_tts = server.tts

    async def probe(url, path):
        probed.append(url)
        return answers

    monkeypatch.setattr(engine_switch, "_answers", probe)
    errors = await engine_switch.apply_providers(server)

    assert probed == ["http://127.0.0.1:50021"]  # where the client will connect
    assert ("tts" in errors) is not answers
    assert old.running is not answers
    assert (server.tts is old_tts) is not answers


@pytest.mark.asyncio
async def test_saving_an_unrelated_setting_leaves_the_engine_alone(monkeypatch):
    events = []
    old = FakeEngine(events, "old")
    server = make_engine_server(monkeypatch, tts("aivisspeech"), running=old,
                                wanted=FakeEngine(events, "same"))

    assert await engine_switch.apply_providers(server) == {}

    assert events == [] and server.tts_engine_manager is old


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_a_changed_engine_restarts_on_its_port_without_adopting_itself(monkeypatch, fail):
    events = []
    old = FakeEngine(events, "old")
    new = FakeEngine(events, "new", path="/bin/other", fail=fail)
    server = make_engine_server(monkeypatch, tts("aivisspeech"), running=old, wanted=new)

    errors = await engine_switch.apply_providers(server)

    if fail:
        assert "tts" in errors
        assert events == ["stop old", "start new", "stop new", "start old"]
        assert server.tts_engine_manager is old and old.running
    else:
        assert errors == {}
        assert events == ["stop old", "start new"]
        assert server.tts_engine_manager is new


@pytest.mark.asyncio
@pytest.mark.parametrize("running,error", [(False, None), (True, "did not come up")])
async def test_an_engine_that_is_not_up_is_started_on_the_next_save(monkeypatch, running, error):
    events = []
    old = FakeEngine(events, "old") if running else None
    new = FakeEngine(events, "new")
    server = make_engine_server(monkeypatch, tts("aivisspeech"), running=old, wanted=new)
    if error:
        server.engine_errors["tts"] = error

    assert await engine_switch.apply_providers(server) == {}

    assert server.tts_engine_manager is new and new.running
    assert server.engine_errors == {}


@pytest.mark.asyncio
async def test_a_save_that_arrives_during_a_switch_does_not_mix_the_two(monkeypatch):
    settings = tts("speech_cpp")
    events = []

    async def newer_save():
        settings["tts"] = tts("voicevox")["tts"]

    new = FakeEngine(events, "new", url="http://127.0.0.1:18080", on_start=newer_save)
    server = make_engine_server(monkeypatch, settings, wanted=new)
    server.factory.build_tts = lambda: settings["tts"]["provider"]

    await engine_switch.switch_tts(server)

    assert (server.tts, server.current_tts_provider) == ("speech_cpp", "speech_cpp")


@pytest.mark.asyncio
async def test_recognizer_and_engine_stay_in_step_when_settings_change_mid_switch(monkeypatch):
    settings = {"tts": {"provider": "aivisspeech"}, "stt": {"provider": "speech_cpp"}}
    events = []

    async def newer_save():
        settings["stt"] = {"provider": "google"}

    engine = FakeEngine(events, "stt", url="http://127.0.0.1:18081", on_start=newer_save)
    server = make_engine_server(monkeypatch, settings)
    server.reload_stt = lambda: setattr(server, "current_stt_provider", settings["stt"]["provider"])
    monkeypatch.setattr(engine_switch, "build_stt_engine_manager", lambda *a: engine)

    await engine_switch.switch_stt(server)
    # The newer save is applied next, and must see that speech.cpp is what is running.
    await engine_switch.switch_stt(server)

    assert server.stt_engine_manager is None and not engine.running


@pytest.mark.asyncio
@pytest.mark.parametrize("during", ["start", "stop of the old engine"])
async def test_no_engine_is_orphaned_when_a_switch_is_cancelled(monkeypatch, during):
    import run_server

    events, hang = [], asyncio.Event()

    async def block():
        hang.set()
        await asyncio.Event().wait()

    old = FakeEngine(events, "old", url="http://127.0.0.1:1")
    new = FakeEngine(events, "new", on_start=block if during == "start" else None)
    server = make_engine_server(monkeypatch, tts("speech_cpp"), running=old, wanted=new)
    if during != "start":
        stop = old.stop

        async def slow_stop():
            if not hang.is_set():
                await block()
            await stop()

        old.stop = slow_stop

    switch = asyncio.create_task(engine_switch.switch_tts(server))
    await hang.wait()
    switch.cancel()
    await asyncio.gather(switch, return_exceptions=True)
    await run_server.stop_engines(server)

    assert not old.running and not new.running


@pytest.mark.asyncio
async def test_start_passes_the_requested_args_into_the_switch(monkeypatch):
    from routers import speech_router

    seen = []

    async def switch(server, provider_cfg=None):
        seen.append(provider_cfg["args"])

    monkeypatch.setattr(speech_router, "get_speech_status", lambda *a: {"ready": True})
    monkeypatch.setattr(speech_router, "switch_tts", switch)
    server = make_server()
    server.config.settings = {"tts": {"provider": "speech_cpp"}}
    endpoint = next(
        r.endpoint for r in speech_router.create_speech_router(lambda: server).routes
        if r.path == "/speech/start"
    )

    await endpoint(speech_router.SpeechStartRequest(args=["serve", "--add-voice", "a=b"]))

    assert seen == [["serve", "--add-voice", "a=b"]]


@pytest.mark.asyncio
async def test_a_setting_that_failed_is_not_retried_by_later_saves(monkeypatch):
    """Every mute toggle reloads the config; a typo must not restart the voice each time."""
    events = []
    old = FakeEngine(events, "old")
    bad = FakeEngine(events, "bad", path="/nope/run", fail=True)
    server = make_engine_server(monkeypatch, tts("aivisspeech"), running=old, wanted=bad)
    server.applied_engines = {}

    client = server.tts
    first = await engine_switch.apply_providers(server)
    events.clear()

    # Still unapplied, so still reported, and the voice in use is not repointed.
    assert await engine_switch.apply_providers(server) == first != {}
    assert events == [] and old.running and server.tts is client


@pytest.mark.asyncio
async def test_voices_applied_before_saving_survive_an_unrelated_save(monkeypatch):
    events = []
    running = FakeEngine(events, "running", args=["serve", "--add-voice", "a=b"])
    server = make_engine_server(monkeypatch, tts("aivisspeech"), running=running,
                                wanted=FakeEngine(events, "saved", args=["serve"]))
    server.applied_engines = {}
    engine_switch.note_saved_engine(server, "tts")  # as /speech/start does

    assert await engine_switch.apply_providers(server) == {}

    assert events == [] and running.running


@pytest.mark.asyncio
async def test_the_same_port_written_differently_does_not_end_with_no_engine(monkeypatch):
    events = []
    old = FakeEngine(events, "old", url="http://127.0.0.1:10101")
    new = FakeEngine(events, "new", url="http://localhost:10101")
    server = make_engine_server(monkeypatch, tts("aivisspeech", api_url=new.api_url),
                                running=old, wanted=new)

    assert await engine_switch.apply_providers(server) == {}

    assert events == ["stop old", "start new"]
    assert new.running


@pytest.mark.asyncio
async def test_an_engine_the_user_starts_after_a_failed_switch_is_picked_up(monkeypatch):
    up = []
    server = make_engine_server(monkeypatch, tts("voicevox"))

    async def probe(url, path):
        return bool(up)

    monkeypatch.setattr(engine_switch, "_answers", probe)
    server.current_tts_provider = "voicevox"
    server.failed_engines["tts"] = ((None, None), "did not answer")

    assert "tts" in await engine_switch.apply_providers(server)
    up.append(True)
    assert await engine_switch.apply_providers(server) == {}
    assert server.failed_engines == {}


def test_a_new_llm_reaches_the_pipeline_that_answers():
    import run_server

    server = MagicMock()
    run_server.ParceraServer._sync_to_server(server)

    assert server.aiavatar_server.sts.llm is server.llm


@pytest.mark.asyncio
async def test_the_merge_threshold_is_set_on_the_pipeline():
    from core.interaction import InteractionController

    avatar = MagicMock()
    avatar.is_busy.return_value = False
    avatar.aiavatar_server.websockets = {}
    avatar.aiavatar_server.sts.merge_request_threshold = None

    config = MagicMock(profile_mode=False)
    config.refresh.return_value = False
    await InteractionController(avatar, config).on_recognized("parcera-session", "hello there", send_thinking=False)

    assert avatar.aiavatar_server.sts.merge_request_threshold
