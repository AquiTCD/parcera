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
