import io
import wave
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from core.engine import build_stt_engine_manager
from core.factory import ParceraComponentFactory
from core.stt import SpeechCppRecognizer, pcm_int16_to_wav_bytes
from core.wrappers import _is_fallback_trigger


def test_pcm_int16_to_wav_bytes_valid_empty_and_odd():
    assert pcm_int16_to_wav_bytes(b"") == b""
    assert pcm_int16_to_wav_bytes(b"\x01") == b""

    raw = b"\x00\x00\x01\x00\x02\x00\xff"  # odd length (7 bytes -> 6 bytes)
    wav_bytes = pcm_int16_to_wav_bytes(raw, sample_rate=16000)
    assert wav_bytes.startswith(b"RIFF")
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        assert wf.readframes(10) == raw[:-1]


@pytest.mark.asyncio
async def test_speech_cpp_recognizer_payload_omits_voice_and_cleans_spaces():
    rec = SpeechCppRecognizer(
        api_url="http://127.0.0.1:18081/",
        model="Haas-ja-v1.5",
        language="ja",
        transcript_mode="intended",
        keywords=["パルセラ", " "],
    )
    captured = {}

    async def fake_post(url, data=None, files=None):
        captured["url"] = url
        captured["data"] = data
        captured["files"] = files
        req = httpx.Request("POST", url)
        return httpx.Response(200, json={"text": "ねえ パルセラ ありがとう"}, request=req)

    rec._client.post = AsyncMock(side_effect=fake_post)
    try:
        res = await rec.recognize("sess-1", b"\x00\x00" * 160)
    finally:
        await rec.close()

    assert res.text == "ねえパルセラありがとう"
    assert captured["url"] == "http://127.0.0.1:18081/v1/audio/transcriptions"
    assert captured["data"]["model"] == "Haas-ja-v1.5"
    assert captured["data"]["language"] == "ja"
    assert captured["data"]["transcript_mode"] == "intended"
    assert captured["data"]["keywords[]"] == ["パルセラ"]
    assert "voice" not in captured["data"]
    assert captured["files"]["file"][0] == "audio.wav"


@pytest.mark.asyncio
async def test_speech_cpp_recognizer_propagates_errors_for_fallback():
    rec = SpeechCppRecognizer(api_url="http://127.0.0.1:18081")
    req = httpx.Request("POST", "http://127.0.0.1:18081/v1/audio/transcriptions")
    rec._client.post = AsyncMock(side_effect=httpx.ConnectError("refused", request=req))
    try:
        with pytest.raises(httpx.ConnectError):
            await rec.recognize("sess-1", b"\x00\x00" * 160)
    finally:
        await rec.close()


@pytest.mark.asyncio
async def test_speech_cpp_recognizer_propagates_http_500():
    rec = SpeechCppRecognizer(api_url="http://127.0.0.1:18081")
    req = httpx.Request("POST", "http://127.0.0.1:18081/v1/audio/transcriptions")
    rec._client.post = AsyncMock(return_value=httpx.Response(500, text="boom", request=req))
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await rec.recognize("sess-1", b"\x00\x00" * 160)
    finally:
        await rec.close()


def test_is_fallback_trigger_handles_httpx_local_failures():
    req = httpx.Request("POST", "http://127.0.0.1:18081/v1/audio/transcriptions")
    assert _is_fallback_trigger(httpx.ConnectError("connection refused", request=req)) is True
    assert _is_fallback_trigger(httpx.ConnectTimeout("timeout", request=req)) is True
    for code in (429, 500, 502, 503):
        resp = httpx.Response(code, request=req)
        assert _is_fallback_trigger(httpx.HTTPStatusError("err", request=req, response=resp)) is True
    resp_400 = httpx.Response(400, request=req)
    assert _is_fallback_trigger(httpx.HTTPStatusError("bad req", request=req, response=resp_400)) is False


def test_build_stt_engine_manager_uses_separate_port_without_add_voice():
    mgr = build_stt_engine_manager(
        "speech_cpp",
        {
            "engine_path": "/tmp/speech",
            "model_dir": "/tmp/models",
            "api_url": "http://127.0.0.1:18081",
            "model_spec": "haas-ja-v1.5",
        },
    )
    assert mgr is not None
    assert mgr.api_url == "http://127.0.0.1:18081"
    assert mgr.health_path == "/health"
    assert "--add-voice" not in mgr.args
    assert "haas-ja-v1.5" in mgr.args
    assert mgr.env == {"SPEECH_MODEL_DIR": "/tmp/models"}
    assert build_stt_engine_manager("moonshine", {"engine_path": "/tmp/speech"}) is None


def test_factory_does_not_auto_merge_specific_keywords():
    cfg = MagicMock()
    cfg.verbose = False
    cfg.get.side_effect = lambda key, default=None: {
        "app": {"ai_audio_sample_rate": 16000},
    }.get(key, default)
    factory = ParceraComponentFactory(cfg)
    rec = factory._build_stt_recognizer(
        "speech_cpp",
        {
            "speech_cpp": {
                "api_url": "http://127.0.0.1:18081",
                "model": "Haas-ja-v1.5",
                "keywords": ["パルセラ"],
                "transcript_mode": "intended",
            }
        },
    )
    assert isinstance(rec, SpeechCppRecognizer)
    assert rec.keywords == ["パルセラ"]
