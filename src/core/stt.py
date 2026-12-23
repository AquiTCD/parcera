import io
import re
import wave
import asyncio
import logging
from typing import List, Optional
import httpx
from aiavatar.sts.stt import SpeechRecognizer
from aiavatar.sts.stt.base import SpeechRecognitionResult

_JP = r'぀-ゟ゠-ヿ一-鿿'
# Spaces between Japanese chars — lookbehind/lookahead so entire run collapses in one pass
_RE_JP_JP = re.compile(rf'(?<=[{_JP}])\s+(?=[{_JP}])')
_RE_JP_LATIN = re.compile(rf'(?<=[{_JP}])\s+(?=[a-zA-Z0-9])')
_RE_LATIN_JP = re.compile(rf'(?<=[a-zA-Z0-9])\s+(?=[{_JP}])')
# Single Latin chars separated by spaces (e.g. "L L M" → "LL M")
_RE_SINGLE_LATIN = re.compile(r'(^|\s)([a-zA-Z0-9])\s+([a-zA-Z0-9])(\s|$)')

logger = logging.getLogger(__name__)


def clean_japanese_spaces(text: str) -> str:
    """Remove spurious spaces inserted inside Japanese text by STT engines."""
    if not text:
        return text
    text = _RE_JP_JP.sub('', text)
    text = _RE_JP_LATIN.sub('', text)
    text = _RE_LATIN_JP.sub('', text)
    while _RE_SINGLE_LATIN.search(text):
        text = _RE_SINGLE_LATIN.sub(r'\1\2\3\4', text)
    return text.strip()


def pcm_int16_to_wav_bytes(data: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap raw 16-bit mono little-endian PCM bytes into an in-memory WAV buffer."""
    if not data:
        return b""
    # Drop trailing orphan byte if input length is odd so int16 framing stays valid.
    if len(data) % 2 != 0:
        data = data[:-1]
    if not data:
        return b""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(data)
    return buf.getvalue()


class SpeechCppRecognizer(SpeechRecognizer):
    """HTTP client STT recognizer for a dedicated speech.cpp server (e.g. Haas-ja-v1.5).

    Inherits directly from SpeechRecognizer so connection/HTTP/timeout exceptions
    propagate to ParceraSTTWrapper for cooldown-based fallback instead of being
    swallowed as empty transcripts.
    """

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:18081",
        model: str = "Haas-ja-v1.5",
        language: str = "ja",
        transcript_mode: Optional[str] = "intended",
        keywords: Optional[List[str]] = None,
        sample_rate: int = 16000,
        connect_timeout: float = 2.0,
        read_timeout: float = 6.0,
        on_recognized_callback=None,
        debug: bool = False,
    ):
        super().__init__(debug=debug)
        self.api_url = api_url.rstrip("/")
        self.model = model
        self.language = language
        self.transcript_mode = transcript_mode
        self.keywords = [k.strip() for k in (keywords or []) if k and k.strip()]
        self.sample_rate = sample_rate
        self.on_recognized_callback = on_recognized_callback
        timeout = httpx.Timeout(
            connect=float(connect_timeout),
            read=float(read_timeout),
            write=5.0,
            pool=2.0,
        )
        self._client = httpx.AsyncClient(timeout=timeout)
        self._transcribe_lock = asyncio.Lock()

    async def recognize(self, session_id: str, data: bytes) -> SpeechRecognitionResult:
        text = await self.transcribe(data, session_id)
        if text:
            logger.info(f"STT (SpeechCppRecognizer): Recognized {len(text)} chars")
        return SpeechRecognitionResult(text=text)

    async def transcribe(self, data: bytes, session_id: Optional[str] = None) -> str:
        wav_bytes = pcm_int16_to_wav_bytes(data, sample_rate=self.sample_rate)
        if not wav_bytes:
            return ""

        form: dict = {"model": self.model}
        if self.language:
            form["language"] = self.language
        if self.transcript_mode:
            form["transcript_mode"] = self.transcript_mode
        if self.keywords:
            form["keywords[]"] = self.keywords
        # Never send 'voice' to /v1/audio/transcriptions so TTS voice presets cannot leak into STT.

        async with self._transcribe_lock:
            response = await self._client.post(
                f"{self.api_url}/v1/audio/transcriptions",
                data=form,
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            )
            response.raise_for_status()
            payload = response.json()

        raw_text = str(payload.get("text", "") or "")
        return clean_japanese_spaces(raw_text) if raw_text else ""

    async def close(self) -> None:
        await self._client.aclose()
