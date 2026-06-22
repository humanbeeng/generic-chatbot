"""Core domain types. Pure data — no I/O imports."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime


class Role(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(str, enum.Enum):
    PENDING = "pending"        # user message not yet picked up by a turn
    CLAIMED = "claimed"        # atomically claimed by a turn (single-active-turn guard)
    ANSWERED = "answered"      # included in a committed response
    SUPERSEDED = "superseded"  # interim turn discarded by the staleness gate


@dataclass(frozen=True)
class Message:
    id: int
    conversation_id: str
    role: Role
    content: str
    seq: int  # monotonic per conversation
    status: MessageStatus
    created_at: datetime


@dataclass(frozen=True)
class Conversation:
    id: str
    created_at: datetime


@dataclass(frozen=True)
class TurnResult:
    """Outcome of one committed turn."""

    conversation_id: str
    response: str
    answered_seqs: list[int]   # user-message seqs this response covers
    max_answered_seq: int
    restarts: int              # how many restart-loop iterations it took
