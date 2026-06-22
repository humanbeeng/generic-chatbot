"""DBOS turn workflow — the interruption-correct core (U7).

One short-lived workflow per coalesced burst. The turn:

  settle (DBOS.sleep) -> claim pending (atomic) -> LLM -> (new pending? loop) -> commit

Serialization ("one active turn per conversation") is enforced by a **partitioned
queue keyed on conversation_id with concurrency=1**: at most one turn runs per
conversation, while different conversations run fully in parallel. Because turns
queue (not reject), a message arriving mid-turn is absorbed by the running turn's
restart loop — it cannot be peeled into a competing turn. The atomic Postgres claim
is the second line of defense and keeps the step idempotent under crash recovery.
"""

from __future__ import annotations

from dbos import DBOS, Queue, SetEnqueueOptions

from ..config import Settings, get_settings
from ..llm.factory import build_llm_client
from ..store.postgres_store import PostgresConversationStore
from .coalesce import coalesce
from .trigger import build_trigger_policy

# Partitioned by conversation_id, concurrency 1 → one active turn per conversation,
# conversations parallel. This is the single-active-turn guarantee (see module docstring).
turn_queue = Queue("turns", partition_queue=True, concurrency=1)

# Adapters (process-wide). Rebuilt only if reconfigured for tests.
_settings: Settings = get_settings()
_store = PostgresConversationStore(_settings.database_url)
_llm = build_llm_client(_settings)
_policy = build_trigger_policy(_settings.trigger_policy, _settings.settle_seconds)


def store() -> PostgresConversationStore:
    return _store


def configure(settings: Settings) -> None:
    """Swap adapters (used to point the runtime at test config)."""
    global _settings, _store, _llm, _policy
    _settings = settings
    _store = PostgresConversationStore(settings.database_url)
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

    # Settle window: wait a beat so a rapid burst is all present before the first
    # claim. Skipped for trailing/no-op turns that have nothing to do, so they don't
    # hold the conversation's single slot for the full window.
    settle = _policy.settle_period_sec
    if settle > 0 and _has_unclaimed_pending(conversation_id):
        DBOS.sleep(settle)

    restarts = 0
    committed = False
    answered: list[int] = []
    response = ""
    while True:
        # Atomic claim accumulates this turn's full owned set (newly grabbed + already mine).
        contents, seqs = _claim(conversation_id, owner)
        if not seqs:
            break  # a prior turn already answered this burst — no-op, no LLM call
        response = _llm_complete(contents)

        # Newer pending input arrived during the LLM call → restart and re-claim it
        # (concurrency=1 guarantees no other turn can have stolen it), unless we've hit
        # the bounded cap (then commit what we have to avoid livelock).
        if _has_unclaimed_pending(conversation_id) and restarts < _settings.max_turn_restarts:
            restarts += 1
            continue
        _commit(conversation_id, response, seqs)
        answered, committed = seqs, True
        break

    return {
        "conversation_id": conversation_id,
        "committed": committed,
        "answered_seqs": answered,
        "response": response,
        "restarts": restarts,
    }


def trigger_turn(conversation_id: str):
    """Enqueue a turn onto the conversation's partition (concurrency=1).

    Every message enqueues a turn; concurrency=1 per partition serializes them, so a
    message arriving mid-turn either joins the running turn's restart loop or runs as
    a queued follow-up — never a competing concurrent turn.
    """
    with SetEnqueueOptions(queue_partition_key=conversation_id):
        return turn_queue.enqueue(process_turn, conversation_id)
