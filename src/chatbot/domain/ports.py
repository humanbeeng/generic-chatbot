"""Interface seams (ports). Adapters in store/, state/, llm/, turn/ implement these.

Structural typing via ``typing.Protocol`` keeps the domain free of adapter imports
and lets tests substitute fakes without inheritance.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import Message, TurnResult


@runtime_checkable
class ConversationStore(Protocol):
    """Durable source of truth (Postgres)."""

    def persist_user_message(self, conversation_id: str, content: str) -> Message:
        """Append a user message, assigning a monotonic per-conversation seq."""
        ...

    def claim_pending(self, conversation_id: str, owner: str) -> list[Message]:
        """Atomically claim pending user messages for ``owner`` (single-active-turn guard)."""
        ...

    def has_unclaimed_pending(self, conversation_id: str) -> bool:
        """True if any user message is still pending (not yet claimed)."""
        ...

    def commit_response(
        self, conversation_id: str, response: str, answered_seqs: list[int]
    ) -> TurnResult:
        """Persist the assistant response and flip the answered messages — one txn."""
        ...

    def fetch_since(self, conversation_id: str, since_seq: int) -> list[Message]:
        """All messages with seq > ``since_seq`` (polling read)."""
        ...


@runtime_checkable
class LLMClient(Protocol):
    def complete(self, messages: list[str]) -> str:
        """Non-streaming completion over a coalesced burst of user message contents."""
        ...


@runtime_checkable
class TurnTriggerPolicy(Protocol):
    def next_dispatch_at(self, now: float, last_message_at: float) -> float:
        """When the turn should fire (epoch seconds)."""
        ...
