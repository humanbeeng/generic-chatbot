"""TurnTriggerPolicy (U6) — when a coalesced turn should fire.

UX-driven default is ``settle`` (KTD-4): wait for ~``window`` of quiet so a rapid
burst collapses into one turn before the LLM runs, preventing the "bot answers a
half-finished thought" jank. ``debounce`` additionally resets the window on each
message; ``immediate`` fires now.

``next_dispatch_at`` is the policy contract. At runtime the turn workflow realizes
the wait with DBOS's native Debouncer (U7); ``debounce_period_sec`` exposes the
window each policy implies so the workflow can configure it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SettlePolicy:
    """Fire ``window`` seconds after the most recent message."""

    window: float = 0.8

    def next_dispatch_at(self, now: float, last_message_at: float) -> float:
        return last_message_at + self.window

    @property
    def debounce_period_sec(self) -> float:
        return self.window


@dataclass(frozen=True)
class DebouncePolicy:
    """Like settle, but each new message pushes the deadline forward (window resets)."""

    window: float = 0.8

    def next_dispatch_at(self, now: float, last_message_at: float) -> float:
        return last_message_at + self.window

    @property
    def debounce_period_sec(self) -> float:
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
    if name == "debounce":
        return DebouncePolicy(window=settle_seconds)
    return SettlePolicy(window=settle_seconds)  # default
