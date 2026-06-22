"""Coalesce a burst of pending user messages into LLM input (U7)."""

from __future__ import annotations

from ..domain.models import Message


def coalesce(pending: list[Message]) -> tuple[list[str], list[int]]:
    """Return (contents, the seqs they cover). ``pending`` is already seq-ordered
    by ``claim_pending``."""
    return [m.content for m in pending], [m.seq for m in pending]
