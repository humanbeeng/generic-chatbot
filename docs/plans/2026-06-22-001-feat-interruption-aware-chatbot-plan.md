---
title: "feat: Interruption-aware generic chatbot backend (DBOS workflow-per-turn)"
status: completed
created: 2026-06-22
type: feat
depth: deep
target_repo: generic-chatbot
stack: [python, dbos, postgres, redis, fastapi, anthropic]
---

# feat: Interruption-aware generic chatbot backend

**Target repo:** `generic-chatbot` (greenfield). All paths below are relative to that project root.

---

## Problem Frame

Build a generic chatbot backend whose *defining* behavior is correct handling of **user interruptions / double-texting**: a user may send several messages in quick succession before the agent has replied, and the agent's single response must account for **all** pending (unanswered) user messages — never reply to a stale prefix, never emit two replies for one burst.

Canonical flow to satisfy:

```
user: "hello"
  (agent begins a turn)
user: "what's the weather today"
user: "where did we leave off yesterday"
  → agent emits ONE response that accounts for all three pending messages.
```

We are optimizing for **UX**, not cost. The system must scale in shape to millions of *distinct* conversations (v1 runs single-instance; scale levers are documented, not built).

---

## Scope Boundaries

**In scope (v1)**
- Sync web chat, non-streaming, backend/service only.
- Double-text coalescing: one turn answers all currently-pending user messages.
- Cancel-and-restart on mid-turn arrivals (logical restart; see KTD-2).
- Pre-commit staleness gate → exactly-one logical response per burst.
- Per-conversation serialization (one active turn per conversation) while distinct conversations run concurrently.
- DBOS **workflow-per-turn** (short-lived), not workflow-per-conversation.
- Conversation history persisted in Postgres (source of truth).
- HTTP API (FastAPI) with **polling** delivery.
- Everything behind swappable ports: `Transport`, `LLMClient`, `ConversationStore`, `RedisState`, `TurnTriggerPolicy`.
- Local infra: reuse existing Postgres container (`relay-postgres-1`, PG16) with a **new `chatbot` database**; provision a `redis:7` container.
- A CLI test harness that reproduces the hello → weather → leftoff burst.

### Deferred to Follow-Up Work
- **History replay** into the prompt (v1 turn sees only the coalesced pending burst).
- **Hard abort** of an in-flight LLM HTTP call for sub-second restart latency (v1 uses logical restart; see KTD-2).
- **Scale levers**: Postgres sharding by `conversation_id`, Redis Cluster `{conv:id}` hash-tags, isolating the DBOS `_dbos_sys` schema onto its own Postgres (documented in *Scale Levers*, below; not built).

### Outside this product's identity (v1)
Streaming responses · tool-calling · long-term memory / RAG · multi-tenancy · auth/authz · voice/barge-in · frontend UI.

---

## Key Technical Decisions

**KTD-1 — Per-conversation serialization via DBOS queue `deduplication_id`, not a standalone Redis lock.**
The locked scope named a Redis `SET NX` lock for serialization. On reflection the durable, race-free primitive is a DBOS queue with `deduplication_id = conversation_id` ("only one workflow per ID runs at a time"). This makes Postgres the single serialization authority and removes the dual-lock TTL-expiry race (a Redis lock expiring mid-turn while the workflow still runs). **Redis is demoted to fast-path state only** (epoch, pending buffer, settle timer, active-turn id). *This refines the locked scope — flagged for review; if an explicit Redis lock is still desired it layers on cheaply, but dedup-based serialization is the recommendation.*

**KTD-2 — Logical cancel-and-restart (in-workflow loop), not external `cancel_workflow` + re-enqueue.**
When a newer message arrives during the LLM call, the turn workflow does not get externally killed and re-dispatched (which races on the dedup slot). Instead the workflow **loops**: drain pending → call LLM → if the durable staleness gate shows newer input, loop again with the fuller burst; else commit. Bounded loop count prevents livelock under sustained typing. Hard HTTP abort of the in-flight call (true sub-second barge-in) is deferred. The settle window (KTD-4) already collapses the common burst *before* the LLM starts, so this restart path is the uncommon tail.

