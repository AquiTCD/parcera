from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from src.services.voice_service import (
    apply_voice_to_args,
    cleanup_preview_session,
    commit_voice_preview,
    delete_voice,
    generate_voice_previews,
    list_voices,
    remove_voice_from_args,
    validate_voice_name,
)


def test_validate_voice_name():
    assert validate_voice_name("parcera_01-a") == "parcera_01-a"
    for bad in ["", "../evil", "a/b", "has space", "a;rm"]:
        with pytest.raises(ValueError):
            validate_voice_name(bad)


def test_apply_and_remove_voice_args():
    args = ["serve", "irodori-tts-v5-pdd4", "--port", "18080"]
    updated = apply_voice_to_args(args, "parcera", "/tmp/p.voice.gguf")
    assert updated[-2:] == ["--add-voice", "parcera=/tmp/p.voice.gguf"]

    replaced = apply_voice_to_args(updated, "parcera", "/tmp/new.voice.gguf")
    assert replaced.count("--add-voice") == 1
    assert replaced[-1] == "parcera=/tmp/new.voice.gguf"

    removed = remove_voice_from_args(replaced, "parcera")
    assert "--add-voice" not in removed


def test_list_and_delete_voices(tmp_path: Path):
    models = tmp_path / "models"
    voices = tmp_path / "voices"
    models.mkdir()
    voices.mkdir()
    (voices / "alpha.voice.gguf").write_bytes(b"abc")
    (models / "beta.voice.gguf").write_bytes(b"defg")
    (voices / "alpha.voice.gguf").write_bytes(b"123")

    cfg = {"model_dir": str(models)}
    found = list_voices(cfg)
    assert [v["name"] for v in found] == ["alpha", "beta"]

    assert delete_voice(cfg, "alpha") is True
    assert delete_voice(cfg, "alpha") is False
    assert [v["name"] for v in list_voices(cfg)] == ["beta"]


@pytest.mark.anyio
async def test_generate_voice_previews_writes_temp_files(tmp_path: Path):
    models = tmp_path / "models"
    models.mkdir()
    cfg = {
        "model_dir": str(models),
        "api_url": "http://127.0.0.1:18080",
        "model": "Irodori-TTS-v5-Small-PDD-4step",
        "codec_decoder": "w768-48k",
    }

    mock_res = MagicMock(content=b"RIFFfakewav", raise_for_status=MagicMock())
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None
    mock_client.post.return_value = mock_res

    with patch("src.services.voice_service.httpx.AsyncClient", return_value=mock_client):
        result = await generate_voice_previews(cfg, voice_caption="ハキハキと明るい若い女性", tag="[excited, bright]", count=3)

    assert len(result["candidates"]) == 3
    session_dir = tmp_path / "voices" / ".tmp" / result["session_id"]
    assert session_dir.exists()
    assert len(list(session_dir.glob("*.wav"))) == 3

    cleanup_preview_session(cfg, result["session_id"])
    assert not session_dir.exists()


