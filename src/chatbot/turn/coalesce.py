"""Coalesce a burst of pending user messages into LLM input (U7)."""

from __future__ import annotations

from ..domain.models import Message


def coalesce(pending: list[Message]) -> tuple[list[str], list[int]]:
    """Return (contents in seq order, the seqs they cover)."""
    ordered = sorted(pending, key=lambda m: m.seq)
    return [m.content for m in ordered], [m.seq for m in ordered]
