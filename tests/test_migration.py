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

from shared_goals_instance.app import BOOTSTRAP_USER_ID, create_app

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
        return {row[1] for row in connection.execute(text("PRAGMA table_info(users)"))}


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


def _create_old_sphere_schema_database(path) -> str:
    """Build goals, goal_dimensions and contracts as they were before the sphere
    moved to the Contract: no `contracts.dimension`, spheres on the goal."""
    database_url = f"sqlite:///{path}"
    with _engine(database_url) as engine, engine.begin() as connection:
        for statement in (
            """
            CREATE TABLE goals (
                id VARCHAR NOT NULL PRIMARY KEY,
                title VARCHAR NOT NULL,
                description VARCHAR NOT NULL,
                visibility VARCHAR NOT NULL,
                instance_id VARCHAR NOT NULL,
                moderation_status VARCHAR NOT NULL,
                created_at DATETIME NOT NULL
            )
            """,
            """
            CREATE TABLE goal_dimensions (
                goal_id VARCHAR NOT NULL,
                dimension VARCHAR NOT NULL,
                PRIMARY KEY (goal_id, dimension)
            )
            """,
            """
            CREATE TABLE contracts (
                id VARCHAR NOT NULL PRIMARY KEY,
                goal_id VARCHAR NOT NULL,
                user_id VARCHAR NOT NULL,
                cadence VARCHAR NOT NULL,
                time_minutes INTEGER,
                is_active BOOLEAN NOT NULL,
                created_at DATETIME NOT NULL
            )
            """,
        ):
            connection.execute(text(statement))
        created_at = datetime(2025, 2, 3, 4, 5, 6, tzinfo=UTC).isoformat()
        for goal_id in ("g-two-spheres", "g-one-sphere"):
            connection.execute(
                text(
                    "INSERT INTO goals VALUES (:id, :title, 'd', 'personal',"
                    " 'default', 'approved', :created_at)"
                ),
                {"id": goal_id, "title": goal_id, "created_at": created_at},
            )
        for goal_id, dimension in (
            ("g-two-spheres", "will"),
            ("g-two-spheres", "faith"),
            ("g-one-sphere", "mind"),
        ):
            connection.execute(
                text("INSERT INTO goal_dimensions VALUES (:goal_id, :dimension)"),
                {"goal_id": goal_id, "dimension": dimension},
            )
        for contract_id, goal_id in (
            ("c-two", "g-two-spheres"),
            ("c-one", "g-one-sphere"),
        ):
            connection.execute(
                text(
                    "INSERT INTO contracts VALUES (:id, :goal_id, 'u', 'weekly',"
                    " 30, 1, :created_at)"
                ),
                {"id": contract_id, "goal_id": goal_id, "created_at": created_at},
            )
    return database_url


def _contract_dimensions(database_url: str) -> dict[str, str | None]:
    with _engine(database_url) as engine, engine.connect() as connection:
        return dict(
            connection.execute(text("SELECT id, dimension FROM contracts")).all()
        )


def _table_names(database_url: str) -> set[str]:
    with _engine(database_url) as engine, engine.connect() as connection:
        return {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }


def test_create_app_moves_goal_spheres_onto_contracts(tmp_path):
    database_url = _create_old_sphere_schema_database(tmp_path / "old-spheres.db")
    with _engine(database_url) as engine, engine.connect() as connection:
        old_columns = {
            row[1] for row in connection.execute(text("PRAGMA table_info(contracts)"))
        }
    # Precondition: the old schema keeps spheres on the goal only.
    assert "dimension" not in old_columns
    assert "goal_dimensions" in _table_names(database_url)

    with _open_client(database_url):
        pass

    # Each Contract took one sphere of its goal (the alphabetically first), and
    # the goal's sphere table is gone.
    assert _contract_dimensions(database_url) == {
        "c-two": "faith",
        "c-one": "mind",
    }
    assert "goal_dimensions" not in _table_names(database_url)


def test_sphere_migration_is_idempotent(tmp_path):
    database_url = _create_old_sphere_schema_database(tmp_path / "old-spheres-2.db")
    first = _open_client(database_url)
    second = _open_client(database_url)
    with first, second:
        pass

    assert _contract_dimensions(database_url) == {"c-two": "faith", "c-one": "mind"}


def test_fresh_database_has_no_goal_dimensions_table(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'fresh-spheres.db'}"
    with _open_client(database_url):
        pass

    assert "goal_dimensions" not in _table_names(database_url)


