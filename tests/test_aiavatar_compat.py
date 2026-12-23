"""Runs Parcera's components through the real aiavatar pipeline.

Most other tests replace aiavatar with mocks, so they cannot notice a library
change that breaks how Parcera plugs into it.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from aiavatar.sts.llm import LLMResponse, LLMService
from aiavatar.sts.llm.context_manager import SQLiteContextManager
from aiavatar.sts.models import STSRequest

from src.core.constants import TWITCH_SESSION_ID
from src.core.tts import OpenAICompatibleTTS
from src.core.wrappers import ParceraLLMWrapper
from src.run_server import parcera_server


class EchoLLM(LLMService):
    @property
    def dynamic_tool_name(self):
        return "echo_tool"

    async def compose_messages(self, context_id, user_id, text, files=None, system_prompt_params=None):
        return [{"role": "user", "content": text}]

    async def update_context(self, context_id, user_id, messages, response_text):
        pass

    async def get_llm_stream_response(self, context_id, user_id, messages, system_prompt_params=None, tools=None, **kwargs):
        yield LLMResponse(context_id=context_id, text="こんにちは。")


@pytest.fixture
def pipeline(tmp_path):
    sts = parcera_server.aiavatar_server.sts
    tts = OpenAICompatibleTTS("http://127.0.0.1:1")
    response = MagicMock(content=b"RIFF-audio")
    tts.http_client = MagicMock(post=AsyncMock(return_value=response))
    llm = ParceraLLMWrapper(EchoLLM(
        system_prompt="", model="echo",
        context_manager=SQLiteContextManager(db_path=str(tmp_path / "context.db")),
    ))

    previous = (sts.llm, sts.tts)
    sts.llm, sts.tts = llm, tts
    yield sts
    sts.llm, sts.tts = previous


@pytest.mark.anyio
@pytest.mark.parametrize("session_id", ["parcera-session", TWITCH_SESSION_ID])
async def test_text_turn_produces_audio_and_final(pipeline, session_id):
    responses = [r async for r in pipeline.invoke(STSRequest(text="やあ", session_id=session_id))]

    assert b"RIFF-audio" in [r.audio_data for r in responses]
    assert responses[-1].type == "final"
    assert responses[-1].text == "こんにちは。"


@pytest.mark.anyio
async def test_stop_for_twitch_reaches_the_ui_windows():
    """The Twitch session has no socket of its own; its notices go to every UI window."""
    server = parcera_server.aiavatar_server
    window = MagicMock(send_text=AsyncMock())
    server.websockets["test-window"] = window
    try:
        await server.sts.stop_response(TWITCH_SESSION_ID, "context")
    finally:
        del server.websockets["test-window"]

    assert '"type":"stop"' in window.send_text.await_args.args[0]
