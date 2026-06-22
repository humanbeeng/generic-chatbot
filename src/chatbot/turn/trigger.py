"""TurnTriggerPolicy (U6) — when a coalesced turn should fire.

UX-driven default is ``settle`` (KTD-4): wait for ~``window`` of quiet so a rapid
burst collapses into one turn before the LLM runs, preventing the "bot answers a
half-finished thought" jank. ``debounce`` additionally resets the window on each
message; ``immediate`` fires now.

``settle_period_sec`` is the value the turn workflow waits (a durable ``DBOS.sleep``)
at the start of a turn before claiming, so a rapid burst is all present first.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WindowPolicy:
    """Wait ``window`` seconds (the settle window) before the turn claims messages."""

    window: float = 0.8

    def next_dispatch_at(self, now: float, last_message_at: float) -> float:
        return last_message_at + self.window

    @property
    def settle_period_sec(self) -> float:
        return self.window


@dataclass(frozen=True)
class ImmediatePolicy:
    """No settle — fire as soon as the message arrives."""

    def next_dispatch_at(self, now: float, last_message_at: float) -> float:
        return now

    @property
    def debounce_period_sec(self) -> float:
        return 0.0


def build_trigger_policy(name: str, settle_seconds: float):
    if name == "immediate":
        return ImmediatePolicy()
    return WindowPolicy(window=settle_seconds)  # settle (default) and debounce
