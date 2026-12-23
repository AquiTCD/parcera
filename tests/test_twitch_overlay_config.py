from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.twitch_overlay_config import EVENT_KEYS, resolve_overlay_event, validate_asset
from src.routers.config_router import create_config_router

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _settings(overlay):
    return {"twitch": {"overlay": overlay}, "app": {"port": 9000}}


def test_existing_users_without_overlay_get_defaults():
    for key in EVENT_KEYS:
        event = resolve_overlay_event({}, key, {"name": "たろう"})
        assert event["sound"] == "chime"
        assert event["transition"] == "fade"
        assert event["duration_ms"] == 5000
        assert "たろう" in event["message"]


def test_placeholders_are_replaced_literally():
    settings = _settings({"events": {"raid": {"message": "{name} {viewers} [{months}] {other} {0}"}}})
    event = resolve_overlay_event(settings, "raid", {"name": "a{viewers}", "viewers": 3})
    assert event["message"] == "a{viewers} 3 [] {other} {0}"


@pytest.mark.parametrize("bad", [None, "", "abc", -5, 10_000])
def test_invalid_values_fall_back_without_failing(bad):
    settings = _settings({"volume": bad, "duration_seconds": bad,
                          "events": {"follow": {"transition": bad, "message": None}}})
    event = resolve_overlay_event(settings, "follow", {"name": "x"})
    assert 0.0 <= event["volume"] <= 1.0
    assert 1000 <= event["duration_ms"] <= 60000
    assert event["transition"] == "fade"


def test_message_default_and_explicit_empty():
    missing = _settings({"events": {"follow": {"message": None}}})
    empty = _settings({"events": {"follow": {"message": ""}}})
    assert "x" in resolve_overlay_event(missing, "follow", {"name": "x"})["message"]
    assert resolve_overlay_event(empty, "follow", {"name": "x"})["message"] == ""


def test_disabled_event_and_broken_shapes():
    assert resolve_overlay_event(_settings({"events": {"follow": {"enabled": False}}}), "follow", {}) is None
    assert resolve_overlay_event(_settings("broken"), "follow", {}) is not None
    assert resolve_overlay_event(_settings({"events": {"follow": 1}}), "follow", {}) is not None


def test_message_height_color_and_size_are_shared_by_all_events():
    def text_of(event):
        return event["text_position"], event["text_color"], event["text_size"]

    chosen = _settings({"text_position": 10, "text_color": "#ff8800", "text_size": 12})
    broken = _settings({"text_position": 500, "text_color": "red;x", "text_size": "big"})

    assert text_of(resolve_overlay_event(chosen, "raid", {})) == (10, "#ff8800", 12)
    assert text_of(resolve_overlay_event(_settings({}), "raid", {})) == (90, "#ffffff", 6)
    assert text_of(resolve_overlay_event(broken, "raid", {})) == (90, "#ffffff", 6)
    # A test button shows what has not been saved yet.
    tried = resolve_overlay_event(chosen, "raid", {}, override={"text_position": 50})
    assert text_of(tried) == (50, "#ff8800", 12)


def test_assets_need_matching_suffix_and_content(tmp_path):
    good = tmp_path / "a.png"
    good.write_bytes(PNG)
    fake = tmp_path / "b.png"
    fake.write_text("secret")
    wrong_suffix = tmp_path / "c.txt"
    wrong_suffix.write_bytes(PNG)

    assert validate_asset(str(good), "image") == good
    assert validate_asset(str(good), "sound") is None
    assert validate_asset(str(fake), "image") is None
    assert validate_asset(str(wrong_suffix), "image") is None
    assert validate_asset(str(tmp_path / "missing.png"), "image") is None
    assert validate_asset("//server/share/a.png", "image") is None


def test_asset_route_serves_only_configured_files(tmp_path):
    image = tmp_path / "a.png"
    image.write_bytes(PNG)
    server = MagicMock()
    server.config.settings = _settings({"events": {"follow": {"image": str(image)}}})
    app = FastAPI()
    app.include_router(create_config_router(lambda: server))
    client = TestClient(app)

    url = resolve_overlay_event(server.config.settings, "follow", {})["image_url"]
    assert url.startswith("http://127.0.0.1:9000/config/overlay-asset/follow/image?")
    res = client.get(url.removeprefix("http://127.0.0.1:9000"))
    assert res.content == PNG
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "no-store"
    assert client.get("/config/overlay-asset/raid/image").status_code == 404
    assert client.get("/config/overlay-asset/follow/other").status_code == 404
