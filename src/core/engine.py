import asyncio
import os
from typing import Dict, List, Optional
import httpx
import logging

logger = logging.getLogger(__name__)

# Engines such as AivisSpeech 1.3.0 take ~30s on first launch (model/BERT cache warm-up).
START_TIMEOUT_SEC = 60
STOP_TIMEOUT_SEC = 5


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
    default_url = "http://127.0.0.1:18080" if provider == "speech_cpp" else "http://127.0.0.1:10101"
    api_url = provider_cfg.get("api_url", default_url)
    health_path = get_tts_health_path(provider, provider_cfg)
    raw_args = provider_cfg.get("args")
    args = [str(a) for a in raw_args] if isinstance(raw_args, list) else None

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
    )


class TTSEngineManager:
    def __init__(
        self,
        engine_path: str,
        api_url: str,
        health_path: str = "/version",
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
    ):
        self.engine_path = resolve_engine_path(engine_path)
        self.api_url = api_url.rstrip("/")
        self.health_path = health_path if health_path.startswith("/") else f"/{health_path}"
        self.args = list(args) if args else []
        self.env = dict(env) if env else None
        self.process = None

    async def is_running(self) -> bool:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{self.api_url}{self.health_path}", timeout=1.0)
                return response.status_code == 200
        except Exception:
            return False

    async def start(self):
        if await self.is_running():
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
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )

        # Wait for engine to be ready
        logger.info("Waiting for TTS Engine to be ready...")
        for _ in range(START_TIMEOUT_SEC):
            if self.process.returncode is not None:
                stderr_tail = ""
                if self.process.stderr is not None:
                    try:
                        raw = await self.process.stderr.read()
                        stderr_tail = raw.decode("utf-8", errors="replace").strip()[-500:]
                    except Exception:
                        pass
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
            self.process.terminate()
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
