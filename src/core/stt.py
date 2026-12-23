import os
import io
import re
import wave
import asyncio
import numpy as np
import logging
import abc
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

class LocalSpeechRecognizer(SpeechRecognizer, abc.ABC):
    """Base class for local STT providers handling locking, audio conversion, and Japanese text cleaning."""
    def __init__(self, debug=False):
        super().__init__(debug=debug)
        self._transcribe_lock = asyncio.Lock()

    async def recognize(self, session_id: str, data: bytes) -> SpeechRecognitionResult:
        logger.info(f"STT ({self.__class__.__name__}): Starting recognition for session {session_id} (data length: {len(data)} bytes)")
        text = ""
        try:
            text = await self.transcribe(data, session_id)
        except Exception as e:
            logger.error(f"STT ({self.__class__.__name__}): Transcription error: {e}")
            return SpeechRecognitionResult(text="")

        if text:
            # No transcript here: the caller logs it once it knows the mic was not muted.
            logger.info(f"STT ({self.__class__.__name__}): Recognized {len(text)} chars")
            return SpeechRecognitionResult(text=text)
        else:
            return SpeechRecognitionResult(text="")

    async def transcribe(self, data: bytes, session_id: Optional[str] = None) -> str:
        audio_int16 = np.frombuffer(data, dtype=np.int16)
        audio_float32 = audio_int16.astype(np.float32) / 32768.0

        duration = len(audio_float32) / 16000
        logger.debug(f"STT ({self.__class__.__name__}): Transcribing {duration:.2f}s of audio")

        async with self._transcribe_lock:
            loop = asyncio.get_running_loop()
            text = await loop.run_in_executor(None, self._do_transcribe, audio_float32)

        # Post-processing: clean spaces that Moonshine/Whisper insert inside Japanese text
        if text:
            text = clean_japanese_spaces(text)

        return text

    @abc.abstractmethod
    def _do_transcribe(self, audio_float32) -> str:
        """Process audio numpy array and return transcribed text string."""
        pass


class NoOpRecognizer(SpeechRecognizer):
    """Placeholder STT that silently ignores all input. Used when the model is not yet downloaded."""

    def __init__(self, debug=False):
        super().__init__(debug=debug)
        self.on_recognized_callback = None
        logger.info("STT: NoOpRecognizer active. Download the model from Settings to enable speech recognition.")

    async def recognize(self, session_id: str, data: bytes) -> SpeechRecognitionResult:
        return SpeechRecognitionResult(text="")

    async def transcribe(self, data: bytes, session_id: Optional[str] = None) -> str:
        return ""


class KotobaWhisperRecognizer(LocalSpeechRecognizer):
    def __init__(
        self,
        model_name="longisland3/kotoba-whisper-v2.2-faster",
        device="auto",
        compute_type="default",
        initial_prompt=None,
        whisper_vad_filter=False,
        on_recognized_callback=None,
        download_root=None,
        debug=False
    ):
        super().__init__(debug=debug)
        from faster_whisper import WhisperModel  # lazy: only loaded when faster_whisper is selected
        self.on_recognized_callback = on_recognized_callback
        self.model_name = model_name
        self.whisper_vad_filter = whisper_vad_filter
        self.download_root = download_root
        logger.info(f"Loading Faster-Whisper model: {model_name} on {device}... (VAD Filter: {self.whisper_vad_filter})")
        self.model = WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
            download_root=self.download_root,
            local_files_only=True
        )
        self.initial_prompt = initial_prompt or ""
        logger.info(f"Initialized STT with prompt: {self.initial_prompt}")

    def _do_transcribe(self, audio_float32):
        segments_iter, info = self.model.transcribe(
            audio_float32,
            language="ja",
            initial_prompt=self.initial_prompt if self.initial_prompt else None,
            beam_size=5,
            vad_filter=self.whisper_vad_filter,
            temperature=0.0,
        )
        return "".join([s.text for s in segments_iter]).strip()


class MoonshineRecognizer(LocalSpeechRecognizer):
    def __init__(
        self,
        model_name="base-ja",
        flags=0,
        response_filter=None,
        on_recognized_callback=None,
        debug=False
    ):
        super().__init__(debug=debug)
        import moonshine_voice                                  # lazy: only loaded when moonshine is selected
        from moonshine_voice.moonshine_api import ModelArch    # lazy
        self.on_recognized_callback = on_recognized_callback
        self.model_name = model_name

        arch = ModelArch.TINY
        if "base" in model_name.lower():
            arch = ModelArch.BASE

        logger.info(f"Loading Moonshine model: {arch.name}...")

        model_path, model_arch = moonshine_voice.get_model_for_language("ja", wanted_model_arch=arch)

        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Moonshine model not found at {model_path}. Download it in Settings.")

        self.transcriber = moonshine_voice.Transcriber(model_path, model_arch)
        self.flags = flags

    def _do_transcribe(self, audio_float32):
        transcript = self.transcriber.transcribe_without_streaming(audio_float32, flags=self.flags)
        return "".join([l.text for l in transcript.lines])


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