**KTD-3 — Durable staleness gate via Postgres message sequence, with Redis epoch as a fast hint.**
Correctness must survive Redis loss. Each turn records the max user-message `seq` it is answering; the pre-commit gate queries Postgres for any pending user message with `seq > max_answered`. If found → loop. The Redis `epoch` counter is only a fast trigger/coalesce hint, never the correctness authority.

**KTD-4 — `TurnTriggerPolicy` default = short settle window (~800 ms), UX-driven.**
Optimizing for UX, the default policy waits for ~800 ms of quiet before starting the LLM call so a rapid burst is coalesced into one turn — preventing the "bot answers a half-finished thought, then replies again" jank that post-commit gates cannot undo. `immediate` (0 ms) and `debounce` (window resets on each message) live behind the same seam. The window is config, not hard-coded.

**KTD-5 — Settle implemented as a durable `DBOS.sleep` loop inside the short-lived turn workflow.**
No separate Redis timer-wheel / poller. On first message of an idle conversation, one turn workflow is enqueued (dedup by `conversation_id`); it sleeps until `dispatch_at`, re-reads `dispatch_at` (pushed forward by later messages), and proceeds once quiet. The workflow is short-lived (settle + LLM duration), so it does **not** reintroduce the per-conversation PENDING-row contention we rejected.

**KTD-6 — `FakeLLMClient` for tests and the harness.** Deterministic fake that echoes/summarizes the coalesced messages so the full suite and the burst harness run with **no API key**. The real Anthropic client is swapped in via the `LLMClient` port.

---

## High-Level Technical Design

*This illustrates the intended approach and is directional guidance for review, not implementation specification. The implementing agent should treat it as context, not code to reproduce.*

**Per-conversation state**
- Postgres (durable, source of truth): `conversations`, `messages` (monotonic per-conversation `seq`, `role`, `status` ∈ `pending|answered|superseded`), `responses`.
- Redis (fast-path, disposable): `conv:{id}:epoch` (INCR per inbound), `conv:{id}:pending` (buffer), `conv:{id}:dispatch_at` (settle deadline, pushed forward), `conv:{id}:active_turn` (current workflow id).

**Inbound message → turn lifecycle**

```mermaid
sequenceDiagram
  participant C as Client
  participant API as FastAPI
  participant PG as Postgres (store)
  participant R as Redis (state)
  participant W as DBOS turn workflow

  C->>API: POST /conversations/{id}/messages
  API->>PG: persist message (assign seq, status=pending)
  API->>R: XADD pending; INCR epoch; push dispatch_at = now+settle
  API->>W: enqueue turn(conv_id)  [dedup_id = conv_id → at most one]
  API-->>C: 202 ack {message_id, seq}

  loop settle (KTD-5)
    W->>R: read dispatch_at
    W->>W: DBOS.sleep until dispatch_at (re-check if pushed forward)
  end
  loop bounded restart (KTD-2/3)
    W->>PG: drain pending → coalesce; record max_answered seq
    W->>W: LLMClient.complete(coalesced burst)   [DBOS step]
    W->>PG: staleness gate — any pending seq > max_answered?
    alt newer input
      W->>W: continue loop (fuller burst)
    else clean
      W->>PG: commit response; mark drained msgs answered (txn)
      W->>R: clear active_turn
    end
  end
  C->>API: GET /conversations/{id}/messages?since=seq  (poll)
  API->>PG: return committed responses
```

**Polling delivery:** client POSTs, receives an ack, then polls `GET …?since=<seq>` until the assistant response with a higher seq appears.

---

## Output Structure

