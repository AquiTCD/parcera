"""A fresh install must start, say what is missing, and be able to finish setup."""
from unittest.mock import MagicMock

import pytest

from core.factory import ParceraComponentFactory


def factory(tmp_path, settings):
    config = MagicMock()
    config.app_data_dir = str(tmp_path)
    config.full_system_prompt = "prompt"
    config.profile_mode = False
    config.verbose = False
    config.get.side_effect = lambda key, default=None: settings.get(key, default)
    return ParceraComponentFactory(config)


@pytest.mark.parametrize("provider", ["gemini", "openai"])
def test_the_server_can_be_built_before_an_api_key_is_set(tmp_path, monkeypatch, provider):
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    assert factory(tmp_path, {"llm": {"provider": provider, "providers": {provider: {}}}}).build_llm()


@pytest.mark.parametrize("variable", ["GOOGLE_API_KEY", "GEMINI_API_KEY"])
def test_a_key_from_the_environment_is_still_used(tmp_path, monkeypatch, variable):
    from core import factory as factory_module

    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, "key-from-env")
    passed = {}
    monkeypatch.setattr(factory_module, "FixedGeminiService", lambda **kwargs: passed.update(kwargs) or MagicMock())

    factory(tmp_path, {"llm": {"provider": "gemini", "providers": {"gemini": {}}}}).build_llm()

    assert passed["gemini_api_key"] != factory_module.MISSING_API_KEY


def engine_server(tts_manager=None, stt_manager=None, errors=None, busy=False):
    server = MagicMock()
    server.tts_engine_manager = tts_manager
    server.stt_engine_manager = stt_manager
    server.engine_errors = errors or {}
    server.engine_lock.locked.return_value = busy
    server.current_tts_provider = server.current_stt_provider = "speech_cpp"
    return server


def test_an_engine_of_the_previous_provider_does_not_count():
    """A switch that failed for want of files leaves the old engine running."""
    from core.speech_setup import with_engine_state

    server = engine_server(tts_manager=object(), stt_manager=object())
    server.current_tts_provider = "aivisspeech"
    base = {"items": [{"role": "tts", "model": "m", "installed": True}]}

    assert with_engine_state(base, server, installing=False)["items"][0]["stopped"]


@pytest.mark.parametrize(
    "server,stopped",
    [
        (engine_server(), ["tts", "stt"]),
        (engine_server(tts_manager=object(), stt_manager=object()), []),
        (engine_server(tts_manager=object(), stt_manager=object(), errors={"tts": "port"}), ["tts"]),
        (engine_server(busy=True), []),  # still starting up
    ],
)
def test_an_installed_engine_that_is_not_running_is_reported(server, stopped):
    from core.speech_setup import with_engine_state

    base = {"items": [{"role": r, "model": r, "installed": True} for r in ("tts", "stt")]}
    result = with_engine_state(base, server, installing=False)

    assert [i["role"] for i in result["items"] if i["stopped"]] == stopped


def status(binary, *installed):
    """Stand in for get_speech_status with a given set of things on disk."""
    def fake(provider_cfg, required_models):
        return {
            "platform_supported": True,
            "binary_installed": binary,
            "models": [{"name": m, "installed": binary and m in installed} for m in required_models],
        }
    return fake


TTS, STT = "irodori-tts-v5-pdd4", "haas-ja-v1.5"


@pytest.mark.parametrize(
    "tts,stt,binary,installed,missing",
    [
        ("speech_cpp", "speech_cpp", False, (), [TTS, STT]),
        ("speech_cpp", "speech_cpp", True, (TTS,), [STT]),
        ("speech_cpp", "speech_cpp", True, (TTS, STT), []),
        ("aivisspeech", "speech_cpp", False, (), [STT]),
        ("speech_cpp", "google", True, (), [TTS]),
        ("aivisspeech", "google", False, (), []),
    ],
)
def test_only_what_the_chosen_providers_need_is_missing(monkeypatch, tts, stt, binary, installed, missing):
    from core import speech_setup

    monkeypatch.setattr(speech_setup, "get_speech_status", status(binary, *installed))
    result = speech_setup.speech_setup_status({"tts": {"provider": tts}, "stt": {"provider": stt}})

    assert [i["model"] for i in result["items"] if not i["installed"]] == missing
    assert result["needed"] == bool(missing)
    assert result["binary_installed"] == (binary or (tts != "speech_cpp" and stt != "speech_cpp"))


def test_a_custom_stt_model_is_the_one_asked_for(monkeypatch):
    from core import speech_setup

    monkeypatch.setattr(speech_setup, "get_speech_status", status(True))
    settings = {
        "tts": {"provider": "google"},
        "stt": {"provider": "speech_cpp", "providers": {"speech_cpp": {"model_spec": "other-model"}}},
    }

    assert speech_setup.speech_setup_status(settings)["items"] == [
        {"role": "stt", "model": "other-model", "installed": False}
    ]


@pytest.mark.asyncio
async def test_ai_test_speech_uses_the_same_voice_as_a_real_reply(monkeypatch):
    from routers import tts_router

    sent = []

    async def synthesize(cfg, text, voice, speed=None):
        sent.append(voice)
        return b""

    monkeypatch.setattr(tts_router, "_synthesize_speech_cpp_wav", synthesize)
    server = MagicMock()
    server.config.settings = {"tts": {"provider": "speech_cpp", "providers": {"speech_cpp": {"voice": "none"}}}}
    endpoint = next(
        r.endpoint for r in tts_router.create_tts_router(lambda: server).routes if r.path.endswith("test-ai-speech")
    )
    with pytest.raises(Exception):  # the fake engine returns no audio
        await endpoint(tts_router.TestAISpeechRequest(text="hi"))

    assert sent == ["none"]
