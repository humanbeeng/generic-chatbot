"""U2 — domain types and port contracts."""

from __future__ import annotations

from datetime import datetime

from chatbot.domain.models import Message, MessageStatus, Role, TurnResult
from chatbot.domain.ports import LLMClient, TurnTriggerPolicy


def test_message_status_transitions_representable():
    assert {s.value for s in MessageStatus} == {"pending", "answered", "superseded"}


def test_messages_sort_by_seq():
    now = datetime.now()
    msgs = [
        Message(2, "c", Role.USER, "b", 2, MessageStatus.PENDING, now),
        Message(1, "c", Role.USER, "a", 1, MessageStatus.PENDING, now),
    ]
    assert [m.content for m in sorted(msgs, key=lambda m: m.seq)] == ["a", "b"]


def test_fake_llm_satisfies_protocol():
    class FakeLLM:
        def complete(self, messages: list[str]) -> str:
            return " | ".join(messages)

    f = FakeLLM()
    assert isinstance(f, LLMClient)
    assert f.complete(["x", "y"]) == "x | y"


def test_fake_policy_satisfies_protocol():
    class P:
        def next_dispatch_at(self, now: float, last_message_at: float) -> float:
            return last_message_at + 0.8

    assert isinstance(P(), TurnTriggerPolicy)


def test_turn_result_carries_coverage():
    r = TurnResult("c", "hi", [1, 2, 3], 3, 0)
    assert r.answered_seqs == [1, 2, 3] and r.max_answered_seq == 3