```
generic-chatbot/
  docker-compose.yml            # redis:7 service (Postgres reused from relay-postgres-1)
  pyproject.toml
  .env.example                  # ANTHROPIC_API_KEY, DATABASE_URL, REDIS_URL, SETTLE_MS, MODEL
  README.md
  src/chatbot/
    config.py                   # settings loader
    app.py                      # FastAPI app + DBOS init/launch
    api/
      routes.py                 # POST message, GET messages (poll)
      schemas.py                # pydantic request/response
    domain/
      models.py                 # Message, Conversation, TurnResult, enums
      ports.py                  # Protocols: LLMClient, ConversationStore, RedisState, TurnTriggerPolicy
    store/
      postgres_store.py         # ConversationStore impl
      schema.sql                # DDL: conversations, messages, responses
    state/
      redis_state.py            # epoch, pending buffer, dispatch_at, active_turn
    llm/
      anthropic_client.py       # LLMClient impl (non-streaming)
      fake_client.py            # FakeLLMClient (deterministic, no key)
    turn/
      trigger.py                # TurnTriggerPolicy: settle | immediate | debounce
      coalesce.py               # merge pending messages → one prompt
      workflow.py               # DBOS turn workflow (settle → drain → llm → gate → commit, loop)
    harness/
      simulate_burst.py         # CLI: hello → weather → leftoff
  tests/
    test_postgres_store.py
    test_redis_state.py
    test_llm_clients.py
    test_trigger_policy.py
    test_turn_workflow.py
    test_api.py
    test_harness_burst.py
```

The tree is a scope declaration; per-unit `**Files:**` are authoritative.

---

## Implementation Units

### Phase A — Foundation

### U1. Project scaffolding & local infrastructure
- **Goal:** A bootable service: deps, config, `chatbot` DB created, `redis:7` running, DBOS initialized against Postgres, FastAPI skeleton with a health endpoint.
- **Requirements:** Enables all downstream units; establishes the local env (new `chatbot` DB on `relay-postgres-1`; provisioned Redis).
- **Dependencies:** none.
- **Files:** `pyproject.toml`, `docker-compose.yml`, `.env.example`, `README.md`, `src/chatbot/config.py`, `src/chatbot/app.py`, `tests/test_app_boot.py`
- **Approach:** `docker-compose.yml` defines `redis:7` on `localhost:6379`; Postgres is the existing `relay-postgres-1` — `config.py` points `DATABASE_URL` at a **new `chatbot` database** (create it; do not touch `relay`). `app.py` builds the FastAPI app, initializes + launches DBOS, exposes `GET /health` (checks Postgres + Redis reachability). Config via env with sane local defaults (`SETTLE_MS=800`, `MODEL=claude-opus-4-8`).
- **Patterns to follow:** standard DBOS `DBOS(...)` + `DBOS.launch()` init; 12-factor env config.
- **Test scenarios:**
  - Happy: app starts; `GET /health` → 200 with `{postgres: ok, redis: ok}`.
  - Error: Redis down → `/health` reports redis unhealthy (non-200 or degraded flag).
  - Config: missing `DATABASE_URL` → fast, clear startup failure.
- **Verification:** `docker compose up` brings Redis up; app boots; `chatbot` DB exists; `/health` green.

### U2. Domain model & ports (interface seams)
- **Goal:** Define core types and the Protocol seams every other unit programs against.
- **Requirements:** Realizes the "compose through interfaces" constraint.
- **Dependencies:** U1.
- **Files:** `src/chatbot/domain/models.py`, `src/chatbot/domain/ports.py`, `tests/test_ports_contract.py`
- **Approach:** `models.py`: `Message{id, conversation_id, role, content, seq, status, created_at}`, `MessageStatus` enum (`pending|answered|superseded`), `Conversation`, `TurnResult`. `ports.py`: `typing.Protocol` definitions — `ConversationStore` (persist, fetch_pending, mark_answered, max_pending_seq_above, commit_response), `LLMClient` (complete), `RedisState` (incr_epoch, get_epoch, push_pending, read_pending, set_dispatch_at, get_dispatch_at, set/get/clear_active_turn), `TurnTriggerPolicy` (next_dispatch_at).
- **Patterns to follow:** structural typing via `Protocol`; keep domain pure (no I/O imports).
- **Test scenarios:**
  - Contract: a trivial fake implementing each Protocol type-checks and satisfies `isinstance`-style structural use.
  - Model: `MessageStatus` transitions are representable; `Message` ordering by `seq`.
- **Test expectation:** light contract tests only (these are types/seams, not behavior).

### Phase B — Persistence & fast-path state

