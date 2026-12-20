import hashlib
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import speech_runtime


def test_default_paths_under_application_support():
    root = speech_runtime.default_speech_dir()
    assert root.parts[-2:] == ("Parcera", "speech")
    assert speech_runtime.default_speech_binary_path() == root / "bin" / "speech"
    assert speech_runtime.default_speech_models_dir() == root / "models"
    assert speech_runtime.default_speech_voices_dir() == root / "voices"


def test_validate_model_spec_accepts_valid_and_rejects_bad():
    assert speech_runtime.validate_model_spec("irodori-tts-v5-pdd4") == "irodori-tts-v5-pdd4"
    assert speech_runtime.validate_model_spec("haas-ja-v1.5:q4_k") == "haas-ja-v1.5:q4_k"
    with pytest.raises(ValueError):
        speech_runtime.validate_model_spec("../etc/passwd")
    with pytest.raises(ValueError):
        speech_runtime.validate_model_spec("bad model; rm -rf /")


def test_parse_sha256sums():
    digest = "a" * 64
    sums = f"{digest}  speech-0.20.0-macos-arm64-metal.zip\n"
    assert speech_runtime.parse_sha256sums(sums, "speech-0.20.0-macos-arm64-metal.zip") == digest
    assert speech_runtime.parse_sha256sums(sums, "other.zip") is None


def test_extract_speech_binary_installs_executable(tmp_path: Path):
    archive = tmp_path / "speech.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("speech-0.20.0/speech", b"#!/bin/sh\necho speech 0.20.0\n")

    dest = tmp_path / "bin" / "speech"
    speech_runtime._extract_speech_binary(archive, dest)
    assert dest.exists()
    assert dest.stat().st_mode & 0o111


def test_find_model_file_matches_nested_files_schema():
    catalog = [
        {
            "name": "irodori-tts-v5-pdd4",
            "task": "synthesis",
            "type": "q8_0",
            "files": [
                {"type": "q8_0", "size": 1759757216, "fetched": True},
                {"type": "q4_k", "size": 1215863200, "fetched": False},
            ],
        }
    ]
    default_hit = speech_runtime._find_model_file(catalog, "irodori-tts-v5-pdd4")
    assert default_hit == {
        "task": "synthesis",
        "type": "q8_0",
        "fetched": True,
        "size_bytes": 1759757216,
    }
    q4_hit = speech_runtime._find_model_file(catalog, "irodori-tts-v5-pdd4:q4_k")
    assert q4_hit == {
        "task": "synthesis",
        "type": "q4_k",
        "fetched": False,
        "size_bytes": 1215863200,
    }


def test_get_speech_status_with_installed_binary_and_model(tmp_path: Path):
    bin_path = tmp_path / "bin" / "speech"
    bin_path.parent.mkdir(parents=True)
    bin_path.write_text("#!/bin/sh\n")
    bin_path.chmod(0o755)
    model_dir = tmp_path / "models"

    mock_catalog = [
        {
            "name": "irodori-tts-v5-pdd4",
            "task": "synthesis",
            "type": "q8_0",
            "files": [{"type": "q8_0", "size": 1759757216, "fetched": True}],
        }
    ]

    with (
        patch.object(speech_runtime, "_verify_binary_runs", return_value="0.20.0"),
        patch.object(speech_runtime, "_read_models_json", return_value=mock_catalog),
    ):
        status = speech_runtime.get_speech_status(
            {"engine_path": str(bin_path), "model_dir": str(model_dir)},
            required_models=["irodori-tts-v5-pdd4"],
        )

    assert status["binary_installed"] is True
    assert status["binary_version"] == "0.20.0"
    assert status["ready"] is True
    assert status["voices_dir"] == str(tmp_path / "voices")
    assert status["models"][0]["installed"] is True


def test_install_speech_binary_verifies_sha256_mismatch(tmp_path: Path):
    fake_zip = tmp_path / "fake.zip"
    fake_zip.write_bytes(b"not-valid")
    bad_sums = f"{'0' * 64}  speech-0.20.0-macos-arm64-metal.zip\n"

    mock_sums_res = MagicMock(text=bad_sums)
    mock_sums_res.raise_for_status = MagicMock()

    with (
        patch.object(speech_runtime, "is_platform_supported", return_value=True),
        patch.object(speech_runtime.httpx, "get", return_value=mock_sums_res),
        patch.object(
            speech_runtime,
            "_download_file",
            side_effect=lambda url, dest, on_progress=None, step="binary": dest.write_bytes(b"payload"),
        ),
    ):
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            speech_runtime.install_speech_binary(dest_path=tmp_path / "bin" / "speech")


def test_remove_speech_binary(tmp_path: Path):
    bin_path = tmp_path / "speech"
    bin_path.write_text("bin")
    assert speech_runtime.remove_speech_binary(bin_path)["removed"] is True
    assert not bin_path.exists()
    assert speech_runtime.remove_speech_binary(bin_path)["removed"] is False
