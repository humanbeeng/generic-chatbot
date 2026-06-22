# generic-chatbot

An interruption-aware generic chatbot backend. When a user sends several messages
in quick succession before the agent replies (double-texting), the agent's single
response accounts for **all** pending messages — never a stale prefix, never two
replies for one burst.

**Stack:** Python · [DBOS](https://docs.dbos.dev) (durable workflow-per-turn) · Postgres
(source of truth + DBOS system DB) · Redis (fast-path coordination) · FastAPI.

See [`docs/plans/`](docs/plans/) for the design plan and the key technical decisions.

## Architecture in one breath

- Each coalesced burst of user messages is one short-lived **DBOS workflow-per-turn**,
  deduplicated by `conversation_id` (at most one active turn per conversation).
- A short **settle window** (~800 ms, UX-tuned) coalesces rapid bursts before the LLM call.
- A **durable staleness gate** (Postgres message-seq comparison) guarantees exactly one
  logical response per burst; a bounded restart loop absorbs messages that arrive mid-turn.
- Redis holds disposable fast-path state (epoch, pending buffer, settle deadline,
  active-turn id); Postgres is the source of truth.

## Local setup

Prerequisites: `uv`, Docker (colima), and the existing `relay-postgres-1` Postgres
container on `localhost:5432`.

```bash
# 1. Create the dedicated database (one-time)
docker exec relay-postgres-1 psql -U relay -c "CREATE DATABASE chatbot"

# 2. Start Redis
docker compose up -d redis

# 3. Install dependencies
uv sync

# 4. Configure
cp .env.example .env   # fill ANTHROPIC_API_KEY for real LLM calls; leave empty to use the fake

# 5. Run the API
uv run uvicorn --factory chatbot.app:create_app --reload

# 6. Chat interactively (type fast / multi-line to double-text the agent)
uv run python -m chatbot.harness.chat

# ...or reproduce the scripted interruption flow (hello -> weather -> leftoff)
uv run python -m chatbot.harness.simulate_burst
```

### Makefile shortcuts

```bash
make setup   # uv sync + create chatbot DB
make run     # bring up infra + run the API (reads .env for the LLM key)
make chat    # interactive chat CLI against the running server
make sim     # double-text burst harness (DELAY=1.2 exercises the restart path)
make stop    # kill the server;  make clean tears down Redis too
```

## Tests

```bash
uv run pytest
```

Tests use a deterministic `FakeLLMClient` and require the `chatbot` Postgres DB and
the Redis container to be running.

## Scope (v1)

In: double-text coalescing, cancel-and-restart, per-conversation serialization,
DBOS workflow-per-turn, HTTP API with polling.

Out: streaming, tool-calling, long-term memory/history-replay, multi-tenancy, auth,
voice, frontend. Scale levers (Postgres sharding, Redis Cluster) are documented in the
plan but not built in v1.