### U3. Postgres `ConversationStore` + schema
- **Goal:** Durable source of truth: persist messages with a monotonic per-conversation `seq`, fetch pending, mark answered/superseded, commit responses, and answer the durable staleness query.
- **Requirements:** Backs KTD-3 (durable gate) and history persistence.
- **Dependencies:** U2.
- **Files:** `src/chatbot/store/postgres_store.py`, `src/chatbot/store/schema.sql`, `tests/test_postgres_store.py`
- **Approach:** Tables `conversations`, `messages` (unique `(conversation_id, seq)`, `status`), `responses`. `seq` assigned atomically per conversation (e.g., `INSERT ... seq = (SELECT COALESCE(MAX(seq),0)+1 ...)` under row lock, or a per-conversation counter row). `max_pending_seq_above(conv, n)` returns whether any `pending` user message has `seq > n`. `commit_response(...)` writes the response and flips drained messages to `answered` in **one transaction** (exactly-once with DBOS step boundary).
- **Patterns to follow:** parameterized SQL; one transaction for response-commit + status flip.
- **Test scenarios:**
  - Happy: inserting three messages assigns `seq` 1,2,3; `fetch_pending` returns them in order.
  - Edge: concurrent inserts to the same conversation never duplicate `seq` (unique constraint holds under parallel writes).
  - Gate: after answering seq≤3, `max_pending_seq_above(conv,3)` → false; inserting seq 4 (pending) → true.
  - Commit: `commit_response` marks exactly the drained messages answered and persists the response atomically; a rollback leaves messages still `pending`.
  - Integration: response-commit + status-flip is one transaction (partial failure leaves no half-state).
- **Verification:** store tests green against the `chatbot` DB.

### U4. Redis fast-path state
- **Goal:** Fast, disposable per-conversation coordination: epoch, pending buffer, settle deadline, active-turn tracking.
- **Requirements:** Backs KTD-4/5 trigger/coalesce; explicitly non-authoritative (KTD-3).
- **Dependencies:** U2.
- **Files:** `src/chatbot/state/redis_state.py`, `tests/test_redis_state.py`
- **Approach:** `incr_epoch` (INCR), `push_pending` (XADD/LPUSH), `read_pending`, `set_dispatch_at`/`get_dispatch_at` (push-forward: only advance the deadline), `set/get/clear_active_turn`. All keys use `{conv:id}` hash-tag form so a future Redis Cluster keeps them co-slotted (forward-compat only).
- **Patterns to follow:** single Redis client; hash-tagged keys; small Lua only if needed for push-forward atomicity.
- **Test scenarios:**
  - Happy: `incr_epoch` returns strictly increasing values per conversation.
  - Settle: `set_dispatch_at` advances the deadline on a later timestamp but never moves it backward.
  - Active-turn: set → get returns the id; clear → get returns none.
  - Resilience: operations on a missing key behave as empty (no crash); Redis loss does not corrupt correctness (durable gate is in Postgres).
- **Verification:** state tests green against the `redis:7` container.

### Phase C — LLM & trigger policy

### U5. `LLMClient` — Anthropic (non-streaming) + Fake
- **Goal:** A real Anthropic client and a deterministic fake, both behind the `LLMClient` port.
- **Requirements:** KTD-6; enables key-less testing.
- **Dependencies:** U2.
- **Files:** `src/chatbot/llm/anthropic_client.py`, `src/chatbot/llm/fake_client.py`, `tests/test_llm_clients.py`
- **Approach:** `complete(messages) -> str` (non-streaming). Anthropic client reads `ANTHROPIC_API_KEY` from env, uses `MODEL` from config, maps the coalesced burst into a single user turn (no history in v1). `FakeLLMClient` returns a deterministic string that references every input message (so coalescing is observable in assertions/harness).
- **Patterns to follow:** thin adapter; all network in one place; timeout + error mapping.
- **Test scenarios:**
  - Fake happy: given 3 messages, output deterministically references all 3.
  - Real client: builds a correct request payload (mocked HTTP) and maps the response text.
  - Error: HTTP 5xx / timeout surfaces a typed error the workflow can treat as a retriable step failure.
- **Verification:** llm tests green with no API key (fake path); real-client tests pass against mocked HTTP.

