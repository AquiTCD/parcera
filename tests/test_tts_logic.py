import pytest
import httpx
from unittest.mock import AsyncMock, MagicMock, patch
from src.core.tts import FineTunedVoicevoxTTS, OpenAICompatibleTTS

@pytest.fixture
def tts():
    return FineTunedVoicevoxTTS(
        base_url="http://localhost:50021",
        speaker_id=3,
        settings={"speedScale": 1.1, "pitchScale": 0.05}
    )

@pytest.mark.anyio
async def test_tts_synthesize_success(tts):
    mock_response_query = MagicMock()
    mock_response_query.status_code = 200
    mock_response_query.json.return_value = {"speedScale": 1.0, "pitchScale": 0.0}

    mock_response_synth = MagicMock()
    mock_response_synth.status_code = 200
    mock_response_synth.content = b"fake_audio_data"

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post.side_effect = [mock_response_query, mock_response_synth]
    mock_client.is_closed = False

    with patch.object(tts, "_get_client", return_value=mock_client):
        result = await tts.synthesize("こんにちは")

        assert result == b"fake_audio_data"
        assert mock_client.post.call_count == 2

        # Check if settings were applied to second post (synthesis)
        _, kwargs = mock_client.post.call_args_list[1]
        sent_json = kwargs["json"]
        assert sent_json["speedScale"] == 1.1
        assert sent_json["pitchScale"] == 0.05

@pytest.mark.anyio
async def test_tts_synthesize_retry_logic(tts):
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    # Fail 2 times with ConnectError, then success
    mock_client.post.side_effect = [
        httpx.ConnectError("Failed"),
        httpx.ConnectError("Failed"),
        MagicMock(status_code=200, json=lambda: {}), # query success
        MagicMock(status_code=200, content=b"audio") # synth success
    ]
    mock_client.is_closed = False

    with patch.object(tts, "_get_client", return_value=mock_client):
        with patch("asyncio.sleep", return_value=None): # Speed up test
            result = await tts.synthesize("こんにちは")
            assert result == b"audio"
            # 2 fails + 2 success calls = 4 calls total
            assert mock_client.post.call_count == 4

@pytest.mark.anyio
async def test_tts_synthesize_ultimate_failure(tts):
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    # Always fail
    mock_client.post.side_effect = httpx.ConnectError("Down")
    mock_client.is_closed = False

    with patch.object(tts, "_get_client", return_value=mock_client):
        with patch("asyncio.sleep", return_value=None):
            result = await tts.synthesize("こんにちは")
            assert result == b""
            # Attempts: 1(fail), sleep, 2(fail), sleep, 3(fail) -> Done
            assert mock_client.post.call_count == 3

@pytest.mark.anyio
async def test_tts_synthesize_empty_text(tts):
    # Empty text should return b"" directly
    result = await tts.synthesize("")
    assert result == b""

@pytest.mark.anyio
async def test_tts_synthesize_skips_none_settings():
    tts = FineTunedVoicevoxTTS(
        base_url="http://localhost",
        speaker_id=1,
        settings={"speedScale": 1.5, "pitchScale": None}
    )
    
    mock_post_response = MagicMock()
    mock_post_response.status_code = 200
    mock_post_response.json.return_value = {"speedScale": 1.0, "pitchScale": 0.0}
    mock_post_response.content = b"audio"
    
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post.return_value = mock_post_response
    mock_client.is_closed = False
    
    with patch.object(tts, "_get_client", return_value=mock_client):
        result = await tts.synthesize("Hello")
        assert result == b"audio"
        
        # Verify pitchScale was ignored since it was None
        _, kwargs = mock_client.post.call_args_list[1]
        sent_json = kwargs["json"]
        assert sent_json["speedScale"] == 1.5
        assert "pitchScale" not in sent_json or sent_json["pitchScale"] == 0.0 # because it gets default assigned from audio_query, NOT overwritten to None

@pytest.mark.anyio
async def test_tts_close(tts):
    # Testing close with None client
    await tts.close() 

    # Testing close with active client
    mock_client = AsyncMock()
    mock_client.is_closed = False
    tts._client = mock_client
    await tts.close()
    mock_client.aclose.assert_called_once()
    
@pytest.mark.anyio
async def test_tts_unexpected_error(tts):
    # A generic Exception should be caught and break retry immediately
    mock_client = AsyncMock()
    mock_client.post.side_effect = ValueError("Unknown Error")
    mock_client.is_closed = False
    
    with patch.object(tts, "_get_client", return_value=mock_client):
        result = await tts.synthesize("こんにちは")
        assert result == b""
        assert mock_client.post.call_count == 1


@pytest.mark.anyio
async def test_openai_tts_synthesize_success():
    tts = OpenAICompatibleTTS(
        base_url="http://127.0.0.1:18080/",
        model="Irodori-TTS-v5-Small-PDD-4step",
        voice="none",
        codec_decoder="w768-48k",
        voice_caption="落ち着いた女性",
        speed=1.1,
    )
    mock_res = MagicMock()
    mock_res.status_code = 200
    mock_res.content = b"RIFFfakewav"
    mock_res.raise_for_status = MagicMock()

    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    tts.http_client.post.return_value = mock_res

    result = await tts.synthesize("こんにちは")
    assert result == b"RIFFfakewav"

    args, kwargs = tts.http_client.post.call_args
    assert args[0] == "http://127.0.0.1:18080/v1/audio/speech"
    assert kwargs["json"] == {
        "model": "Irodori-TTS-v5-Small-PDD-4step",
        "input": "こんにちは",
        "voice": "none",
        "response_format": "wav",
        "speed": 1.1,
        "voice_caption": "落ち着いた女性",
        "codec_decoder": "w768-48k",
    }
    assert "Authorization" not in kwargs["headers"]


