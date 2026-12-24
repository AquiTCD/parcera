"""The limits the settings screen shows must be the ones the server applies."""
from pathlib import Path

import yaml

from services.twitch_service import TwitchService

DEFAULTS = Path(__file__).resolve().parents[1] / "configs" / "settings.default.yaml"


def test_default_settings_match_the_service_fallbacks():
    twitch = yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))["twitch"]

    assert twitch["user_cooldown"] == TwitchService.USER_COOLDOWN_DEFAULT
    assert twitch["global_cooldown"] == TwitchService.GLOBAL_COOLDOWN_DEFAULT
    assert twitch["max_queue_size"] == TwitchService.MAX_QUEUE_SIZE
    assert twitch["queue_expiry_seconds"] == TwitchService.QUEUE_EXPIRY
