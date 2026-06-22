"""Redis fast-path state (U4).

Disposable per-conversation coordination — NEVER the correctness authority (the
durable staleness gate lives in Postgres, KTD-3). Keys use the ``{conv:id}``
hash-tag form so a future Redis Cluster keeps a conversation's keys co-slotted.
"""

from __future__ import annotations

import redis

# Push the dispatch deadline forward only if the new value is later. Atomic.
_PUSH_FORWARD_LUA = """
local cur = redis.call('GET', KEYS[1])
if (not cur) or (tonumber(ARGV[1]) > tonumber(cur)) then
    redis.call('SET', KEYS[1], ARGV[1])
    return ARGV[1]
end
return cur
"""


def _tag(conversation_id: str) -> str:
    return "{conv:" + conversation_id + "}"


class RedisStateStore:
    def __init__(self, redis_url: str) -> None:
        self._r = redis.from_url(redis_url, decode_responses=True)
        self._push_forward = self._r.register_script(_PUSH_FORWARD_LUA)

    def _k(self, conversation_id: str, suffix: str) -> str:
        return f"{_tag(conversation_id)}:{suffix}"

    def incr_epoch(self, conversation_id: str) -> int:
        return int(self._r.incr(self._k(conversation_id, "epoch")))

    def get_epoch(self, conversation_id: str) -> int:
        v = self._r.get(self._k(conversation_id, "epoch"))
        return int(v) if v is not None else 0

    def set_dispatch_at(self, conversation_id: str, when: float) -> float:
        eff = self._push_forward(keys=[self._k(conversation_id, "dispatch_at")], args=[when])
        return float(eff)

    def get_dispatch_at(self, conversation_id: str) -> float | None:
        v = self._r.get(self._k(conversation_id, "dispatch_at"))
        return float(v) if v is not None else None

    def set_active_turn(self, conversation_id: str, workflow_id: str) -> None:
        self._r.set(self._k(conversation_id, "active_turn"), workflow_id)

    def get_active_turn(self, conversation_id: str) -> str | None:
        return self._r.get(self._k(conversation_id, "active_turn"))

    def clear_active_turn(self, conversation_id: str) -> None:
        self._r.delete(self._k(conversation_id, "active_turn"))