def test_create_app_adds_the_partner_profile_to_an_old_partners_table(tmp_path):
    database_url = _create_old_schema_database(tmp_path / "legacy.db")
    with _engine(database_url) as engine:
        with engine.begin() as connection:
            columns = {
                row[1]
                for row in connection.execute(text("PRAGMA table_info(partners)"))
            }
    assert not {"name", "description"} & columns

    with _open_client(database_url):
        pass
    with _open_client(database_url):
        pass

    with _engine(database_url) as engine:
        with engine.begin() as connection:
            columns = {
                row[1]
                for row in connection.execute(text("PRAGMA table_info(partners)"))
            }
            tables = set(
                connection.execute(text("select name from sqlite_master")).scalars()
            )
    assert {"name", "description"} <= columns
    assert "partner_goals" in tables


def _goal_scopes(database_url: str) -> list[tuple]:
    """Every goal's surrogate key, id, owner and visibility after a rebuild."""
    with _engine(database_url) as engine, engine.begin() as connection:
        return connection.execute(
            text("SELECT row_id, id, owner_user_id, visibility FROM goals")
        ).all()


def test_goal_scope_migration_scopes_private_goals(tmp_path):
    """An old goals table keyed by id alone is rebuilt: every goal gets a
    surrogate row, a personal goal moves into the bootstrap user's scope, and
    contracts are repointed at the surrogate key."""
    database_url = _create_old_sphere_schema_database(tmp_path / "old-scope.db")
    # The context disposes the app's engine, as the service's lifespan does.
    with TestClient(create_app(database_url=database_url)):
        pass

    goals = _goal_scopes(database_url)
    with _engine(database_url) as engine, engine.begin() as connection:
        orphans = connection.execute(
            text(
                "SELECT c.id FROM contracts c LEFT JOIN goals g "
                "ON g.row_id = c.goal_row_id WHERE g.row_id IS NULL"
            )
        ).all()
        indexes = {
            row[1] for row in connection.execute(text("PRAGMA index_list(goals)"))
        }

    by_id = {goal_id: (owner, visibility) for _, goal_id, owner, visibility in goals}
    assert by_id["g-two-spheres"] == (BOOTSTRAP_USER_ID, "personal")
    assert by_id["g-one-sphere"] == (BOOTSTRAP_USER_ID, "personal")
    # One surrogate key per goal: the id alone is not the key anymore.
    assert len({row_id for row_id, *_ in goals}) == len(goals)
    assert {"ux_goals_public_id", "ux_goals_private_scope"} <= indexes
    assert orphans == []


def test_goal_scope_migration_keeps_a_dangling_contract(tmp_path):
    """A contract whose goal no longer exists must not stop the boot: the
    repoint has nothing to map, so it is skipped and the row is renamed."""
    database_url = _create_old_sphere_schema_database(tmp_path / "old-dangling.db")
    with _engine(database_url) as engine, engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO contracts VALUES ('c-dangling', 'g-gone', 'u',"
                " 'weekly', 30, 1, :created_at)"
            ),
            {"created_at": "2025-02-03T04:05:06+00:00"},
        )
        # No contract names a goal that exists: the repoint list is empty.
        # Distinct user_ids keep this fixture out of the separate one-active
        # contract per member and goal rule; it tests orphan rows only.
        connection.execute(
            text(
                "UPDATE contracts SET goal_id = 'g-gone',"
                " user_id = 'u-' || id"
            )
        )

    with TestClient(create_app(database_url=database_url)):
        pass

    with _engine(database_url) as engine, engine.begin() as connection:
        kept = connection.execute(
            text("SELECT goal_row_id FROM contracts WHERE id = 'c-dangling'")
        ).scalar_one()

    assert kept == "g-gone"


def test_goal_scope_migration_is_idempotent(tmp_path):
    database_url = _create_old_sphere_schema_database(tmp_path / "old-scope-2.db")
    with TestClient(create_app(database_url=database_url)):
        pass

    with _engine(database_url) as engine, engine.begin() as connection:
        before = connection.execute(
            text("SELECT row_id, id, owner_user_id FROM goals ORDER BY id")
        ).all()

    with TestClient(create_app(database_url=database_url)):
        pass

    with _engine(database_url) as engine, engine.begin() as connection:
        after = connection.execute(
            text("SELECT row_id, id, owner_user_id FROM goals ORDER BY id")
        ).all()

    assert after == before
