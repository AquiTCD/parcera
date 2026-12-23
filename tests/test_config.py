import pytest
from unittest.mock import patch, mock_open
from src.core.config import ParceraConfig

def test_config_load_defaults():
    # Mocking file read to simulate a default config
    dummy_yaml = "profile_mode: true\nlog_level: DEBUG"
    with patch("builtins.open", mock_open(read_data=dummy_yaml)):
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", return_value=123.456):
                config = ParceraConfig(settings_path="test_settings.yaml")
                assert config.profile_mode is True
                # A leftover log_level no longer changes anything.
                assert config.verbose is False

def test_config_get_with_default():
    dummy_yaml = "llm:\n  provider: gemini"
    with patch("builtins.open", mock_open(read_data=dummy_yaml)):
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", return_value=123.456):
                config = ParceraConfig(settings_path="test_settings.yaml")
            # Nested get
            assert config.get("llm").get("provider") == "gemini"
            # Fallback
            assert config.get("nonexistent", "fallback") == "fallback"

def test_config_validation_fallback(caplog):
    # Feed intentionally invalid type (int for provider string)
    dummy_yaml = "llm:\n  provider: 12345"
    with patch("builtins.open", mock_open(read_data=dummy_yaml)):
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", return_value=123.456):
                config = ParceraConfig(settings_path="test_settings.yaml")
                
                # Should fallback to strict dict as specified in plan
                assert config.get("llm").get("provider") == 12345
                
                # Verify that warning was emitted
                assert "Config validation failed" in caplog.text


def test_an_unset_thinking_level_saved_as_empty_is_valid(caplog):
    """The settings screen saves "default" as an empty string."""
    dummy_yaml = (
        "llm:\n"
        "  providers:\n"
        "    gemini:\n"
        "      thinking_level: ''\n"
        "    openai:\n"
        "      thinking_level: ''\n"
    )
    with patch("builtins.open", mock_open(read_data=dummy_yaml)):
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", return_value=123.456):
                config = ParceraConfig(settings_path="test_settings.yaml")

    providers = config.get("llm")["providers"]
    assert providers["gemini"]["thinking_level"] is None
    assert providers["openai"]["thinking_level"] is None
    assert "Config validation failed" not in caplog.text


def test_knowledge_presets_defaults():
    from src.core.schema import ParceraSettings

    settings = ParceraSettings()
    assert settings.knowledge_presets == []
    assert settings.active_knowledge_preset_id == ""


def test_config_loads_knowledge_presets():
    dummy_yaml = (
        "active_knowledge_preset_id: sf6\n"
        "knowledge_presets:\n"
        "  - id: sf6\n"
        "    title: スト6配信\n"
        "    content: バーンアウトしたら攻める\n"
    )
    with patch("builtins.open", mock_open(read_data=dummy_yaml)):
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", return_value=123.456):
                config = ParceraConfig(settings_path="test_settings.yaml")
                presets = config.get("knowledge_presets")
                assert len(presets) == 1
                assert presets[0]["id"] == "sf6"
                assert presets[0]["title"] == "スト6配信"
                assert presets[0]["content"] == "バーンアウトしたら攻める"
                assert config.get("active_knowledge_preset_id") == "sf6"


def test_twitch_tts_settings_defaults_and_compat():
    from pydantic import ValidationError
    from src.core.schema import ParceraSettings, TwitchTTSSettings

    settings = ParceraSettings()
    tts = settings.twitch.tts
    assert tts.enabled is False
    assert tts.voice == ""
    assert tts.speed is None
    assert tts.output_mode == "auto"
    assert tts.read_user_name is True
    assert tts.name_format == "{user}さん、{text}"
    assert tts.max_chars == 80
    assert tts.truncation_suffix == "以下略"
    assert tts.replace_urls is True
    assert tts.url_replacement == "URL省略"
    assert tts.ignore_commands is True
    assert tts.strip_emotes is True
    assert tts.max_queue_size == 20

    # extra="allow" preserves unknown future fields
    extra_tts = TwitchTTSSettings(future_flag=True)
    assert extra_tts.model_extra == {"future_flag": True}

    # invalid output_mode fails validation
    with pytest.raises(ValidationError):
        TwitchTTSSettings(output_mode="invalid_mode")

    # backward compatibility: legacy YAML without twitch.tts still validates cleanly
    legacy_yaml = "twitch:\n  enabled: true\n  wake_word: パルセラ\n"
    with patch("builtins.open", mock_open(read_data=legacy_yaml)):
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", return_value=123.456):
                config = ParceraConfig(settings_path="test_settings.yaml")
                assert config.get("twitch", {}).get("enabled") is True
                assert config.get("twitch", {}).get("tts", {}).get("output_mode") == "auto"
                assert config.get("twitch", {}).get("tts", {}).get("max_queue_size") == 20

