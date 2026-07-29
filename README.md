# Shared Goals Instance

Shared Goals platform instance: FastAPI backend, SQLite persistence, read-only web UI later, and JSON REST API for agents.

The PRD source of truth lives in `shared-goals/prd`. Start implementation from the acceptance scenarios and backend contract there.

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

Service lifecycle targets are prod-only and support two scopes:

```bash
make start SERVICE_SCOPE=system   # system service (default)
make restart SERVICE_SCOPE=system
make stop SERVICE_SCOPE=system

make start SERVICE_SCOPE=user     # user service (no root install path)
make restart SERVICE_SCOPE=user
make stop SERVICE_SCOPE=user
```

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
