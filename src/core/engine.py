import asyncio
import os
import re
import signal
import subprocess
from collections import deque
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse
import httpx
import logging

logger = logging.getLogger(__name__)
output_logger = logging.getLogger(f"{__name__}.output")

# Engines such as AivisSpeech 1.3.0 take ~30s on first launch (model/BERT cache warm-up).
START_TIMEOUT_SEC = 60
STOP_TIMEOUT_SEC = 5

# A progress bar that has not reached 100% yet.
_UNFINISHED_PROGRESS = re.compile(r"(?<!\d)\d{1,2}%\s*\|")


async def _drain(stream, tail: deque) -> None:
    """Log an engine's output line by line, keeping the last lines in `tail`."""
    if stream is None:
        return
    pending = b""
    while True:
        chunk = await stream.read(4096)
        # Progress bars end lines with a bare carriage return.
        *parts, pending = re.split(rb"([\r\n])", pending + chunk)
        lines = list(zip(parts[::2], parts[1::2]))
        if not chunk:
            lines.append((pending, b""))
        for raw, end in lines:
            line = raw.decode("utf-8", errors="replace").strip()
            # Only a redrawn bar is noise. A line that ends for real may carry an
            # error printed onto the bar, so it is kept whole.
            if line and not (end == b"\r" and _UNFINISHED_PROGRESS.search(line)):
                tail.append(line)
                output_logger.debug(line)
        if not chunk:
            return


# Where each local TTS listens unless `api_url` says otherwise; the client and
# the engine manager have to agree.
DEFAULT_TTS_URLS = {
    "speech_cpp": "http://127.0.0.1:18080",
    "voicevox": "http://127.0.0.1:50021",
    "aivisspeech": "http://127.0.0.1:10101",
}


def resolve_engine_path(engine_path):
    """Expand a leading '~' so paths typed in Settings behave like shell paths."""
    return os.path.expanduser(engine_path) if engine_path else engine_path


def get_tts_health_path(provider: str, provider_cfg: dict) -> str:
    """Return configured health check endpoint path for a TTS provider."""
    default_path = "/health" if provider == "speech_cpp" else "/version"
    return provider_cfg.get("health_path") or default_path


def build_tts_engine_manager(provider: str, provider_cfg: dict) -> Optional["TTSEngineManager"]:
    """Build a TTSEngineManager from provider config, or None if no engine_path is configured."""
    engine_path = resolve_engine_path(provider_cfg.get("engine_path"))
    if not engine_path:
        return None
    api_url = provider_cfg.get("api_url", DEFAULT_TTS_URLS.get(provider, DEFAULT_TTS_URLS["aivisspeech"]))
    health_path = get_tts_health_path(provider, provider_cfg)
    raw_args = provider_cfg.get("args")
    args = [str(a) for a in raw_args] if isinstance(raw_args, list) else None

    if provider == "speech_cpp" and args:
        filtered: List[str] = []
        i = 0
        while i < len(args):
            if args[i] == "--add-voice" and i + 1 < len(args) and "=" in args[i + 1]:
                spec = args[i + 1]
                voice_name, voice_path = spec.split("=", 1)
                resolved = resolve_engine_path(voice_path)
                if resolved and os.path.exists(resolved):
                    filtered.extend(["--add-voice", f"{voice_name}={resolved}"])
                else:
                    logger.warning(f"Skipping missing voice file for '{voice_name}': {voice_path}")
                i += 2
                continue
            filtered.append(args[i])
            i += 1
        args = filtered

    env: Optional[Dict[str, str]] = None
    model_dir = resolve_engine_path(provider_cfg.get("model_dir"))
    if provider == "speech_cpp" and model_dir:
        env = {"SPEECH_MODEL_DIR": model_dir}

    return TTSEngineManager(
        engine_path,
        api_url,
        health_path=health_path,
        args=args,
        env=env,
        replace_leftover=provider == "speech_cpp",
    )


def build_stt_engine_manager(provider: str, provider_cfg: dict) -> Optional["TTSEngineManager"]:
    """Build a dedicated EngineManager for a local STT server (e.g. speech.cpp on port 18081)."""
    if provider != "speech_cpp":
        return None
    engine_path = resolve_engine_path(provider_cfg.get("engine_path"))
    if not engine_path:
        return None
    api_url = provider_cfg.get("api_url", "http://127.0.0.1:18081")
    health_path = provider_cfg.get("health_path") or "/health"
    parsed = urlparse(api_url)
    host = parsed.hostname or "127.0.0.1"
    port = str(parsed.port or 18081)
    model_spec = provider_cfg.get("model_spec") or "haas-ja-v1.5"
    raw_args = provider_cfg.get("args")
    if isinstance(raw_args, list) and raw_args:
        args = [str(a) for a in raw_args]
    else:
        args = ["serve", model_spec, "--host", host, "--port", port]

    env: Optional[Dict[str, str]] = None
    model_dir = resolve_engine_path(provider_cfg.get("model_dir"))
    if model_dir:
        env = {"SPEECH_MODEL_DIR": model_dir}

    return TTSEngineManager(
        engine_path,
        api_url,
        health_path=health_path,
        args=args,
        env=env,
        replace_leftover=True,
    )