@pytest.mark.anyio
async def test_openai_tts_skips_whitespace_and_omits_empty_optionals():
    tts = OpenAICompatibleTTS(base_url="http://127.0.0.1:18080", api_key="secret")
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)

    assert await tts.synthesize("   \n\t ") == b""
    assert tts.http_client.post.call_count == 0

    mock_res = MagicMock(content=b"wav", raise_for_status=MagicMock())
    tts.http_client.post.return_value = mock_res
    assert await tts.synthesize("テスト") == b"wav"

    _, kwargs = tts.http_client.post.call_args
    assert kwargs["headers"]["Authorization"] == "Bearer secret"
    assert "instructions" not in kwargs["json"]
    assert "voice_caption" not in kwargs["json"]
    assert "codec_decoder" not in kwargs["json"]
    assert "speed" not in kwargs["json"]


@pytest.mark.anyio
async def test_openai_tts_does_not_retry_read_timeout():
    tts = OpenAICompatibleTTS(base_url="http://127.0.0.1:18080")
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    tts.http_client.post.side_effect = httpx.ReadTimeout("timeout")

    with patch("asyncio.sleep", return_value=None):
        result = await tts.synthesize("こんにちは")

    assert result == b""
    assert tts.http_client.post.call_count == 1


@pytest.mark.anyio
async def test_openai_tts_retries_connect_error():
    tts = OpenAICompatibleTTS(base_url="http://127.0.0.1:18080")
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    mock_ok = MagicMock(content=b"ok_wav", raise_for_status=MagicMock())
    tts.http_client.post.side_effect = [
        httpx.ConnectError("down"),
        mock_ok,
    ]

    with patch("asyncio.sleep", return_value=None):
        result = await tts.synthesize("こんにちは")

    assert result == b"ok_wav"
    assert tts.http_client.post.call_count == 2


@pytest.mark.anyio
async def test_openai_tts_raises_for_http_status_without_retry():
    tts = OpenAICompatibleTTS(base_url="http://127.0.0.1:18080")
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    req = httpx.Request("POST", "http://127.0.0.1:18080/v1/audio/speech")
    res = httpx.Response(404, request=req)
    mock_res = MagicMock()
    mock_res.raise_for_status.side_effect = httpx.HTTPStatusError("404", request=req, response=res)
    tts.http_client.post.return_value = mock_res

    assert await tts.synthesize("こんにちは") == b""
    assert tts.http_client.post.call_count == 1


@pytest.mark.anyio
async def test_openai_tts_seed_and_continuation_chaining():
    import base64
    tts = OpenAICompatibleTTS(
        base_url="http://127.0.0.1:18080",
        seed=42,
        continue_speech=True,
        continuation_gap_sec=3.5,
    )
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    tts.http_client.post.side_effect = [
        MagicMock(content=b"wav_dot", raise_for_status=MagicMock()),
        MagicMock(content=b"wav_chunk_1", raise_for_status=MagicMock()),
        MagicMock(content=b"wav_chunk_2", raise_for_status=MagicMock()),
    ]

    # Warmup punctuation should not seed continuation state
    assert await tts.synthesize("。") == b"wav_dot"
    assert await tts.synthesize("おはよう！") == b"wav_chunk_1"
    first_payload = tts.http_client.post.call_args_list[1].kwargs["json"]
    assert first_payload["seed"] == 42
    assert "original_audio" not in first_payload

    # Second consecutive chunk should continue from chunk 1
    assert await tts.synthesize("今日もいい天気だね。") == b"wav_chunk_2"
    second_payload = tts.http_client.post.call_args_list[2].kwargs["json"]
    assert second_payload["original_audio"] == base64.b64encode(b"wav_chunk_1").decode("ascii")
    assert second_payload["original_text"] == "おはよう！"


@pytest.mark.anyio
async def test_openai_tts_continuation_resets_after_gap():
    tts = OpenAICompatibleTTS(
        base_url="http://127.0.0.1:18080",
        continue_speech=True,
        continuation_gap_sec=1.0,
    )
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    tts.http_client.post.side_effect = [
        MagicMock(content=b"wav_1", raise_for_status=MagicMock()),
        MagicMock(content=b"wav_2", raise_for_status=MagicMock()),
    ]

    with patch("src.core.tts.time.monotonic", side_effect=[10.0, 12.5, 12.6]):
        await tts.synthesize("前の発話")
        await tts.synthesize("新しい発話")

    second_payload = tts.http_client.post.call_args_list[1].kwargs["json"]
    assert "original_audio" not in second_payload
    assert "original_text" not in second_payload


@pytest.mark.anyio
async def test_openai_tts_drops_continuation_on_http_error():
    tts = OpenAICompatibleTTS(
        base_url="http://127.0.0.1:18080",
        continue_speech=True,
    )
    tts.http_client = AsyncMock(spec=httpx.AsyncClient)
    req = httpx.Request("POST", "http://127.0.0.1:18080/v1/audio/speech")
    res = httpx.Response(400, request=req)
    bad_res = MagicMock()
    bad_res.raise_for_status.side_effect = httpx.HTTPStatusError("400", request=req, response=res)
    tts.http_client.post.side_effect = [
        MagicMock(content=b"wav_1", raise_for_status=MagicMock()),
        bad_res,
    ]

    assert await tts.synthesize("チャンク1") == b"wav_1"
    assert await tts.synthesize("チャンク2") == b""
    assert tts._last_audio_b64 is None
    assert tts._last_text is None
