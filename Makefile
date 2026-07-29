.DEFAULT_GOAL := help

.PHONY: help acceptance test lint format check run install-service start stop restart

PYTEST ?= uv run --project . --group dev python -m pytest
RUFF ?= uv run --project . --group dev python -m ruff
UVICORN ?= uv run --project . python -m uvicorn
TEST ?= tests

SG ?= prod
RUN_HOST ?= 0.0.0.0
RUN_PORT ?= 8016
SG_SERVICE ?= sg
SG_SERVICE_SCOPE ?= system

ifeq ($(SG_SERVICE_SCOPE),user)
SG_SERVICE_UNIT ?= $(HOME)/.config/systemd/user/$(SG_SERVICE).service
SYSTEMCTL := systemctl --user
SERVICE_WANTED_BY := default.target
else
SG_SERVICE_UNIT ?= /etc/systemd/system/$(SG_SERVICE).service
SYSTEMCTL := systemctl
SERVICE_WANTED_BY := multi-user.target
endif

ifeq ($(SG),dev)
RUN_ENV = SHARED_GOALS_ENABLE_SEED_ENDPOINT=1 SHARED_GOALS_MVP_SEED_FILE=$(abspath $(SEED_FILE))
else
RUN_ENV =
endif

SEED_FILE ?= seed.json

define require_prod_service_mode
	@if [ "$(SG)" != "prod" ]; then \
		echo "This target is prod-only. Use SG=prod."; \
		exit 1; \
	fi
endef

define require_supported_service_scope
	@if [ "$(SG_SERVICE_SCOPE)" != "system" ] && [ "$(SG_SERVICE_SCOPE)" != "user" ]; then \
		echo "SG_SERVICE_SCOPE must be 'system' or 'user'."; \
		exit 1; \
	fi
endef

define require_systemctl
	@if ! command -v systemctl >/dev/null 2>&1; then \
		echo "systemctl is required for service management targets."; \
		exit 1; \
	fi
endef

help:
	@printf "Shared Goals instance targets:\n"
	@printf "  make acceptance        Run HTTP acceptance tests\n"
	@printf "  make test              Run all tests, or TEST=path for one slice\n"
	@printf "  make lint              Run Ruff lint checks\n"
	@printf "  make format            Format Python code with Ruff\n"
	@printf "  make check             Run the commit-gate validation\n"
	@printf "  make run               Start the API server (SG selects the default port; dev run enables seed endpoint)\n"
	@printf "  make install-service   Install and enable service unit (prod only, SG_SERVICE_SCOPE=system|user)\n"
	@printf "  make start             Start service (prod only, SG_SERVICE_SCOPE=system|user)\n"
	@printf "  make stop              Stop service (prod only, SG_SERVICE_SCOPE=system|user)\n"
	@printf "  make restart           Restart service (prod only, SG_SERVICE_SCOPE=system|user)\n"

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

install-service:
	$(require_prod_service_mode)
	$(require_supported_service_scope)
	$(require_systemctl)
	@set -e; \
	if [ "$(SG_SERVICE_SCOPE)" = "system" ] && [ "$$(id -u)" -ne 0 ]; then \
		echo "install-service must run as root."; \
		exit 1; \
	fi; \
	if [ "$(SG_SERVICE_SCOPE)" = "user" ]; then \
		mkdir -p "$$(dirname "$(SG_SERVICE_UNIT)")"; \
	fi; \
	printf '%s\n' \
		'[Unit]' \
		'Description=Shared Goals Instance API' \
		'After=network-online.target' \
		'Wants=network-online.target' \
		'' \
		'[Service]' \
		'Type=simple' \
		'WorkingDirectory=$(CURDIR)' \
		'ExecStart=/usr/bin/env bash -lc '\''cd "$(CURDIR)" && uv run --project . python -m uvicorn shared_goals_instance.app:create_app --factory --host 0.0.0.0 --port $(RUN_PORT)'\''' \
		'Restart=always' \
		'RestartSec=5' \
		'Environment=SG=prod' \
		'' \
		'[Install]' \
		'WantedBy=$(SERVICE_WANTED_BY)' \
		> "$(SG_SERVICE_UNIT)"
	$(SYSTEMCTL) daemon-reload
	$(SYSTEMCTL) enable "$(SG_SERVICE)"

start:
	$(require_prod_service_mode)
	$(require_supported_service_scope)
	$(require_systemctl)
	@if ! $(SYSTEMCTL) list-unit-files --type=service | awk '{print $$1}' | grep -Fxq "$(SG_SERVICE).service"; then \
		echo "Service $(SG_SERVICE).service not found. Installing..."; \
		$(MAKE) install-service SG=prod SG_SERVICE="$(SG_SERVICE)" RUN_PORT="$(RUN_PORT)" SG_SERVICE_SCOPE="$(SG_SERVICE_SCOPE)"; \
	fi
	$(SYSTEMCTL) start "$(SG_SERVICE)"

stop:
	$(require_prod_service_mode)
	$(require_supported_service_scope)
	$(require_systemctl)
	$(SYSTEMCTL) stop "$(SG_SERVICE)"

restart:
	$(require_prod_service_mode)
	$(require_supported_service_scope)
	$(require_systemctl)
	$(SYSTEMCTL) restart "$(SG_SERVICE)"