### U6. `TurnTriggerPolicy` (settle window)
- **Goal:** The trigger seam with `settle` (default), `immediate`, and `debounce` strategies.
- **Requirements:** KTD-4.
- **Dependencies:** U2, U4.
- **Files:** `src/chatbot/turn/trigger.py`, `tests/test_trigger_policy.py`
- **Approach:** `next_dispatch_at(now, last_message_at)` → deadline. `settle` = `last_message_at + window`; `immediate` = `now`; `debounce` = resets window on every message (same formula, applied per message). Default `settle`, window from `SETTLE_MS`.
- **Patterns to follow:** strategy behind the Protocol; pure/time-injected for testability.
- **Test scenarios:**
  - Settle: a single message dispatches after exactly one window; latency == window.
  - Coalesce: three messages within the window produce one dispatch deadline, not three.
  - Debounce: each new message pushes the deadline forward; quiet → dispatch.
  - Immediate: deadline == now (no added latency).
- **Verification:** policy tests green; default resolves to settle@800ms.

### Phase D — Core orchestration

### U7. DBOS turn workflow (the core)
- **Goal:** The interruption-correct engine: one short-lived workflow per burst (deduped by `conversation_id`) that settles, drains, calls the LLM, gates on staleness, and commits exactly one response — looping to absorb mid-turn arrivals.
- **Requirements:** Satisfies the canonical flow; realizes KTD-1/2/3/5.
- **Dependencies:** U3, U4, U5, U6.
- **Files:** `src/chatbot/turn/workflow.py`, `src/chatbot/turn/coalesce.py`, `tests/test_turn_workflow.py`
- **Approach:** `enqueue_turn(conv_id)` onto a DBOS queue with `deduplication_id=conv_id` (KTD-1 → at most one active turn/conversation). Workflow steps: (1) settle loop via `DBOS.sleep` until `dispatch_at` is quiet (KTD-5); (2) register `active_turn`; (3) **restart loop** (bounded, e.g. ≤5): drain pending from store + coalesce (`coalesce.py`), record `max_answered`; LLM `complete` (a `@DBOS.step`); durable gate `max_pending_seq_above(conv, max_answered)` (KTD-3) → if newer, loop; else commit response + flip statuses in one txn (a `@DBOS.transaction`), clear `active_turn`, exit; (4) after exit, if pending still non-empty (tail race), re-enqueue a fresh turn. Bounded-loop fallback: after the cap, answer the latest known burst and commit (never livelock).
- **Patterns to follow:** `@DBOS.workflow` body deterministic; all I/O in `@DBOS.step`/`@DBOS.transaction`; idempotent commit keyed by turn id.
- **Technical design:** see the sequence diagram in *High-Level Technical Design* — directional, not implementation spec.
- **Test scenarios:**
  - Happy single: one message → exactly one response referencing it.
  - **Covers the canonical flow:** hello + weather + leftoff arriving within the settle window → exactly **one** response that references all three; the other messages end `answered`, none `superseded` (coalesced before LLM).
  - Mid-LLM arrival: a message lands after settle, during the LLM step → restart loop runs again; final committed response includes it; exactly one `answered` response, superseded interim discarded.
  - No double-dispatch: two near-simultaneous enqueues for one conversation → dedup yields a single active workflow.
  - Serialization: distinct conversations process concurrently and independently.
  - Bounded loop: sustained message injection hits the cap and still commits one response (no livelock).
  - Tail race: message arriving at commit boundary is not stranded — a follow-up turn is dispatched and answers it.
  - Recovery: process crash mid-turn → DBOS recovery re-runs the workflow without duplicate commit (idempotent).
- **Verification:** workflow tests green with `FakeLLMClient`; the canonical-flow test passes deterministically.

### Phase E — Surface & verification

### U8. HTTP API (FastAPI) + polling delivery
- **Goal:** Public surface: submit a message; poll for the response.
- **Requirements:** Transport seam; polling delivery; client-supplied `conversation_id`.
- **Dependencies:** U3, U4, U7.
- **Files:** `src/chatbot/api/routes.py`, `src/chatbot/api/schemas.py`, `tests/test_api.py`
- **Approach:** `POST /conversations/{id}/messages` → persist (U3), update Redis state (U4), enqueue turn (U7), return `202 {message_id, seq}`. `GET /conversations/{id}/messages?since=<seq>` → return messages/responses with `seq > since` (poll loop). `conversation_id` is client-supplied (no auth). Wire concrete adapters at app startup behind the ports.
- **Patterns to follow:** pydantic schemas; thin routes delegating to ports; no business logic in handlers.
- **Test scenarios:**
  - Happy: POST returns 202 + ack; GET after turn returns the assistant response.
  - Burst over API: three rapid POSTs to one conversation → polling yields exactly one assistant response covering all three.
  - Poll semantics: `since` filters correctly; before the turn commits, GET returns no new assistant response.
  - Edge: unknown/new `conversation_id` is created on first POST.
  - Integration: POST → turn → GET round-trip works end-to-end with FakeLLMClient.
