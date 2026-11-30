from dataclasses import dataclass, field
from enum import Enum
from time import monotonic


class SessionState(str, Enum):
    IDLE = "IDLE"
    READING = "READING"
    ANSWER_READY = "ANSWER_READY"
    FILLING = "FILLING"
    SENDING = "SENDING"
    VERIFYING = "VERIFYING"
    SENT = "SENT"
    FAILED_LOCKED = "FAILED_LOCKED"


@dataclass
class ChatMessage:
    message_id: str
    customer_id: str
    side: str
    text: str
    timestamp: str = ""


@dataclass
class ReplyJob:
    customer_id: str
    question: str
    context: list[ChatMessage] = field(default_factory=list)
    state: SessionState = SessionState.READING
    started_at: float = field(default_factory=monotonic)
    reply: str = ""
    error_code: str = ""

    @property
    def elapsed(self) -> float:
        return monotonic() - self.started_at
