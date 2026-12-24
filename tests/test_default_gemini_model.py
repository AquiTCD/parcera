"""The default Gemini model is stated in several places; they must agree."""
from pathlib import Path

import yaml

from core.schema import GeminiConfig

DEFAULT = "gemini-helium"


def test_schema_and_default_settings_agree_on_the_model():
    path = Path(__file__).parent.parent / "configs" / "settings.default.yaml"
    llm = yaml.safe_load(path.read_text(encoding="utf-8"))["llm"]

    assert GeminiConfig().model == DEFAULT
    assert llm["providers"]["gemini"]["model"] == DEFAULT
    assert llm["fallback"]["providers"]["gemini"]["model"] == DEFAULT


def test_factory_uses_the_same_model_when_none_is_saved(tmp_path):
    from unittest.mock import MagicMock

    from core.factory import ParceraComponentFactory

    config = MagicMock(app_data_dir=str(tmp_path), full_system_prompt="", profile_mode=False, verbose=False)
    service = ParceraComponentFactory(config)._build_llm_service("gemini", {"gemini": {"api_key": "x"}})

    assert service.model == DEFAULT
    assert service.thinking_level is None