- **Verification:** api tests green; manual curl round-trip works.

### U9. Burst test harness (CLI)
- **Goal:** A runnable reproduction of the interruption requirement against the live API.
- **Requirements:** Demonstrates the canonical flow end-to-end.
- **Dependencies:** U8.
- **Files:** `src/chatbot/harness/simulate_burst.py`, `tests/test_harness_burst.py`
- **Approach:** CLI sends hello → weather → leftoff with configurable inter-message delays to a running instance (FakeLLMClient), then polls and asserts a single coalesced response referencing all three. A `--delay` larger than the settle window exercises the mid-LLM restart path; a small delay exercises pre-LLM coalescing.
- **Patterns to follow:** plain script using the same HTTP client; clear pass/fail output.
- **Test scenarios:**
  - Tight burst (delay < settle): exactly one response covering all three messages.
  - Spaced burst (delay > settle, < LLM time): restart path → still one final response covering all three.
  - Output: harness prints a clear PASS with the single response, or FAIL with what diverged.
- **Verification:** `python -m chatbot.harness.simulate_burst` prints PASS against a local instance.

---

## Dependency Graph

```
U1 ──► U2 ──► U3 ─┐
            └► U4 ─┤
            └► U5 ─┼─► U7 ──► U8 ──► U9
       U4 ──► U6 ──┘
```

---

## System-Wide Impact
- **New infra:** a `redis:7` container; a new `chatbot` database on the existing Postgres (the `relay` DB and `_dbos_sys` writes are additive — DBOS creates its system schema in `chatbot`).
- **Operators:** one new service process + Redis to run; health endpoint for liveness.
- **Cost:** one Claude call per committed turn (restarts discard prior calls — acceptable, UX-prioritized).

---

## Scale Levers (documented, NOT built in v1)
Pull these only when load demands; the v1 design already partitions cleanly by `conversation_id`:
1. **Postgres** is the contention ceiling (every DBOS step is a write; comfort zone ≈ a few thousand state-transitions/sec). Lever: shard the DBOS system DB / app data by `conversation_id`; put `_dbos_sys` on its own Postgres; front with PgBouncer.
2. **Redis** hot-key on a viral conversation. Lever: Redis Cluster with the already-applied `{conv:id}` hash-tags; L1 in-process cache for reads.
3. **Workers** are stateless. Lever: horizontal pod scale; DBOS queue `worker_concurrency`/`concurrency` + partitioned queues for tenant isolation.

---

## Risks & Mitigations
- **DBOS dedup tail-race** (a message arriving at the commit boundary deduped against a finishing workflow → stranded pending). *Mitigation:* post-commit pending re-check + re-enqueue (U7); verify exact dedup semantics of the pinned `dbos` version at execution time.
- **Redis durability gap** (≤1s loss on crash). *Mitigated by design:* Postgres is source of truth; the staleness gate is Postgres-based (KTD-3).
- **Restart livelock** under sustained typing. *Mitigation:* bounded loop with "answer latest and commit" fallback (U7).
- **No mid-call abort** means a discarded restart still pays one full LLM latency. *Accepted:* settle window makes this the uncommon tail; hard abort deferred.
- **Scale claim vs DBOS/Postgres ceiling:** v1 is single-instance by design; millions-concurrent needs the Scale Levers above (out of v1 scope).

---

## Deferred Implementation Notes (resolve at execution time)
- Exact `seq` assignment mechanism (row-lock vs counter row) — pick after measuring contention on `chatbot`.
- Exact DBOS queue dedup behavior (reject vs queue-behind) for the pinned version — drives the tail-race handling shape.
- Settle-loop precision (how often to re-read `dispatch_at`) — tune for UX vs Postgres sleep-churn.
- Pinned dependency versions (`dbos`, `fastapi`, `anthropic`, `redis`, `psycopg`).
