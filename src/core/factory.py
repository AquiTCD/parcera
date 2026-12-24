import os
import logging
from aiavatar.sts.vad.standard import StandardSpeechDetector
from aiavatar.sts.llm.chatgpt import ChatGPTService # Fixed import
from aiavatar.sts.llm.context_manager import SQLiteContextManager
from aiavatar.sts.stt.google import GoogleSpeechRecognizer
from aiavatar.sts.stt.azure import AzureSpeechRecognizer
from aiavatar.sts.tts.google import GoogleSpeechSynthesizer # Fixed import
from core.config import ParceraConfig
from core.engine import DEFAULT_TTS_URLS
from core.platform_utils import IS_WINDOWS
from core.tts import FineTunedVoicevoxTTS, OpenAICompatibleTTS
from core.gemini import FixedGeminiService
from core.wrappers import ParceraLLMWrapper, ParceraSTTWrapper
from core.filters import ResponseWeightFilter

logger = logging.getLogger(__name__)

MISSING_API_KEY = "missing-api-key"


class ParceraComponentFactory:
    def __init__(self, config: ParceraConfig):
        self.config = config

    def _build_llm_service(self, provider: str, providers: dict):
        db_path = os.path.join(self.config.app_data_dir, "aiavatar.db")
        context_manager = SQLiteContextManager(db_path=db_path)

        if provider == "gemini":
            gemini_cfg = providers.get("gemini", {})
            api_key = gemini_cfg.get("api_key")
            # The client also reads these, so a key kept in .env must reach it.
            if not api_key and not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
                logger.warning("Gemini API key is missing. Set it in Settings -> Setup.")
                # The client refuses to be built without one, which stopped a fresh
                # install from starting at all. Requests fail until a key is set.
                api_key = MISSING_API_KEY

            return FixedGeminiService(
                gemini_api_key=api_key,
                context_manager=context_manager,
                model=gemini_cfg.get("model", "gemini-2.0-flash"),
                temperature=float(gemini_cfg.get("temperature", 1.0)),
                thinking_level=gemini_cfg.get("thinking_level") or None,
                option_split_threshold=int(gemini_cfg.get("option_split_threshold", 50)),
                system_prompt=self.config.full_system_prompt,
                profile_mode=self.config.profile_mode,
                debug=self.config.verbose
            )
        if provider == "openai":
            openai_cfg = providers.get("openai", {})
            api_key = openai_cfg.get("api_key")
            if not api_key:
                logger.warning("OpenAI API key is missing. Set it in Settings -> Setup.")
                api_key = MISSING_API_KEY

            # NOTE: ChatGPTService arguments differ from ChatGPT
            return ChatGPTService(
                openai_api_key=api_key,
                context_manager=context_manager,
                model=openai_cfg.get("model", "gpt-4o"),
                temperature=float(openai_cfg.get("temperature", 1.0)),
                reasoning_effort=openai_cfg.get("thinking_level") or None,
                system_prompt=self.config.full_system_prompt,
            )
        if provider == "local":
            if IS_WINDOWS:
                raise ValueError("Local LLM (mlx-lm) is not supported on Windows. Use Gemini or OpenAI instead.")
            from core.local_llm import LocalLLMService  # lazy: only when local LLM is selected
            local_cfg = providers.get("local", {})
            model_name = local_cfg.get("model", "mlx-community/gemma-2-9b-it-4bit")
            adapter_path = local_cfg.get("adapter_path")

            return LocalLLMService(
                model=model_name,
                adapter_path=adapter_path,
                context_manager=context_manager,
                system_prompt=self.config.full_system_prompt,
                temperature=float(local_cfg.get("temperature", 0.8)),
                max_tokens=int(local_cfg.get("max_tokens", 150)),
                repetition_penalty=float(local_cfg.get("repetition_penalty", 1.1)),
                repetition_context_size=int(local_cfg.get("repetition_context_size", 20)),
                debug=self.config.verbose
            )

        raise ValueError(f"Unsupported LLM provider: {provider}")

    def build_llm(self):
        llm_cfg = self.config.get("llm", {})
        provider = llm_cfg.get("provider", "gemini")
        providers = llm_cfg.get("providers", {})

        primary_service = self._build_llm_service(provider, providers)

        fallback_cfg = llm_cfg.get("fallback") or {}
        fallback_provider = fallback_cfg.get("provider", "")
        secondary_factory = None
        cooldown_seconds = int(fallback_cfg.get("cooldown_seconds", 10800))
        if fallback_provider:
            fb_providers = fallback_cfg.get("providers", {})
            secondary_factory = lambda: self._build_llm_service(fallback_provider, fb_providers)

        return ParceraLLMWrapper(
            primary_service,
            profile_mode=self.config.profile_mode,
            secondary_factory=secondary_factory,
            cooldown_seconds=cooldown_seconds,
        )

    def _build_stt_recognizer(self, provider: str, providers: dict, on_recognized_callback=None):
        if provider == "speech_cpp":
            from core.stt import SpeechCppRecognizer
            sc_cfg = providers.get("speech_cpp", {})
            raw_keywords = sc_cfg.get("keywords")
            keywords = [str(k) for k in raw_keywords] if isinstance(raw_keywords, list) else []
            sample_rate = int(self.config.get("app", {}).get("ai_audio_sample_rate", 16000))
            return SpeechCppRecognizer(
                api_url=sc_cfg.get("api_url", "http://127.0.0.1:18081"),
                model=sc_cfg.get("model", "Haas-ja-v1.5"),
                language=sc_cfg.get("language", "ja"),
                transcript_mode=sc_cfg.get("transcript_mode") or "intended",
                keywords=keywords,
                sample_rate=sample_rate,
                connect_timeout=float(sc_cfg.get("connect_timeout", 2.0)),
                read_timeout=float(sc_cfg.get("read_timeout", 6.0)),
                on_recognized_callback=on_recognized_callback,
                debug=self.config.verbose,
            )

        if provider == "google":
            google_cfg = providers.get("google", {})
            api_key = google_cfg.get("api_key")
            if not api_key:
                logger.warning("Google STT API key is missing. Set it in Settings -> Setup.")
            return GoogleSpeechRecognizer(
                google_api_key=api_key,
                language=google_cfg.get("language", "ja-JP"),
            )

        if provider == "azure":
            azure_cfg = providers.get("azure", {})
            api_key = azure_cfg.get("api_key")
            region = azure_cfg.get("region")
            if not api_key or not region:
                logger.warning("Azure Speech API key or Region is missing. Set it in Settings -> Setup.")
            return AzureSpeechRecognizer(
                azure_api_key=api_key,
                azure_region=region,
                language=azure_cfg.get("language", "ja-JP")
            )

        raise ValueError(f"Unsupported STT provider: {provider}")

    def build_stt(self, on_recognized_callback=None, is_busy_handler=None, set_busy_handler=None):
        stt_cfg = self.config.get("stt", {})
        provider = stt_cfg.get("provider", "speech_cpp")
        providers = stt_cfg.get("providers", {})

        # Filters setup
        force_keywords = self.config.get("force_keywords", ["パルセラ", "Parcera", "教えて"])
        sensitivity = self.config.get("response_sensitivity", "medium")
        ignore_sentences = stt_cfg.get("ignore_sentences", ["うん", "はい", "ごめん"])
        response_filter = ResponseWeightFilter(
            force_keywords=force_keywords,
            ignore_sentences=ignore_sentences,
            sensitivity=sensitivity,
            presets=self.config.get("sensitivity_presets")
        )

        recognizer_instance = self._build_stt_recognizer(
            provider,
            providers,
            on_recognized_callback=on_recognized_callback,
        )

        fallback_cfg = stt_cfg.get("fallback") or {}
        fallback_provider = fallback_cfg.get("provider", "")
        secondary_factory = None
        cooldown_seconds = int(fallback_cfg.get("cooldown_seconds", 10800))
        if fallback_provider:
            fb_providers = fallback_cfg.get("providers", {})
            secondary_factory = lambda: self._build_stt_recognizer(
                fallback_provider,
                fb_providers,
                on_recognized_callback=on_recognized_callback,
            )

        # Wrap the selected recognizer to provide consistent busy/filter/fallback logic
        return ParceraSTTWrapper(
            recognizer_instance,
            is_busy_handler=is_busy_handler,
            set_busy_handler=set_busy_handler,
            response_filter=response_filter,
            on_recognized_callback=on_recognized_callback,
            secondary_factory=secondary_factory,
            cooldown_seconds=cooldown_seconds,
        )

    def build_tts(self):
        tts_cfg = self.config.get("tts", {})
        provider = tts_cfg.get("provider", "speech_cpp")
        providers = tts_cfg.get("providers", {})

        # Common settings applied to compatible engines (Voicevox-based)
        tts_settings = tts_cfg.get("settings", {})

        if provider in ["voicevox", "aivisspeech"]:
            vv_cfg = providers.get(provider, {})
            base_url = vv_cfg.get("api_url", DEFAULT_TTS_URLS[provider])
            speaker_id = int(vv_cfg.get("speaker_id") or vv_cfg.get("style_id") or 3)

            return FineTunedVoicevoxTTS(
                base_url=base_url,
                speaker_id=speaker_id,
                settings=tts_settings
            )

        elif provider == "speech_cpp":
            sc_cfg = providers.get("speech_cpp", {})
            raw_speed = sc_cfg.get("speed")
            if raw_speed is None:
                raw_speed = tts_settings.get("speedScale")
            speed = float(raw_speed) if raw_speed is not None else None
            raw_seed = sc_cfg.get("seed")
            seed = int(raw_seed) if raw_seed is not None else None
            return OpenAICompatibleTTS(
                base_url=sc_cfg.get("api_url", "http://127.0.0.1:18080"),
                model=sc_cfg.get("model", "Irodori-TTS-v5-Small-PDD-4step"),
                voice=sc_cfg.get("voice", "none"),
                response_format=sc_cfg.get("response_format", "wav"),
                api_key=sc_cfg.get("api_key", ""),
                speed=speed,
                instructions=sc_cfg.get("instructions") or None,
                voice_caption=sc_cfg.get("voice_caption") or None,
                codec_decoder=sc_cfg.get("codec_decoder") or None,
                seed=seed,
                continue_speech=bool(sc_cfg.get("continue_speech", False)),
                continuation_gap_sec=float(sc_cfg.get("continuation_gap_sec", 3.5)),
                timeout=float(sc_cfg.get("timeout", 30.0)),
                debug=self.config.verbose,
            )

        elif provider == "google":
            google_cfg = providers.get("google", {})
            api_key = google_cfg.get("api_key")
            if not api_key:
                 logger.warning("Google TTS API key is missing. Set it in Settings -> Setup.")

            return GoogleSpeechSynthesizer(
                google_api_key=api_key,
                speaker=google_cfg.get("voice", "ja-JP-Neural2-B"),
                default_language=google_cfg.get("language", "ja-JP"),
            )

        else:
             raise ValueError(f"Unsupported TTS provider: {provider}")

    def build_vad(self, volume_db_threshold=None):
        vad_cfg = self.config.get("vad", {})
        threshold = volume_db_threshold if volume_db_threshold is not None else vad_cfg.get("volume_db_threshold", -20.0)

        silence_duration = vad_cfg.get("silence_duration_threshold", 0.4)
        logger.info(f"VAD Config: Threshold={threshold}dB, Silence={silence_duration}s, MaxDur={vad_cfg.get('max_duration', 15.0)}")

        return StandardSpeechDetector(
            volume_db_threshold=threshold,
            silence_duration_threshold=silence_duration,
            max_duration=vad_cfg.get("max_duration", 15.0),
            debug=self.config.verbose
        )
