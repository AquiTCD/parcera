import io
import json
import logging

import pytest

from core import logsetup


@pytest.fixture
def captured():
    """Run the real setup against a buffer and undo it afterwards."""
    root = logging.getLogger()
    before = (list(root.handlers), root.level)
    stream = io.StringIO()
    logsetup.setup_logging(stream)

    def records():
        logsetup.flush_logs()
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    yield records
    logsetup.shutdown_logging()
    root.handlers, level = before
    root.setLevel(level)


def test_writes_one_json_line_per_record(captured):
    logging.getLogger("core.sample").info("1行目\n2行目")

    [record] = captured()
    assert record["msg"] == "1行目\n2行目"
    assert record["level"] == "INFO"
    assert record["cat"] == "lifecycle"
    assert record["src"] == "core.sample"
    assert record["ts"]


def test_own_debug_is_kept_and_library_debug_is_not(captured):
    logging.getLogger("core.sample").debug("ours")
    logging.getLogger("some.library").debug("theirs")
    logging.getLogger("twitchAPI.chat").debug("PASS oauth:abc")
    logging.getLogger("httpx").info("GET ?key=abc")

    assert [(r["msg"], r["cat"]) for r in captured()] == [("ours", "trace")]


@pytest.mark.parametrize(
    "name,cat",
    [
        ("services.twitch_service", "integration"),
        ("core.config", "config"),
        ("aiavatar.sts.pipeline", "external"),
    ],
)
def test_category_follows_the_logger(captured, name, cat):
    logging.getLogger(name).info("x")

    assert captured()[0]["cat"] == cat


def test_log_event_sets_category_uid_and_data(captured):
    logsetup.log_event(logging.getLogger("core.sample"), "conversation", "hi", uid="u1", visible=True)

    [record] = captured()
    assert (record["cat"], record["uid"], record["data"]) == ("conversation", "u1", {"visible": True})


def test_lines_logged_while_handling_an_utterance_carry_its_id(captured):
    token = logsetup.current_uid.set("utt-1")
    try:
        logging.getLogger("core.sample").info("inside")
    finally:
        logsetup.current_uid.reset(token)
    logging.getLogger("core.sample").info("outside")

    assert [r.get("uid") for r in captured()] == ["utt-1", None]


def test_secrets_are_masked_in_message_data_and_traceback(captured):
    logsetup.register_secrets({"llm": {"providers": {"gemini": {"api_key": "AIzaDummySecret123"}}}})
    logsetup.register_secret("twitch-token-value")
    log = logging.getLogger("core.sample")
    logsetup.log_event(log, "config", "key AIzaDummySecret123", client_secret="abc", url="x?key=zzzzzzzz")
    try:
        raise ValueError("bad token twitch-token-value")
    except ValueError:
        log.exception("failed")

    text = json.dumps(captured())
    for secret in ("AIzaDummySecret123", "zzzzzzzz", "twitch-token-value", '"abc"'):
        assert secret not in text
    assert "Traceback" in text


def test_short_or_empty_secrets_are_ignored(captured):
    logsetup.register_secrets({"api_key": ""})
    logsetup.register_secret("a")
    logging.getLogger("core.sample").info("a normal line")

    assert captured()[0]["msg"] == "a normal line"


def test_setup_twice_does_not_duplicate_lines(captured):
    logsetup.setup_logging(io.StringIO())
    logging.getLogger("core.sample").info("once")

    assert [r["msg"] for r in captured()] == ["once"]
