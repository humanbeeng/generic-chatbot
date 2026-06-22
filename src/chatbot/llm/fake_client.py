"""Deterministic fake LLM (U5).

Echoes the coalesced burst so coalescing is observable in assertions and the
harness. Runs with no API key. An optional ``delay_ms`` simulates "thinking" time
so the interruption path (messages arriving mid-turn) can be demonstrated.
"""

from __future__ import annotations

import time


class FakeLLMClient:
    def __init__(self, delay_ms: int = 0) -> None:
        self._delay_ms = delay_ms

    def complete(self, messages: list[str]) -> str:
        if self._delay_ms:
            time.sleep(self._delay_ms / 1000.0)
        if not messages:
            return "(no messages)"
        joined = "; ".join(messages)
        return f"[fake] Responding to {len(messages)} message(s): {joined}"
