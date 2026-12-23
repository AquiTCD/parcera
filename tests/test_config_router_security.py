"""Security tests for /config/obs-asset and /config/settings endpoints."""
import json
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from fastapi import FastAPI
from routers.config_router import create_config_router


def _make_client(assets_dir: Path | None = None):
    """Create a test client with a mock server whose assets_dir is set."""
    mock_server = MagicMock()
    mock_server.config.get.return_value = {}

    if assets_dir is not None:
        mock_server.config.get.return_value = {
            "user": {"assets_dir": str(assets_dir)},
            "ai": {"assets_dir": str(assets_dir)},
        }

    app = FastAPI()
    router = create_config_router(lambda: mock_server)
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_invalid_avatar_type_returns_404(tmp_path):
    """Unrecognized avatar_type values must be rejected before any filesystem access."""
    client = _make_client()
    response = client.get("/config/obs-asset/../../etc/passwd/base.png")
    assert response.status_code == 404

def test_unknown_avatar_type_string_returns_404(tmp_path):
    """Arbitrary strings like 'admin' or 'system' are not valid avatar types."""
    client = _make_client()
    for bad_type in ("admin", "system", "root", "../user", "."):
        response = client.get(f"/config/obs-asset/{bad_type}/base.png")
        assert response.status_code == 404, f"Expected 404 for avatar_type={bad_type!r}"

def test_valid_avatar_type_with_missing_file_returns_404(tmp_path):
    """Valid type and real assets dir, but requested file does not exist → 404."""
    assets = tmp_path / "user"
    assets.mkdir()
    # No files created — directory exists but is empty

    mock_server = MagicMock()
    mock_server.config.get.return_value = {"user": {"assets_dir": str(assets)}}

    app = FastAPI()
    router = create_config_router(lambda: mock_server)
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/config/obs-asset/user/nonexistent.png")
    assert response.status_code == 404

def test_valid_avatar_type_serves_file(tmp_path):
    """Valid type with a real assets dir and file → 200."""
    assets = tmp_path / "user"
    assets.mkdir()
    (assets / "base.png").write_bytes(b"\x89PNG\r\n")

    mock_server = MagicMock()
    mock_server.config.get.return_value = {"user": {"assets_dir": str(assets)}}

    app = FastAPI()
    router = create_config_router(lambda: mock_server)
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/config/obs-asset/user/base.png")
    assert response.status_code == 200

def _make_full_settings_client(settings: dict):
    mock_server = MagicMock()
    mock_server.config.settings = settings
    app = FastAPI()
    router = create_config_router(lambda: mock_server)
    app.include_router(router)
    return TestClient(app)


def test_get_settings_does_not_leak_llm_api_keys():
    """GET /config/settings must not expose LLM provider API keys."""
    client = _make_full_settings_client({
        "llm": {
            "provider": "gemini",
            "providers": {
                "gemini": {"api_key": "SECRET_GEMINI", "model": "gemini-pro"},
                "openai": {"api_key": "SECRET_OPENAI", "model": "gpt-4o"},
            },
        },
        "avatars": {"show_debug": False},
    })
    data = json.dumps(client.get("/config/settings").json())
    assert "SECRET_GEMINI" not in data
    assert "SECRET_OPENAI" not in data
    assert "gemini-pro" in data  # non-sensitive fields preserved


def test_get_settings_does_not_leak_stt_tts_api_keys():
    """GET /config/settings must not expose STT/TTS provider API keys."""
    client = _make_full_settings_client({
        "stt": {"provider": "google", "providers": {"google": {"api_key": "STT_SECRET"}}},
        "tts": {"providers": {"google": {"api_key": "TTS_SECRET"}}},
    })
    data = json.dumps(client.get("/config/settings").json())
    assert "STT_SECRET" not in data
    assert "TTS_SECRET" not in data


def test_get_settings_strips_twitch_credentials():
    """GET /config/settings must not expose Twitch client_id or client_secret."""
    client = _make_full_settings_client({
        "twitch": {"client_id": "TWITCH_ID", "client_secret": "TWITCH_SECRET", "enabled": True},
        "avatars": {"show_debug": False},
    })
    data = json.dumps(client.get("/config/settings").json())
    assert "TWITCH_ID" not in data
    assert "TWITCH_SECRET" not in data


def test_obs_events_page_shows_cards_only():
    """Read-aloud moved to the comment source; this page is for event cards."""
    client = _make_client()
    page = client.get("/config/obs-events.html")
    assert page.status_code == 200
    assert "/ws/events" in page.text
    assert "/ws/tts" not in page.text
    uri = client.get("/config/obs-events-html-path").json()["file_uri"]
    assert uri.startswith("file://") and uri.endswith("obs-events.html")
    assert client.get("/config/obs-tts.html").status_code == 404


def test_get_settings_returns_200_with_display_fields():
    """GET /config/settings returns 200 and preserves display-safe fields."""
    client = _make_full_settings_client({
        "avatars": {"show_debug": True, "blink_interval_min": 3.0},
        "vad": {"volume_db_threshold": -25.0},
        "app": {"port": 8676},
    })
    resp = client.get("/config/settings")
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("avatars", {}).get("show_debug") is True
    assert body.get("vad", {}).get("volume_db_threshold") == -25.0


def test_path_traversal_in_filename_returns_403(tmp_path):
    """../secret in filename must be blocked by the existing traversal guard."""
    assets = tmp_path / "user"
    assets.mkdir()

    mock_server = MagicMock()
    mock_server.config.get.return_value = {"user": {"assets_dir": str(assets)}}

    app = FastAPI()
    router = create_config_router(lambda: mock_server)
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/config/obs-asset/user/..%2F..%2Fetc%2Fpasswd")
    assert response.status_code in (403, 404)


def test_reload_rejects_browser_origin():
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.routers.config_router import create_config_router

    server = MagicMock()
    app = FastAPI()
    app.include_router(create_config_router(lambda: server))

    res = TestClient(app).post("/config/reload", json={}, headers={"Origin": "https://evil.example"})

    assert res.status_code == 403
    server.config.refresh.assert_not_called()


def test_obs_asset_serves_images_only(tmp_path):
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.routers.config_router import create_config_router

    (tmp_path / "secret.txt").write_text("secret")
    server = MagicMock()
    server.config.get.return_value = {"user": {"assets_dir": str(tmp_path)}}
    app = FastAPI()
    app.include_router(create_config_router(lambda: server))

    assert TestClient(app).get("/config/obs-asset/user/secret.txt").status_code == 404


def test_obs_comments_page_and_path_endpoints():
    client = _make_client()
    page = client.get("/config/obs-comments.html").text
    assert "/ws/comments" in page
    # It reads the comments aloud too, and gives way to a newer reader (close 4000).
    assert "/ws/tts" in page and "playback_done" in page and "4000" in page
    uri = client.get("/config/obs-comments-html-path").json()["file_uri"]
    assert uri.startswith("file://") and uri.endswith("obs-comments.html")
