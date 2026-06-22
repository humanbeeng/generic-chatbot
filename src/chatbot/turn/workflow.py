"""DBOS turn workflow — the interruption-correct core (U7).

One short-lived workflow per coalesced burst, deduplicated by ``conversation_id``
via the turns queue (KTD-1 → at most one active turn per conversation). The turn:

  drain pending -> coalesce -> LLM -> durable staleness gate -> commit (one txn)

looping (bounded, KTD-2) to absorb messages that arrive mid-turn, with the
Postgres message-seq comparison as the correctness authority (KTD-3). The settle/
coalesce wait is realized by DBOS's native Debouncer (subsumes the manual sleep
loop the plan sketched in KTD-5).
"""

from __future__ import annotations

from dbos import DBOS, Debouncer, Queue, SetEnqueueOptions

from ..config import Settings, get_settings
from ..llm.factory import build_llm_client
from ..state.redis_state import RedisStateStore
from ..store.postgres_store import PostgresConversationStore
from .coalesce import coalesce
from .trigger import build_trigger_policy

# Per-conversation serialization: dedup on conversation_id (KTD-1).
turn_queue = Queue("turns")

# Adapters (process-wide). Rebuilt only if reconfigured for tests.
_settings: Settings = get_settings()
_store = PostgresConversationStore(_settings.database_url)
_redis = RedisStateStore(_settings.redis_url)
_llm = build_llm_client(_settings)
_policy = build_trigger_policy(_settings.trigger_policy, _settings.settle_seconds)


def store() -> PostgresConversationStore:
    return _store


def redis_state() -> RedisStateStore:
    return _redis


def configure(settings: Settings) -> None:
    """Swap adapters (used to point the runtime at test config)."""
    global _settings, _store, _redis, _llm, _policy
    _settings = settings
    _store = PostgresConversationStore(settings.database_url)
    _redis = RedisStateStore(settings.redis_url)
    _llm = build_llm_client(settings)
    _policy = build_trigger_policy(settings.trigger_policy, settings.settle_seconds)
    _store.init_schema()


# --- steps (all I/O lives here; the workflow body stays deterministic) ---

@DBOS.step()
def _claim(conversation_id: str, owner: str) -> tuple[list[str], list[int]]:
    """Atomically claim this conversation's pending messages for ``owner``.

    The single-active-turn guard: a concurrent turn claims nothing and returns
    empty, so it no-ops before the LLM call (no double response, no wasted call).
    """
    return coalesce(_store.claim_pending(conversation_id, owner))


@DBOS.step()
def _llm_complete(contents: list[str]) -> str:
    return _llm.complete(contents)


@DBOS.step()
def _has_unclaimed_pending(conversation_id: str) -> bool:
    return _store.has_unclaimed_pending(conversation_id)


@DBOS.step()
def _commit(conversation_id: str, response: str, answered_seqs: list[int]) -> None:
    _store.commit_response(conversation_id, response, answered_seqs)


# --- the workflow ---

@DBOS.workflow()
def process_turn(conversation_id: str) -> dict:
    owner = DBOS.workflow_id or conversation_id
    _redis.set_active_turn(conversation_id, owner)
    try:
        restarts = 0
        committed = False
        answered: list[int] = []
        response = ""
        while True:
            # Atomic claim is the single-active-turn guard AND accumulator: re-claiming
            # returns this turn's full owned set (newly grabbed + already mine).
            contents, seqs = _claim(conversation_id, owner)
            if not seqs:
                break  # a concurrent turn owns this burst — no-op, no LLM call
            response = _llm_complete(contents)

            # Newer pending input arrived during the LLM call → restart and re-claim it,
            # unless we've hit the bounded cap (then commit what we have to avoid livelock).
            if (
                _has_unclaimed_pending(conversation_id)
                and restarts < _settings.max_turn_restarts
            ):
                restarts += 1
                continue
            _commit(conversation_id, response, seqs)
            answered, committed = seqs, True
            break
    finally:
        _redis.clear_active_turn(conversation_id)

    # Tail-race guard: a message that landed at the commit boundary gets its own turn.
    if _has_unclaimed_pending(conversation_id):
        trigger_turn(conversation_id, force_now=True)

    return {
        "conversation_id": conversation_id,
        "committed": committed,
        "answered_seqs": answered,
        "response": response,
        "restarts": restarts,
    }


def trigger_turn(conversation_id: str, *, force_now: bool = False):
    """Schedule a turn for this conversation, honoring the trigger policy.

    Settle/debounce waits are handled by DBOS's Debouncer keyed on conversation_id;
    a 0-second period (immediate policy or ``force_now``) fires right away.
    """
    period = 0.0 if force_now else _policy.debounce_period_sec
    if period <= 0:
        with SetEnqueueOptions(deduplication_id=conversation_id):
            return turn_queue.enqueue(process_turn, conversation_id)
    timeout = max(period * 5, 5.0)  # cap total settle wait so sustained typing still fires
    debouncer = Debouncer.create(process_turn, debounce_timeout_sec=timeout, queue=turn_queue)
    return debouncer.debounce(conversation_id, period, conversation_id)