class TTSEngineManager:
    def __init__(
        self,
        engine_path: str,
        api_url: str,
        health_path: str = "/version",
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
        replace_leftover: bool = False,
    ):
        # Set for engines only Parcera runs: a server left over from an earlier run
        # would otherwise be adopted and never stopped.
        self.replace_leftover = replace_leftover
        self.engine_path = resolve_engine_path(engine_path)
        self.api_url = api_url.rstrip("/")
        self.health_path = health_path if health_path.startswith("/") else f"/{health_path}"
        self.args = list(args) if args else []
        self.env = dict(env) if env else None
        self.process = None

    def _expected_voices(self) -> Set[str]:
        voices: Set[str] = set()
        for i in range(len(self.args) - 1):
            if self.args[i] == "--add-voice" and "=" in self.args[i + 1]:
                voices.add(self.args[i + 1].split("=", 1)[0])
        return voices

    async def _loaded_voices(self) -> Optional[Set[str]]:
        try:
            async with httpx.AsyncClient() as client:
                res = await client.get(f"{self.api_url}/v1/models", timeout=1.5)
                if res.status_code != 200:
                    return None
                data = res.json().get("data", [])
                if not data:
                    return None
                voice_list = data[0].get("speech", {}).get("voices", [])
                return {v["name"] for v in voice_list if isinstance(v, dict) and "name" in v}
        except Exception:
            return None

    def _listener_pids(self) -> List[int]:
        parsed = urlparse(self.api_url)
        port = parsed.port
        if not port or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            return []
        try:
            out = subprocess.check_output(
                ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except Exception:
            return []
        return [int(p) for p in out.splitlines() if p.strip().isdigit()]

    def _listeners(self) -> List[Tuple[int, str]]:
        listeners = []
        for pid in self._listener_pids():
            try:
                command = subprocess.check_output(
                    ["ps", "-o", "command=", "-p", str(pid)],
                    text=True,
                    stderr=subprocess.DEVNULL,
                ).strip()
            except Exception:
                continue
            listeners.append((pid, command))
        return listeners

    def _leftover_pids(self) -> List[int]:
        if not self.replace_leftover or not self.engine_path:
            return []
        if self.process is not None and self.process.returncode is None:
            return []
        return [pid for pid, command in self._listeners() if command.startswith(f"{self.engine_path} ")]

    async def _evict_port_occupant(self, pids: Optional[List[int]] = None) -> None:
        """Stop the given processes, or every listener on our port."""
        port = urlparse(self.api_url).port
        pids = pids if pids is not None else self._listener_pids()
        if not pids:
            return
        logger.info(f"Evicting stale TTS process(es) on port {port}: {pids}")
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        for _ in range(10):
            await asyncio.sleep(0.2)
            still_alive = False
            for pid in pids:
                try:
                    os.kill(pid, 0)
                    still_alive = True
                except OSError:
                    pass
            if not still_alive:
                return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        await asyncio.sleep(0.2)

    async def is_running(self) -> bool:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{self.api_url}{self.health_path}", timeout=1.0)
                return response.status_code == 200
        except Exception:
            return False

    async def start(self):
        if await self.is_running():
            expected = self._expected_voices()
            leftover = self._leftover_pids()
            if leftover:
                logger.warning(f"Replacing an engine left over from an earlier run at {self.api_url}")
                await self._evict_port_occupant(leftover)
            elif expected:
                loaded = await self._loaded_voices()
                missing = expected - loaded if loaded is not None else set()
                if missing:
                    logger.warning(
                        f"Running TTS server is missing voice(s) {sorted(missing)}; restarting it."
                    )
                    await self._evict_port_occupant()
                else:
                    logger.info(f"TTS Engine is already running at {self.api_url}")
                    return
            else:
                logger.info(f"TTS Engine is already running at {self.api_url}")
                return

        if not self.engine_path or not os.path.exists(self.engine_path):
            msg = f"TTS Engine not found at {self.engine_path} and no service is running at {self.api_url}."
            logger.error(msg)
            raise FileNotFoundError(msg)

        logger.info(f"Starting TTS Engine: {self.engine_path} {' '.join(self.args)}".strip())
        proc_env = None
        if self.env:
            proc_env = os.environ.copy()
            proc_env.update(self.env)

        self.process = await asyncio.create_subprocess_exec(
            self.engine_path,
            *self.args,
            env=proc_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        # Read both for as long as the engine lives: a full pipe blocks it.
        errors: deque = deque(maxlen=20)
        self._drains = [
            asyncio.create_task(_drain(self.process.stdout, deque(maxlen=1))),
            asyncio.create_task(_drain(self.process.stderr, errors)),
        ]

        # Wait for engine to be ready
        logger.info("Waiting for TTS Engine to be ready...")
        for _ in range(START_TIMEOUT_SEC):
            if self.process.returncode is not None:
                await asyncio.wait(self._drains, timeout=1)
                stderr_tail = "\n".join(errors)[-500:]
                msg = f"TTS Engine exited early with code {self.process.returncode}"
                if stderr_tail:
                    msg = f"{msg}: {stderr_tail}"
                logger.error(msg)
                self.process = None
                raise RuntimeError(msg)

            if await self.is_running():
                logger.info("TTS Engine is ready!")
                return
            await asyncio.sleep(1)

        raise RuntimeError(f"TTS Engine failed to start within {START_TIMEOUT_SEC} seconds.")

    async def stop(self):
        if self.process:
            logger.info("Stopping TTS Engine...")
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass  # already exited
            try:
                await asyncio.wait_for(self.process.wait(), timeout=STOP_TIMEOUT_SEC)
            except asyncio.TimeoutError:
                logger.warning("TTS Engine did not exit cleanly within timeout; killing process.")
                self.process.kill()
                await self.process.wait()
            self.process = None
            logger.info("TTS Engine stopped.")

    async def restart(self):
        logger.info("Restarting TTS Engine...")
        await self.stop()
        await self.start()
