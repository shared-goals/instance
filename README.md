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
make test TEST=tests/acceptance   # HTTP acceptance tests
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

A member of the instance is a user with one agent key. The owner adds one
and passes the printed lines to the person, who passes them to an agent. A
member who exists gets a new key, and the old key stops working:

```bash
make adduser <username>
```

The address of the instance is `SG_URL=https://…` in the gitignored `.env` of
this folder, the address as a member's agent reaches it. The optional
`SG_KEY_REQUEST_URL=https://…` names the place where a visitor asks for a
key; the landing dashboard reads it from the same `.env` beside the database
and shows an «Ask for a key» link when it is set.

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

## API

Every `/api/v1` endpoint requires the `X-Agent-Key-Id` header naming an active agent key. A missing, unknown, or inactive key returns `401` with `{"detail": {"code": "invalid_agent_key"}}`.

Rules SQLite can enforce live in the schema (`models.py` is the one schema definition): foreign keys on every connection (`PRAGMA foreign_keys=ON`), `CHECK` constraints on spheres, cadences, kinds, instruction statuses, owner/visibility pairing and non-negative minutes, and a partial unique index `ux_contracts_one_active` allowing at most one active Contract per member and goal. At startup, tables built by older migrations are rebuilt once to match `models.py` in a single transaction, keeping rows by column name. A write that reaches a constraint without passing validation answers `409` (`contract_exists` on a second active Contract, else `constraint_violation`) instead of `500`.

| Method | Path          | Body / Result |
| ------ | ------------- | ------------- |
| GET    | `/api/v1/me`  | The authenticated profile: `{id, username, display_name, public_repo}`. |
| PATCH  | `/api/v1/me`  | `{"public_repo": "https://github.com/user/repo"}` → the updated profile. `max_length=512`; the value must match `^https?://\S+$` or the request is `422`. `{"public_repo": null}` clears it. |
| GET    | `/api/v1/texts` | `{"texts": [{username, display_name, public_repo}]}` — users who set a `public_repo`, ordered by username. |

`/texts` is the public text directory: it lists which user publishes from which repository, and deliberately exposes only username, display name, and repo URL — never user ids, goals, or commits. A user who has not set `public_repo` does not appear in it.

Existing databases are upgraded on boot: `create_app` adds the nullable `users.public_repo` column when it is missing (SQLite only, next to the existing commit-schema ensure step), leaving rows untouched.

A Contract says what the member's work on the goal is mostly about: `dimension` is one of `faith`, `will`, `feeling` or `mind`, and is required when a Contract is created (`POST /api/v1/goals/{goal_id}/contracts`). A member has one active Contract per goal: a second one is `409 contract_exists`. The compass shows the goal under that one sphere, and the member's Commits feed that sphere only. Old databases are upgraded on boot: each existing Contract takes one sphere of its goal, and the `goal_dimensions` table is dropped.

### Partner connectors and Instructions

| Method | Path | Body / Result |
| ------ | ---- | ------------- |
| POST | `/api/v1/partners` | `{"partner_id", "name", "description", "goal_ids": [...]}` → the partner, owned by the caller, serving one or more goals. A taken id is `409 partner_exists`; a missing goal is `404 goal_not_found`. |
| GET | `/api/v1/goals/{goal_id}/partners` | `{partners: [{partner_id, name, description}]}` → the partners of the goal for any member; the caller's own partner is left out. |
| POST | `/api/v1/contracts/{contract_id}/subscription` | `{"partner_id"}` → the member's Contract linked to that partner. One subscription per Contract (`409 subscription_exists`). |
| GET | `/api/v1/partners/{partner_id}/subscriptions` | For the partner's owner only: `{count, result: [{contract_id, member: {username, display_name, public_repo}, goal, commits}]}`. `?commits_since=<ISO time>` returns only later Commits. |
| POST | `/api/v1/contracts/{contract_id}/instructions` | For the partner's owner: `{"title", "body"}` → a `draft` Instruction for the subscribed Contract. |
| PATCH | `/api/v1/instructions/{instruction_id}` | For the partner's owner: edit a draft, or `{"status": "published"}` to publish it. |
| GET | `/api/v1/contracts/{contract_id}/instructions` | For the member: published Instructions with their status. |
| GET | `/api/v1/contracts/{contract_id}/advice` | `recommended_next_steps` are the published Instructions the member has not answered; without any, the platform's plain recommendation. |

Every write carries `"user_approved": true`. An Instruction's status is `draft` (owner only), then `published`; what the member did with it is read from the member's Commits that carry `source_ref = "instruction:<id>"`: `proposed` (nothing yet), `accepted` (a planning Commit), `completed` (a report Commit). The compass feed lists published Instructions under the member's goal as `instructions`. The partner owner's drafts are requests to the owner, not steps of a goal: the feed lists them as one top-level list `drafts`, each with its goal and its member, whatever Contracts the owner has.

## MVP Scope

The first implementation slice supports agent-facing goal creation and simple catalog search under `/api/v1`. Additional behavior should land through HTTP-level acceptance tests first.
