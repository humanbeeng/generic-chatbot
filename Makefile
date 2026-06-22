# generic-chatbot — common dev tasks.
# Usage: `make help`

PORT ?= 8099
BASE_URL ?= http://localhost:$(PORT)
PG_CONTAINER ?= relay-postgres-1
DELAY ?= 0.2

.DEFAULT_GOAL := help
.PHONY: help setup db redis infra run chat sim test stop clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

setup: ## Install deps and create the chatbot database
	uv sync
	@$(MAKE) db

db: ## Create the `chatbot` Postgres database (idempotent)
	@docker exec $(PG_CONTAINER) psql -U relay -tc "SELECT 1 FROM pg_database WHERE datname='chatbot'" \
		| grep -q 1 && echo "chatbot DB exists" \
		|| docker exec $(PG_CONTAINER) psql -U relay -c "CREATE DATABASE chatbot"

redis: ## Start the Redis container
	docker compose up -d redis

infra: redis db ## Bring up all local infra (Redis + DB)

run: infra ## Run the API server (reads .env for LLM provider/key)
	uv run uvicorn --factory chatbot.app:create_app --port $(PORT) --reload

chat: ## Interactive chat CLI against a running server (make run first)
	uv run python -m chatbot.harness.chat --base-url $(BASE_URL)

sim: ## Run the double-text burst harness (override DELAY=1.2 for the restart path)
	uv run python -m chatbot.harness.simulate_burst --base-url $(BASE_URL) --delay $(DELAY)

test: ## Run the test suite
	uv run pytest

stop: ## Kill a server bound to $(PORT)
	@lsof -ti :$(PORT) | xargs kill -9 2>/dev/null && echo "stopped" || echo "nothing on :$(PORT)"

clean: ## Stop the server and tear down Redis
	@$(MAKE) stop
	docker compose down
