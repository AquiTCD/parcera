import asyncio
import httpx
import logging
from typing import Optional, Dict, Any
from aiavatar.sts.tts.base import SpeechSynthesizer
from aiavatar.sts.tts.voicevox import VoicevoxSpeechSynthesizer

logger = logging.getLogger(__name__)

class FineTunedVoicevoxTTS(VoicevoxSpeechSynthesizer):
    def __init__(self, base_url: str, speaker_id: int, settings: dict):
        super().__init__(base_url=base_url, speaker=speaker_id)
        self.settings = settings
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient()
        return self._client

    async def close(self):
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    async def synthesize(self, text: str, style_info: Optional[Dict[str, Any]] = None, language: Optional[str] = None) -> bytes:
        if not text:
            return b""

        logger.info(f"TTS: Synthesizing: {text}")

        # Add retry logic for connection issues (e.g. during engine restart)
        for attempt in range(3):
            try:
                client = await self._get_client()

                # 1. Audio Query
                logger.debug(f"TTS: Requesting audio_query for '{text}' (Attempt {attempt+1})...")
                query_res = await client.post(
                    f"{self.base_url}/audio_query",
                    params={"text": text, "speaker": self.speaker},
                    timeout=10.0
                )
                query_res.raise_for_status()
                query_data = query_res.json()

                # 2. Apply Settings (Skip None values to avoid sending explicit nulls to engines that don't support them)
                for key, value in self.settings.items():
                    if value is not None:
                        query_data[key] = value

                # 3. Synthesis
                logger.debug(f"TTS: Requesting synthesis (speaker={self.speaker})...")
                synth_res = await client.post(
                    f"{self.base_url}/synthesis",
                    params={"speaker": self.speaker},
                    json=query_data,
                    timeout=30.0
                )
                synth_res.raise_for_status()
                logger.debug(f"TTS: Synthesis successful ({len(synth_res.content)} bytes).")

                return synth_res.content

            except (httpx.ConnectError, httpx.TimeoutException, httpx.LocalProtocolError) as e:
                if attempt < 2:
                    logger.warning(f"TTS: Connection failed ({e}). Retrying in 1s... ({attempt+1}/3)")
                    await asyncio.sleep(1)
                    continue
                else:
                    logger.error(f"TTS Error after retries: {str(e)}")
                    break
            except Exception as e:
                logger.error(f"TTS Unexpected Error: {str(e)}", exc_info=True)
                break

        return b""


class OpenAICompatibleTTS(SpeechSynthesizer):
    """Thin TTS client for OpenAI-compatible POST /v1/audio/speech servers (e.g. speech.cpp)."""

    def __init__(
        self,
        base_url: str,
        model: str = "Irodori-TTS-v5-Small-PDD-4step",
        voice: str = "none",
        response_format: str = "wav",
        api_key: str = "",
        speed: Optional[float] = None,
        instructions: Optional[str] = None,
        voice_caption: Optional[str] = None,
        codec_decoder: Optional[str] = None,
        timeout: float = 30.0,
        debug: bool = False,
    ):
        super().__init__(timeout=timeout, debug=debug)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.voice = voice
        self.response_format = response_format
        self.api_key = api_key
        self.speed = speed
        self.instructions = instructions
        self.voice_caption = voice_caption
        self.codec_decoder = codec_decoder

    def _build_payload(self, text: str) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "input": text,
            "voice": self.voice,
            "response_format": self.response_format,
        }
        if self.speed is not None:
            payload["speed"] = self.speed
        if self.instructions:
            payload["instructions"] = self.instructions
        if self.voice_caption:
            payload["voice_caption"] = self.voice_caption
        if self.codec_decoder:
            payload["codec_decoder"] = self.codec_decoder
        return payload

    def _build_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def synthesize(
        self,
        text: str,
        style_info: Optional[Dict[str, Any]] = None,
        language: Optional[str] = None,
    ) -> bytes:
        if not text or not text.strip():
            return b""

        url = f"{self.base_url}/v1/audio/speech"
        payload = self._build_payload(text)
        headers = self._build_headers()
        logger.info(f"TTS (OpenAI-compatible): Synthesizing: {text}")

        for attempt in range(3):
            try:
                res = await self.http_client.post(url, json=payload, headers=headers)
                res.raise_for_status()
                return res.content
            except (httpx.ConnectError, httpx.LocalProtocolError) as e:
                if attempt < 2:
                    logger.warning(
                        f"TTS (OpenAI-compatible): Connection failed ({e}). Retrying in 1s... ({attempt+1}/3)"
                    )
                    await asyncio.sleep(1)
                    continue
                logger.error(f"TTS (OpenAI-compatible) Error after retries: {e}")
                break
            except httpx.TimeoutException as e:
                # Do not retry read timeouts: local GPU servers would queue duplicate inference.
                logger.error(f"TTS (OpenAI-compatible) Timeout: {e}")
                break
            except Exception as e:
                logger.error(f"TTS (OpenAI-compatible) Unexpected Error: {e}", exc_info=True)
                break

        return b""