@pytest.mark.anyio
async def test_commit_voice_preview_cleans_up_temp_dir(tmp_path: Path):
    models = tmp_path / "models"
    models.mkdir()
    exe = tmp_path / "speech"
    exe.write_text("")
    session_id = "a" * 32
    session_dir = tmp_path / "voices" / ".tmp" / session_id
    session_dir.mkdir(parents=True)
    (session_dir / "cand_0.wav").write_bytes(b"wav0")
    (session_dir / "cand_1.wav").write_bytes(b"wav1")
    out_voice = tmp_path / "voices" / "gyaru.voice.gguf"

    async def fake_communicate():
        out_voice.write_bytes(b"gguf_bytes")
        return b"", b""

    proc = MagicMock()
    proc.returncode = 0
    proc.communicate = fake_communicate

    cfg = {
        "model_dir": str(models),
        "engine_path": str(exe),
        "args": ["serve", "irodori-tts-v5-pdd4"],
    }

    with patch("src.services.voice_service.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)) as spawn:
        res = await commit_voice_preview(cfg, session_id=session_id, candidate_id="cand_1", name="gyaru")

    assert res["name"] == "gyaru"
    assert res["path"] == str(out_voice)
    assert res["args"][-2:] == ["--add-voice", f"gyaru={out_voice}"]
    assert not session_dir.exists()
    assert spawn.call_args.args[0:5] == (
        str(exe),
        "voice",
        "irodori-tts-v5-pdd4",
        str(session_dir / "cand_1.wav"),
        str(out_voice),
    )


def test_delete_voice_router_blocks_referenced_voices():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.routers.tts_router import create_tts_router

    server = MagicMock()
    server.config.settings = {
        "tts": {"providers": {"speech_cpp": {"voice": "ai_voice"}}},
        "twitch": {"tts": {"voice": "reader_voice"}},
    }
    app = FastAPI()
    app.include_router(create_tts_router(lambda: server))
    client = TestClient(app)

    with patch("src.routers.tts_router.delete_voice") as mock_del:
        r_ai = client.delete("/tts/voices/ai_voice")
        assert r_ai.status_code == 409
        r_ai_ws = client.delete("/tts/voices/%20ai_voice%20")
        assert r_ai_ws.status_code == 409
        r_tw = client.delete("/tts/voices/reader_voice")
        assert r_tw.status_code == 409
        mock_del.assert_not_called()

    with patch("src.routers.tts_router.delete_voice", return_value=True) as mock_del:
        r_ok = client.delete("/tts/voices/unused_voice")
        assert r_ok.status_code == 200
        mock_del.assert_called_once()


def test_speech_router_serializes_concurrent_starts():
    import asyncio
    from src.routers import speech_router

    assert isinstance(speech_router._SPEECH_START_LOCK, asyncio.Lock)


def test_voice_test_endpoint_returns_base64_and_validates():
    import base64
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.routers.tts_router import create_tts_router

    server = MagicMock()
    server.config.settings = {
        "tts": {"provider": "speech_cpp", "providers": {"speech_cpp": {"voice": "parcera"}}},
    }
    app = FastAPI()
    app.include_router(create_tts_router(lambda: server))
    client = TestClient(app)

    assert client.post("/tts/voices/test", json={"voice": ""}).status_code == 400
    assert client.post("/tts/voices/test", json={"voice": "none"}).status_code == 400
    assert client.post("/tts/voices/test", json={"voice": "parcera", "text": "   "}).status_code == 400

    with patch("src.routers.tts_router._synthesize_speech_cpp_wav", AsyncMock(return_value=b"RIFFwav")):
        res = client.post("/tts/voices/test", json={"voice": "parcera", "text": "テスト", "speed": 1.1})
        assert res.status_code == 200
        assert base64.b64decode(res.json()["audio_base64"]) == b"RIFFwav"


def test_ai_speech_endpoint_broadcasts_with_coordinator_and_releases():
    import io
    import wave
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.core.playback_coordinator import PlaybackCoordinator
    from src.routers.tts_router import create_tts_router

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(b"\x00\x00" * 2400)
    wav_bytes = buf.getvalue()

    server = MagicMock()
    server.config.settings = {
        "tts": {
            "provider": "speech_cpp",
            "settings": {"speedScale": 1.2},
            "providers": {"speech_cpp": {"voice": "parcera"}},
        }
    }
    coord = PlaybackCoordinator(safety_margin_sec=0.5)
    server.playback_coordinator = coord
    server.get_ai_playback_clients.return_value = [("parcera-session", AsyncMock())]

    broadcasts = []

    async def fake_broadcast(payload):
        broadcasts.append(payload)
        if payload.get("type") == "final":
            coord.notify_done(payload["utterance_id"], "parcera-session")

    server._broadcast_json = fake_broadcast

    app = FastAPI()
    app.include_router(create_tts_router(lambda: server))
    client = TestClient(app)

    assert client.post("/tts/test-ai-speech", json={"text": "  "}).status_code == 400

    with patch("src.routers.tts_router._synthesize_speech_cpp_wav", AsyncMock(return_value=wav_bytes)):
        res = client.post("/tts/test-ai-speech", json={"text": "こんにちはテスト"})
        assert res.status_code == 200
        body = res.json()
        assert body["success"] is True
        assert body["text"] == "こんにちはテスト"
        uid = body["utterance_id"]

    assert [b["type"] for b in broadcasts] == ["start", "chunk", "final"]
    assert all(b["utterance_id"] == uid for b in broadcasts)
    assert coord.queue_size == 0
