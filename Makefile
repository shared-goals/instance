.DEFAULT_GOAL := help

.PHONY: help acceptance test lint format check run seed

PYTEST ?= uv run --project . --group dev python -m pytest
RUFF ?= uv run --project . --group dev python -m ruff
UVICORN ?= uv run --project . python -m uvicorn
TEST ?= tests
API_BASE_URL ?= http://127.0.0.1:8000
AGENT_KEY_ID ?= test-agent-key
SEED_FILE ?= seed.json
SEED_FORCE ?= 0
export SHARED_GOALS_MVP_SEED_FILE := $(abspath $(SEED_FILE))
API_URL_NO_SCHEME := $(patsubst https://%,%,$(patsubst http://%,%,$(API_BASE_URL)))
API_HOST_PORT := $(firstword $(subst /, ,$(API_URL_NO_SCHEME)))
API_HOST := $(if $(findstring :,$(API_HOST_PORT)),$(firstword $(subst :, ,$(API_HOST_PORT))),$(if $(API_HOST_PORT),$(API_HOST_PORT),127.0.0.1))
API_PORT := $(if $(findstring :,$(API_HOST_PORT)),$(word 2,$(subst :, ,$(API_HOST_PORT))),8000)
GOALS_URL := $(API_BASE_URL)/api/v1/goals
SEED_URL := $(API_BASE_URL)/api/v1/admin/seed-mvp

help:
	@printf "Shared Goals instance targets:\n"
	@printf "  make acceptance        Run HTTP acceptance tests\n"
	@printf "  make test              Run all tests, or TEST=path for one slice\n"
	@printf "  make lint              Run Ruff lint checks\n"
	@printf "  make format            Format Python code with Ruff\n"
	@printf "  make check             Run the commit-gate validation\n"
	@printf "  make run               Start the local API server\n"
	@printf "  make seed              Seed MVP data into a running API (asks for confirmation; use SEED_FORCE=1 to skip)\n"

acceptance:
	@printf "Running HTTP acceptance tests...\n"
	$(PYTEST) -q tests/acceptance

test:
	@printf "Running tests: $(TEST)\n"
	$(PYTEST) -q $(TEST)

lint:
	@printf "Running Ruff lint checks...\n"
	$(RUFF) check .

format:
	@printf "Formatting Python code with Ruff...\n"
	$(RUFF) check --fix .
	$(RUFF) format .

check: lint
	@printf "Running commit-gate checks...\n"
	$(PYTEST) -q tests

run:
	$(UVICORN) shared_goals_instance.app:create_app --factory --reload --host "$(API_HOST)" --port "$(API_PORT)"

seed:
	@set -e; \
	if [ "$(SEED_FORCE)" != "1" ]; then \
		if [ ! -t 0 ]; then \
			echo "Refusing to seed without confirmation in non-interactive mode. Use SEED_FORCE=1 to proceed."; \
			exit 1; \
		fi; \
		printf 'Seed running API from %s? [y/N] ' "$(SEED_FILE)"; \
		read answer; \
		case "$$answer" in \
			y|Y|yes|YES) ;; \
			*) echo "Seed cancelled."; exit 1 ;; \
		esac; \
	fi; \
	echo "Checking API readiness at $(GOALS_URL)"; \
	curl -sSf "$(GOALS_URL)" >/dev/null; \
	echo "Seeding MVP data from $(SEED_FILE)"; \
	curl -sSf -X POST "$(SEED_URL)" -H "X-Agent-Key-Id: $(AGENT_KEY_ID)" >/dev/null; \
	echo "Seed complete."
