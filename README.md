# Shared Goals Instance

Shared Goals platform instance: FastAPI backend, SQLite persistence, read-only web UI later, and JSON REST API for agents.

## Shared Goals Repository Map

> [!NOTE]
> Read the repositories in this order when you need the whole system context:
>
> 1. [shared-goals/prd](https://github.com/shared-goals/prd) — product decisions, acceptance criteria, implementation contract, history, and research.
> 2. [shared-goals/instance](https://github.com/shared-goals/instance) — platform API, persistence, authentication, and backend tests.
> 3. [shared-goals/skill](https://github.com/shared-goals/skill) — Hermes skill set and local client connector for agents.
> 4. [shared-goals/text-forge](https://github.com/shared-goals/text-forge) — Markdown tooling, Obsidian helpers, publishing, inventory, and Hindsight projection.
> 5. [bongiozzo/whattodo](https://github.com/bongiozzo/whattodo) — the reference public WTD Markdown text and laptop operator workflow; a fork publishes its own site and the flow stays the same.
>
> The canonical component map lives in `shared-goals/prd`.

This repository owns the backend API and persistence; start implementation from the acceptance scenarios and the backend contract in `shared-goals/prd`.

## Development

Use the Makefile targets for the local development flow:

```bash
make acceptance
make lint
make test
make check
```

Shared Goals environments are selected with `SG`:

```bash
make run                # SG=prod by default, runs the instance on the prod port
SG=prod make run        # explicit prod run on the current machine
SG=dev make run         # dev run on 0.0.0.0:8016
```

Service lifecycle targets are prod-only:

```bash
make install-service
make start
make restart
make stop
```

`make install-service` installs the system service unit and a sudoers rule for passwordless service operations on that unit. After that, `make start`, `make stop`, and `make restart` use `sudo -n` for the service commands.

The instance repo Makefile is prod-first, and `make run` uses only server bind settings. On `SG=dev`, the server enables the seed endpoint and points it at the repo `seed.json`. Trigger seeding from your client-side workflow with `SG=dev`.

Authentication is KISS for MVP: agent keys live in the database and point to a user. The dev bootstrap path creates a default development user and agent key record automatically, so local development flows work without extra setup.

For a focused TDD loop, pass a specific file or test:

```bash
make test TEST=tests/acceptance/test_agent_goal_flow.py
```

Run the local API:

```bash
make run
```

TDD flow: write or update the HTTP acceptance test first, run the focused target and see it fail, implement the smallest behavior, rerun the same target, then run `make check` before committing. Use `make format` for mechanical Python formatting.

## MVP Scope

The first implementation slice supports agent-facing goal creation and simple catalog search under `/api/v1`. Additional behavior should land through HTTP-level acceptance tests first.
