from unittest.mock import MagicMock

from src.core.schema import TwitchTTSSettings
from src.core.twitch_tts_formatter import format_twitch_comment


def test_command_exclusion_on_and_off():
    assert format_twitch_comment("Alice", "!uptime", {"ignore_commands": True}) is None
    assert format_twitch_comment("Alice", "  !so bob", {"ignore_commands": True}) is None
    assert format_twitch_comment("Alice", "！ヘルプ", {"ignore_commands": True}) is None
    assert (
        format_twitch_comment("Alice", "!uptime", {"ignore_commands": False, "read_user_name": False})
        == "!uptime"
    )


def test_url_replacement_and_empty_body_skip():
    cfg = {"replace_urls": True, "url_replacement": "URL省略", "read_user_name": False}
    assert (
        format_twitch_comment("Alice", "見て https://example.com と http://a.b/c だ", cfg)
        == "見て URL省略 と URL省略 だ"
    )

    cfg_keep = {"replace_urls": False, "read_user_name": False}
    assert (
        format_twitch_comment("Alice", "https://example.com", cfg_keep) == "https://example.com"
    )

    # Empty replacement leaving only whitespace should skip (no username-only read)
    cfg_empty = {"replace_urls": True, "url_replacement": "", "read_user_name": True}
    assert format_twitch_comment("Alice", "https://example.com", cfg_empty) is None


def test_emote_stripping_inclusive_overlap_oob_and_magicmock():
    # twitchAPI 4.5.0 format: string indices, inclusive end_position
    emotes = {
        "25": [{"start_position": "0", "end_position": "4"}],  # "Kappa"
        "99": [{"start_position": "12", "end_position": "14"}],  # "LUL"
    }
    res = format_twitch_comment(
        "Alice",
        "Kappa こんにちは LUL",
        {"strip_emotes": True, "read_user_name": False},
        emotes=emotes,
    )
    assert res == "こんにちは"

    # Overlapping ranges and out-of-range span (e.g. /me stripped text)
    weird_emotes = {
        "1": [
            {"start_position": "0", "end_position": "3"},
            {"start_position": "2", "end_position": "5"},
            {"start_position": "50", "end_position": "60"},
            {"start_position": "bad", "end_position": "2"},
        ]
    }
    assert (
        format_twitch_comment(
            "Alice",
            "abcdef hi",
            {"strip_emotes": True, "read_user_name": False},
            emotes=weird_emotes,
        )
        == "hi"
    )

    # Emote-only message must be skipped even when read_user_name=True
    assert (
        format_twitch_comment(
            "Alice",
            "Kappa",
            {"strip_emotes": True, "read_user_name": True},
            emotes={"25": [{"start_position": "0", "end_position": "4"}]},
        )
        is None
    )

    # MagicMock emotes (common in tests) must be safely ignored
    assert (
        format_twitch_comment(
            "Alice",
            "こんにちは",
            {"strip_emotes": True, "read_user_name": False},
            emotes=MagicMock(),
        )
        == "こんにちは"
    )


def test_max_chars_truncation_and_unlimited():
    cfg = {"max_chars": 5, "truncation_suffix": "以下略", "read_user_name": False}
    assert format_twitch_comment("Alice", "あいうえおかきく", cfg) == "あいうえお以下略"
    assert format_twitch_comment("Alice", "あいうえお", cfg) == "あいうえお"

    cfg_unlimited = {"max_chars": 0, "read_user_name": False}
    long_text = "あ" * 150
    assert format_twitch_comment("Alice", long_text, cfg_unlimited) == long_text


def test_name_format_safe_replace_and_pydantic_cfg():
    cfg = TwitchTTSSettings(read_user_name=True, name_format="{user}さん、{text}")
    # Braces in comment text must NOT trigger str.format() KeyError/ValueError
    assert format_twitch_comment("アキ", "テスト{foo}だよ", cfg) == "アキさん、テスト{foo}だよ"

    # None or blank username falls back to body only
    assert format_twitch_comment(None, "こんにちは", cfg) == "こんにちは"
    assert format_twitch_comment("   ", "こんにちは", cfg) == "こんにちは"

    # Whitespace normalization
    assert format_twitch_comment("アキ", "  やっほー\n  元気？  ", cfg) == "アキさん、やっほー 元気？"

    # Backslash in url_replacement must not crash re.sub
    cfg_bs = {"replace_urls": True, "url_replacement": r"link\1", "read_user_name": False}
    assert format_twitch_comment("アキ", "https://example.com", cfg_bs) == r"link\1"

    # Single-pass name_format replacement prevents double-substitution when user contains {text}
    assert format_twitch_comment("{text}", "本文", cfg) == "{text}さん、本文"
