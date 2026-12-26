# Race / drivers to replay. SPEED=0 means "as fast as possible", SPEED=10 is 10x race time.
SESSION ?= 9590
DRIVERS ?= 16,81
SPEED   ?= 0
export HOST_UID := $(shell id -u)
export HOST_GID := $(shell id -g)
COMPOSE = docker compose
RUN = $(COMPOSE) run --rm


.PHONY: eval-prompts eval-grade eval-trace live demo up fetch replay status chaos bench test test-unit test-integration lint accept down clean

demo: up fetch replay status
	@echo "Dashboard: http://localhost:3001/d/f1-compare"

up:
	$(COMPOSE) up -d --build --wait kafka db consumer prometheus grafana
	$(COMPOSE) exec -T db psql -q -U f1 -d f1 -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/10-init.sql

fetch:
	@mkdir -p data
	$(RUN) fetch python -m f1tp.fetch --session $(SESSION) --drivers $(DRIVERS)

replay:
	$(RUN) replay python -m f1tp.replay --session $(SESSION) --drivers $(DRIVERS) --speed $(SPEED)

status:
	$(RUN) status

# Pit wall web app. Replay is controlled from the page; starting it clears this session's rows.
live: up
	$(MAKE) fetch DRIVERS=all
	SESSION_KEY=$(SESSION) $(COMPOSE) up -d --wait --force-recreate web
	@echo "Pit wall: http://localhost:8050"

# Agent evaluation without an API: write prompts, paste them into chats, grade the replies
eval-prompts: .venv
	SESSION_KEY=$(SESSION) .venv/bin/python -m f1tp.agent.evaluate prompts

eval-grade: .venv
	SESSION_KEY=$(SESSION) .venv/bin/python -m f1tp.agent.evaluate grade

# Did the MCP agent's evidence come from its tools? Reads the runs recorded in data/traces
eval-trace: .venv
	.venv/bin/python -m f1tp.agent.trace

# Phase 1 acceptance: replaying twice must not change row counts
accept: up fetch
	./scripts/accept.sh $(SESSION) $(DRIVERS)

.venv: requirements-dev.txt
	python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt && touch .venv

# Phase 2 acceptance: kill/restart consumers and stop the database mid-stream (synthetic data)
chaos: .venv
	.venv/bin/python -m scripts.chaos

# Throughput and latency on synthetic data, written to docs/benchmark-results.md
bench:
	$(COMPOSE) build consumer
	$(COMPOSE) stop consumer
	BENCH_HOST="$$(sysctl -n machdep.cpu.brand_string 2>/dev/null || uname -m), $$(pmset -g batt 2>/dev/null | head -1 | cut -d\' -f2)" \
		$(RUN) -e BENCH_HOST bench
	$(COMPOSE) up -d consumer

lint: .venv
	.venv/bin/ruff check . && .venv/bin/ruff format --check .

test-unit: .venv
	.venv/bin/pytest -m "not integration"

test-integration: .venv
	$(COMPOSE) up -d --build --wait kafka db
	.venv/bin/pytest -m integration

test: test-unit test-integration

down:
	$(COMPOSE) down

# Deletes this project's volumes (database and Kafka log)
clean:
	$(COMPOSE) --profile tools down -v
