# AGENTS.md — working rules for the Shared Goals instance

This repository is the platform instance: a JSON REST API under `/api/v1` with SQLite persistence and agent-key authentication. `shared-goals/prd` is the product source of truth; this repository holds the implementation, its tests and the technical plan (`PLAN.md`).

## Stack

- Language / runtime: Python 3.11+, FastAPI, SQLAlchemy, SQLite
- Package manager: uv (project and dev group in `pyproject.toml`)
- Run / check / lint commands: `make run` (local API), `make test TEST=<path>` (focused tests), `make check` (Ruff lint and all tests — run before every commit), `make format`
- Owner: the project owner runs the live instance and deploys it; the agent does not restart the live service without an explicit order
- Justified deviations from the skeleton: none

## Conventions

- Follow DRY, KISS and YAGNI; prefer a single clear code path over layered fallback logic.
- Acceptance first: write or update an HTTP-level acceptance test under `tests/acceptance/` before the implementation, and see it fail before it passes.
- Keep the API agent-first and JSON REST-first; no messenger-specific flows, leaderboards, streaks or reminders unless `shared-goals/prd` changes first.
- Every write carries `"user_approved": true`: the agent sends it only after the person agreed.
- Do not add backward-compatibility shims unless explicitly requested. Schema changes of existing SQLite databases are startup migrations next to `_ensure_commit_schema`; they must be idempotent and covered by `tests/test_migration.py`.
- Never commit, print, or paste secrets; agent keys live in env files outside git.
- Commits: `<type>: <summary>` — lowercase type, imperative mood, ≤72 chars, no trailing punctuation.
- Publishing (push, public PRs, releases) is executed by the project owner, not the agent, unless explicitly instructed otherwise.
- Before claiming done, run `make check` — self-reported success without verification is not done.
- No local details (host names, paths, account names) in this public repository.

## Live Service Operations

- Diagnose before acting: read the evidence (logs, API answers) and attribute the failing layer first.
- Propose options with trade-offs and wait for the owner's decision; never run irreversible steps (restarts, schema changes of the live database) on your own.
- Back up the database before a deployment that includes a migration, and verify through the real path (an authenticated API call) after it.

## Memory

For Shared Goals development tasks, recall project memory with tags `project:sg` and `scope:dev` before acting and retain one durable memory for accepted decisions. Never retain secrets, private notes, routine logs or terminal output. When memory conflicts with this repository, the repository wins.
