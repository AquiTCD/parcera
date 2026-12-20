import pytest
from unittest.mock import MagicMock, patch
from src.core.factory import ParceraComponentFactory

def test_build_stt_faster_whisper_default():
    config = MagicMock()
    config.verbose = False
    settings = {
        "response_sensitivity": "medium",
        "stt": {
            "provider": "faster_whisper",
            "providers": {
                "faster_whisper": {"device": "cpu", "compute_type": "int8"}
            }
        },
        "avatars": {"force_keywords": ["test"], "ignore_sentences": []}
    }
    config.get.side_effect = lambda k, d=None: settings.get(k, d)

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.is_installed", return_value=True):
        with patch("core.stt.KotobaWhisperRecognizer") as mock_recognizer:
            factory.build_stt()
            _, kwargs = mock_recognizer.call_args
            assert kwargs["device"] == "cpu"
            assert kwargs["compute_type"] == "int8"

def test_build_stt_mps_safety_check():
    config = MagicMock()
    config.verbose = False
    settings = {
        "response_sensitivity": "medium",
        "stt": {
            "provider": "faster_whisper",
            "providers": {
                "faster_whisper": {"device": "mps", "compute_type": "int8"}
            }
        },
        "avatars": {"force_keywords": ["test"], "ignore_sentences": []}
    }
    config.get.side_effect = lambda k, d=None: settings.get(k, d)

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.is_installed", return_value=True):
        with patch("core.stt.KotobaWhisperRecognizer") as mock_recognizer:
            factory.build_stt()
            _, kwargs = mock_recognizer.call_args
            assert kwargs["device"] == "cpu"
            assert kwargs["compute_type"] == "int8"

def test_build_stt_mps_fallback():
    config = MagicMock()
    config.verbose = False
    settings = {
        "response_sensitivity": "medium",
        "stt": {
            "provider": "faster_whisper",
            "providers": {
                "faster_whisper": {"device": "mps", "compute_type": "float16"}
            }
        },
        "avatars": {"force_keywords": ["test"], "ignore_sentences": []}
    }
    config.get.side_effect = lambda k, d=None: settings.get(k, d)

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.is_installed", return_value=True):
        with patch("core.stt.KotobaWhisperRecognizer") as mock_recognizer:
            # First call fails, should NOT retry now because we already forced CPU in build_stt
            mock_recognizer.side_effect = Exception("Model Error")
            factory.build_stt()
            assert mock_recognizer.call_count == 1

def test_build_llm_gemini():
    config = MagicMock()
    config.get.return_value = {"provider": "gemini", "providers": {"gemini": {"api_key": "fake-key"}}}
    config.full_system_prompt = "system"
    config.profile_mode = False
    config.verbose = False

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.SQLiteContextManager"):
        with patch("src.core.factory.FixedGeminiService") as MockGemini:
            factory.build_llm()
            MockGemini.assert_called_once()

def test_build_llm_openai():
    config = MagicMock()
    config.get.return_value = {"provider": "openai", "providers": {"openai": {"api_key": "fake-key"}}}
    config.full_system_prompt = "system"
    config.profile_mode = True

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.SQLiteContextManager"):
        with patch("src.core.factory.ChatGPTService") as MockGPT:
            with patch("src.core.factory.ParceraLLMWrapper") as MockWrapper:
                factory.build_llm()
                MockGPT.assert_called_once()
                MockWrapper.assert_called_once()

def test_build_stt_moonshine():
    config = MagicMock()
    settings = {
        "stt": {
            "provider": "moonshine",
            "providers": {
                "moonshine": {"model": "base-ja", "flags": 3}
            }
        },
        "avatars": {"force_keywords": [], "ignore_sentences": []}
    }
    config.get.side_effect = lambda k, d=None: settings.get(k, d)

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.is_installed", return_value=True):
        with patch("core.stt.MoonshineRecognizer") as MockMoon:
            factory.build_stt()
            _, kwargs = MockMoon.call_args
            assert kwargs["model_name"] == "base-ja"
            assert kwargs["flags"] == 3

def test_build_stt_google():
    config = MagicMock()
    config.get.side_effect = lambda k, d=None: {"provider": "google", "providers": {"google": {"api_key": "k"}}} if k == "stt" else d

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.GoogleSpeechRecognizer") as MockGoogle:
        factory.build_stt()
        MockGoogle.assert_called_once()

def test_build_tts_voicevox():
    config = MagicMock()
    config.get.return_value = {"provider": "voicevox", "providers": {"voicevox": {"api_url": "http://127.0.0.1:50021"}}}

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.FineTunedVoicevoxTTS") as MockVV:
        factory.build_tts()
        MockVV.assert_called_once()


def test_build_tts_speech_cpp():
    config = MagicMock()
    config.verbose = False
    config.get.return_value = {
        "provider": "speech_cpp",
        "settings": {"speedScale": 1.2},
        "providers": {
            "speech_cpp": {
                "api_url": "http://127.0.0.1:18080",
                "model": "Irodori-TTS-v5-Small-PDD-4step",
                "voice": "none",
                "codec_decoder": "w768-48k",
                "voice_caption": "落ち着いた女性",
            }
        },
    }

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.OpenAICompatibleTTS") as MockOAI:
        factory.build_tts()
        MockOAI.assert_called_once_with(
            base_url="http://127.0.0.1:18080",
            model="Irodori-TTS-v5-Small-PDD-4step",
            voice="none",
            response_format="wav",
            api_key="",
            speed=1.2,
            instructions=None,
            voice_caption="落ち着いた女性",
            codec_decoder="w768-48k",
            seed=None,
            continue_speech=False,
            continuation_gap_sec=3.5,
            timeout=30.0,
            debug=False,
        )

def test_build_stt_faster_whisper_falls_back_when_not_installed():
    config = MagicMock()
    config.verbose = False
    settings = {
        "response_sensitivity": "medium",
        "stt": {
            "provider": "faster_whisper",
            "providers": {"faster_whisper": {"device": "cpu", "compute_type": "int8"}}
        },
    }
    config.get.side_effect = lambda k, d=None: settings.get(k, d)

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.is_installed", return_value=False):
        from core.stt import NoOpRecognizer
        from core.wrappers import ParceraSTTWrapper
        result = factory.build_stt()
        assert isinstance(result.wrapped, NoOpRecognizer)


def test_build_stt_moonshine_falls_back_when_not_installed():
    config = MagicMock()
    settings = {
        "stt": {
            "provider": "moonshine",
            "providers": {"moonshine": {"model": "base-ja", "flags": 0}}
        },
    }
    config.get.side_effect = lambda k, d=None: settings.get(k, d)

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.is_installed", return_value=False):
        from core.stt import NoOpRecognizer
        result = factory.build_stt()
        assert isinstance(result.wrapped, NoOpRecognizer)


def test_build_vad():
    config = MagicMock()
    config.get.return_value = {"volume_db_threshold": -30.0}
    config.verbose = False

    factory = ParceraComponentFactory(config)
    with patch("src.core.factory.StandardSpeechDetector") as MockVAD:
        factory.build_vad()
        MockVAD.assert_called_once()
        _, kwargs = MockVAD.call_args
        assert kwargs["volume_db_threshold"] == -30.0
