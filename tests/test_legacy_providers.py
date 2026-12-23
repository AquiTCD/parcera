"""Settings written before the local Moonshine / Faster-Whisper recognizers were removed."""
import json

import pytest

from src.core.config import ParceraConfig


def load(tmp_path, user_settings):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(user_settings), encoding="utf-8")
    return ParceraConfig(str(path)), path


def test_speech_cpp_is_the_default(tmp_path):
    config, _ = load(tmp_path, {})

    assert config.get("stt")["provider"] == "speech_cpp"
    assert config.get("tts")["provider"] == "speech_cpp"


@pytest.mark.parametrize("removed", ["moonshine", "faster_whisper"])
def test_removed_recognizer_is_read_as_speech_cpp(tmp_path, removed):
    config, path = load(tmp_path, {
        "stt": {"provider": removed, "fallback": {"provider": removed}},
    })

    assert config.get("stt")["provider"] == "speech_cpp"
    assert config.stt.provider == "speech_cpp"
    assert config.get("stt")["fallback"]["provider"] == ""
    # The user's file is left as it was.
    assert json.loads(path.read_text(encoding="utf-8"))["stt"]["provider"] == removed


def test_other_providers_are_kept(tmp_path):
    config, _ = load(tmp_path, {
        "stt": {"provider": "google", "fallback": {"provider": "azure"}},
        "tts": {"provider": "aivisspeech"},
    })

    assert config.get("stt")["provider"] == "google"
    assert config.get("stt")["fallback"]["provider"] == "azure"
    assert config.get("tts")["provider"] == "aivisspeech"
