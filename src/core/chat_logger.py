import logging

from core.logsetup import log_event


class ChatLogger:
    """What was said and by whom. `data.visible` marks lines for the user's own review."""

    def __init__(self, logger_name: str = "parcera.chat"):
        self.logger = logging.getLogger(logger_name)

    def _say(self, msg: str, speaker: str, text: str, visible: bool = True, **data):
        log_event(self.logger, "conversation", msg, speaker=speaker, text=text, visible=visible, **data)

    def log_user(self, text: str, ignored: bool = False):
        if ignored:
            self._say(f"[USER (ignored)]: {text}", "user", text, visible=False, ignored=True)
        else:
            self._say(f"[USER]: {text}", "user", text)

    def log_ai(self, text: str):
        self._say(f"[AI]: {text}", "ai", text)

    def log_twitch(self, user_name: str, text: str):
        self._say(f"[Twitch]: <{user_name}> {text}", "twitch", text, user=user_name)

    def log_twitch_event(self, event_type: str, user_name: str, text: str):
        self._say(
            f"[Twitch {event_type.capitalize()}]: <{user_name}> {text}",
            "twitch", text, user=user_name, event=event_type,
        )

    def log_system(self, message: str):
        log_event(self.logger, "lifecycle", message)

# Global singleton-like instance
chat_logger = ChatLogger()
