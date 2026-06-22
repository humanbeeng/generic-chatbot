"""Deterministic fake LLM (U5).

Echoes the coalesced burst so coalescing is observable in assertions and the
harness. Runs with no API key.
"""

from __future__ import annotations


class FakeLLMClient:
    def complete(self, messages: list[str]) -> str:
        if not messages:
            return "(no messages)"
        joined = "; ".join(messages)
        return f"[fake] Responding to {len(messages)} message(s): {joined}"
