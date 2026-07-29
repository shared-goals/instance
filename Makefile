.DEFAULT_GOAL := help

.PHONY: help acceptance test lint format check run

PYTEST ?= uv run --project . --group dev python -m pytest
RUFF ?= uv run --project . --group dev python -m ruff
UVICORN ?= uv run --project . python -m uvicorn
TEST ?= tests

SG ?= prod
RUN_HOST ?= 0.0.0.0
RUN_PORT ?= 8016

ifeq ($(SG),dev)
RUN_ENV = SHARED_GOALS_ENABLE_SEED_ENDPOINT=1 SHARED_GOALS_MVP_SEED_FILE=$(abspath $(SEED_FILE))
else
RUN_ENV =
endif

SEED_FILE ?= seed.json

help:
	@printf "Shared Goals instance targets:\n"
	@printf "  make acceptance        Run HTTP acceptance tests\n"
	@printf "  make test              Run all tests, or TEST=path for one slice\n"
	@printf "  make lint              Run Ruff lint checks\n"
	@printf "  make format            Format Python code with Ruff\n"
	@printf "  make check             Run the commit-gate validation\n"
	@printf "  make run               Start the API server (SG selects the default port; dev run enables seed endpoint)\n"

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
	$(RUN_ENV) $(UVICORN) shared_goals_instance.app:create_app --factory --reload --host "$(RUN_HOST)" --port "$(RUN_PORT)"
