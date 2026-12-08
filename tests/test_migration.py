"""Migration tests: `create_app` upgrades an old SQLite schema in place.

Old databases predate `users.public_repo`. `create_app` must add the column
without touching existing rows — the ALTER lives next to the commit-schema
ensure step, not in `Base.metadata.create_all` (which never alters tables).

Every engine opened here is disposed explicitly: `filterwarnings = error` turns
the ResourceWarning of a GC'd sqlite connection into a test error.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from shared_goals_instance.app import create_app

OLD_USER_ROW_ID = "00000000-0000-4000-8000-0000000000dd"


@contextmanager
def _engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url)
    try:
        yield engine
    finally:
        engine.dispose()


def _open_client(database_url: str) -> TestClient:
    """TestClient for an app that is never started by a fixture.

    The migration under test is committed inside create_app, before any request,
    so these tests build the app themselves. Entering the returned client runs
    the app lifespan, which disposes that engine on exit.
    """
    return TestClient(create_app(database_url=database_url))


def _create_old_schema_database(path) -> str:
    """Build a users table as it was before public_repo existed."""
    database_url = f"sqlite:///{path}"
    with _engine(database_url) as engine, engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE users (
                    id VARCHAR NOT NULL,
                    username VARCHAR NOT NULL,
                    display_name VARCHAR NOT NULL,
                    created_at DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE (username)
                )
                """
            )
        )
        connection.execute(
            text(
                "INSERT INTO users (id, username, display_name, created_at)"
                " VALUES (:id, :username, :display_name, :created_at)"
            ),
            {
                "id": OLD_USER_ROW_ID,
                "username": "legacy",
                "display_name": "legacy (old row)",
                "created_at": datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC).isoformat(),
            },
        )
    return database_url


def _user_columns(database_url: str) -> set[str]:
    with _engine(database_url) as engine, engine.connect() as connection:
        return {
            row[1] for row in connection.execute(text("PRAGMA table_info(users)"))
        }


def test_create_app_adds_public_repo_column_to_old_users_table(tmp_path):
    database_url = _create_old_schema_database(tmp_path / "legacy.db")

    # Precondition: the old schema really has no public_repo column.
    assert "public_repo" not in _user_columns(database_url)

    with _open_client(database_url):
        pass

    assert "public_repo" in _user_columns(database_url)
    with _engine(database_url) as engine:
        with Session(engine) as session:
            row = session.execute(
                text(
                    "SELECT username, display_name, public_repo"
                    " FROM users WHERE id = :id"
                ),
                {"id": OLD_USER_ROW_ID},
            ).one()
            # The pre-existing row survived the migration and reads as NULL.
            assert row == ("legacy", "legacy (old row)", None)


def test_create_app_is_idempotent_on_already_migrated_database(tmp_path):
    database_url = _create_old_schema_database(tmp_path / "legacy2.db")

    # Every app created here is given its own entered lifespan: an un-entered
    # TestClient leaves its pooled sqlite connection to GC, and
    # `filterwarnings = error` turns that ResourceWarning into a failure.
    first = _open_client(database_url)
    second = _open_client(database_url)
    # The second create_app saw the column already present, so the ensure step
    # was a no-op: the column count and the legacy row prove that.
    with first, second:
        pass

    assert "public_repo" in _user_columns(database_url)
    with _engine(database_url) as engine:
        with Session(engine) as session:
            rows = session.execute(
                text("SELECT id FROM users WHERE username = 'legacy'")
            ).all()
            repo_values = session.execute(
                text("SELECT public_repo FROM users WHERE username = 'legacy'")
            ).all()
    # The rerun neither duplicated nor lost the legacy row.
    assert len(rows) == 1
    assert repo_values == [(None,)]


def test_new_database_from_metadata_has_public_repo(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'fresh.db'}"

    with _open_client(database_url):
        pass

    # create_all already carries the column; the ensure step must be a no-op.
    assert "public_repo" in _user_columns(database_url)


def test_legacy_row_keeps_its_timestamp_through_migration(tmp_path):
    database_url = _create_old_schema_database(tmp_path / "legacy_timestamp.db")

    with _open_client(database_url):
        pass

    with _engine(database_url) as engine:
        with Session(engine) as session:
            created_at = session.execute(
                text("SELECT created_at FROM users WHERE id = :id"),
                {"id": OLD_USER_ROW_ID},
            ).scalar_one()
    assert str(created_at).startswith("2025-01-02T03:04:05")
