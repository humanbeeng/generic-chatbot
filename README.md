# generic-chatbot

An interruption-aware generic chatbot backend. When a user sends several messages
in quick succession before the agent replies (double-texting), the agent's single
response accounts for **all** pending messages — never a stale prefix, never two
replies for one burst.

**Stack:** Python · [DBOS](https://docs.dbos.dev) (durable workflow-per-turn) · Postgres
(source of truth + DBOS system DB) · FastAPI.

See [`docs/plans/`](docs/plans/) for the design plan and the key technical decisions.

## Architecture in one breath

- Each coalesced burst of user messages is one short-lived **DBOS workflow-per-turn**.
- A short **settle window** (~800 ms, UX-tuned, via DBOS's Debouncer) coalesces rapid
  bursts before the LLM call.
- An **atomic claim** in Postgres (`UPDATE … WHERE status='pending' RETURNING`) is the
  single-active-turn guard: a concurrent turn claims nothing and no-ops, so exactly one
  response is committed per burst. A bounded restart loop absorbs messages that arrive
  mid-turn. Postgres is the only source of truth; DBOS provides durability + the trigger.

## Local setup

Prerequisites: `uv`, Docker (colima), and the existing `relay-postgres-1` Postgres
container on `localhost:5432`.

```bash
# 1. Create the dedicated database (one-time)
docker exec relay-postgres-1 psql -U relay -c "CREATE DATABASE chatbot"

# 2. Install dependencies
uv sync

# 3. Configure
cp .env.example .env   # fill ANTHROPIC_API_KEY for real LLM calls; leave empty to use the fake

# 4. Run the API
uv run uvicorn --factory chatbot.app:create_app --reload

# 5. Chat interactively (type fast / multi-line to double-text the agent)
uv run python -m chatbot.harness.chat

# ...or reproduce the scripted interruption flow (hello -> weather -> leftoff)
uv run python -m chatbot.harness.simulate_burst
```

### Makefile shortcuts

```bash
make setup   # uv sync + create chatbot DB
make run     # create DB if needed + run the API (reads .env for the LLM key)
make chat    # interactive chat CLI against the running server
make sim     # double-text burst harness (DELAY=1.2 exercises the restart path)
make stop    # kill the server
```

## Tests

```bash
uv run pytest
```

Tests use a deterministic `FakeLLMClient` and require the `chatbot` Postgres DB.

## Scope (v1)

In: double-text coalescing, cancel-and-restart, per-conversation serialization,
DBOS workflow-per-turn, HTTP API with polling.

Out: streaming, tool-calling, long-term memory/history-replay, multi-tenancy, auth,
voice, frontend. Scale levers (Postgres sharding by `conversation_id`, isolating the
DBOS system DB) are documented in the plan but not built in v1.
