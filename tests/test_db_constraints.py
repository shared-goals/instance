"""Database-level constraints and migration of a legacy SQLite database.

Rules SQLite can enforce (CHECK, NOT NULL, UNIQUE indexes, foreign keys) must
live in the schema, not only in Python: direct SQL writes that bypass the API
must fail too.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from shared_goals_instance.app import (
    TEST_AGENT_KEY_ID,
    TEST_USER_ID,
    create_app,
)
from shared_goals_instance.models import Base

HEADERS = {"X-Agent-Key-Id": TEST_AGENT_KEY_ID}


def _db_path(client: TestClient) -> Path:
    return Path(str(client.app.state.database_url).split("sqlite:///", 1)[-1])


def _make_goal(
    client: TestClient, goal_id: str, visibility: str = "public"
) -> None:
    response = client.post(
        "/api/v1/goals",
        headers=HEADERS,
        json={
            "goal_id": goal_id,
            "title": f"Title {goal_id}",
            "description": f"About {goal_id}",
            "visibility": visibility,
            "user_approved": True,
        },
    )
    assert response.status_code == 201, response.text


def _goal_row_id(client: TestClient, goal_id: str) -> str:
    with closing(sqlite3.connect(_db_path(client))) as db:
        return str(
            db.execute(
                "SELECT row_id FROM goals WHERE id = ?", (goal_id,)
            ).fetchone()[0]
        )


def _make_contract(client: TestClient, goal_id: str) -> str:
    response = client.post(
        f"/api/v1/goals/{goal_id}/contracts",
        headers=HEADERS,
        json={
            "cadence": "weekly",
            "time_minutes": 30,
            "dimension": "faith",
            "user_approved": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["contract_id"]


def _insert_sql(path: Path, sql: str, params: dict | None = None) -> None:
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute(sql, params or {})


def _make_base(client: TestClient) -> tuple[str, str]:
    _make_goal(client, "sg-base")
    goal_row = _goal_row_id(client, "sg-base")
    contract_id = _make_contract(client, "sg-base")
    return goal_row, contract_id


CONTRACT_INSERT = (
    "INSERT INTO contracts (id, goal_row_id, user_id, dimension, cadence,"
    " time_minutes, is_active, created_at) VALUES ("
)


@pytest.mark.parametrize(
    "sql",
    [
        # A sphere must be one of the four dimensions, never a cadence string.
        (
            CONTRACT_INSERT
            + "'bad', :goal, :user, 'weekly', 'weekly', 30, 1, '2026-12-01')"
        ),
        (
            CONTRACT_INSERT
            + "'bad', :goal, :user, '', 'weekly', 30, 1, '2026-12-01')"
        ),
        (
            CONTRACT_INSERT
            + "'bad', :goal, :user, 'faith', 'sometimes', 30, 1, '2026-12-01')"
        ),
        (
            CONTRACT_INSERT
            + "'bad', :goal, :user, 'will', 'weekly', -5, 1, '2026-12-01')"
        ),
        (
            CONTRACT_INSERT
            + "'bad', :goal, :user, 'will', 'weekly', 10, 2, '2026-12-01')"
        ),
        "INSERT INTO commits (id, contract_id, kind, is_public, created_at)"
        " VALUES ('bad', :contract, 'note', 0, '2026-12-01')",
        "INSERT INTO commits (id, contract_id, time_minutes, kind, is_public,"
        " created_at) VALUES ('bad', :contract, -1, 'report', 0, '2026-12-01')",
        "INSERT INTO commits (id, contract_id, kind, is_public, created_at)"
        " VALUES ('bad', :contract, 'report', 5, '2026-12-01')",
        "INSERT INTO goals (row_id, id, owner_user_id, title, description,"
        " visibility, instance_id, moderation_status, created_at)"
        " VALUES ('row-bad', 'sg-bad', :user, 'T', 'D', 'public', 'default',"
        " 'approved', '2026-12-01')",
        "INSERT INTO goals (row_id, id, owner_user_id, title, description,"
        " visibility, instance_id, moderation_status, created_at)"
        " VALUES ('row-bad', 'sg-bad', NULL, 'T', 'D', 'personal', 'default',"
        " 'approved', '2026-12-01')",
        "INSERT INTO goals (row_id, id, owner_user_id, title, description,"
        " visibility, instance_id, moderation_status, created_at)"
        " VALUES ('row-bad', 'sg-bad', NULL, 'T', 'D', 'invite-only', 'default',"
        " 'approved', '2026-12-01')",
        "INSERT INTO goals (row_id, id, owner_user_id, title, description,"
        " visibility, instance_id, moderation_status, created_at)"
        " VALUES ('row-bad', 'sg-bad', NULL, '', 'D', 'public', 'default',"
        " 'approved', '2026-12-01')",
        "INSERT INTO instructions (id, contract_id, partner_id, title, body,"
        " status, created_at) VALUES ('bad', :contract, 'p1', 'T', 'B',"
        " 'archived', '2026-12-01')",
        "INSERT INTO instructions (id, contract_id, partner_id, title, body,"
        " status, created_at) VALUES ('bad', :contract, 'p1', 'T', 'B',"
        " 'published', '2026-12-01')",
        "INSERT INTO instructions (id, contract_id, partner_id, title, body,"
        " status, created_at) VALUES ('bad', :contract, 'p1', 'T', '',"
        " 'draft', '2026-12-01')",
    ],
)
def test_database_rejects_invalid_rows_bypassing_the_api(
    client: TestClient, sql: str
):
    goal_row, contract_id = _make_base(client)
    path = _db_path(client)

    with pytest.raises(sqlite3.IntegrityError):
        _insert_sql(
            path,
            sql,
            {
                "goal": goal_row,
                "user": TEST_USER_ID,
                "contract": contract_id,
            },
        )

    # The failed row never lands, and valid rows still do.
    assert _count_rows(path, "contracts") == 1


def _count_rows(path: Path, table: str) -> int:
    with closing(sqlite3.connect(path)) as db:
        return int(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def test_one_active_contract_per_member_and_goal_is_enforced_by_database(
    client: TestClient,
):
    goal_row, active_contract = _make_base(client)
    path = _db_path(client)

    # An inactive contract on the same goal is allowed (history).
    _insert_sql(
        path,
        CONTRACT_INSERT
        + "'c-inactive', :goal, :user, 'will', 'monthly', 20, 0, '2026-12-02')",
        {"goal": goal_row, "user": TEST_USER_ID},
    )
    # A second ACTIVE contract is refused by the schema itself.
    with pytest.raises(sqlite3.IntegrityError):
        _insert_sql(
            path,
            CONTRACT_INSERT
            + "'c-second-active', :goal, :user, 'mind', 'weekly', 20, 1, '2026-12-03')",
            {"goal": goal_row, "user": TEST_USER_ID},
        )
    # Once the first is deactivated, a new active one can be added.
    _insert_sql(
        path,
        "UPDATE contracts SET is_active = 0 WHERE id = :cid",
        {"cid": active_contract},
    )
    _insert_sql(
        path,
        CONTRACT_INSERT
        + "'c-replacement', :goal, :user, 'mind', 'weekly', 20, 1, '2026-12-04')",
        {"goal": goal_row, "user": TEST_USER_ID},
    )


def test_cascades_run_on_database_delete(client: TestClient):
    _make_goal(client, "sg-cascade")
    contract_id = _make_contract(client, "sg-cascade")
    goal_row = _goal_row_id(client, "sg-cascade")
    response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=HEADERS,
        json={"next_step": "step", "user_approved": True},
    )
    assert response.status_code == 201
    assert _count_rows(_db_path(client), "commits") == 1

    with client.app.state.session_factory() as session:
        session.execute(
            text("DELETE FROM goals WHERE row_id = :row"),
            {"row": goal_row},
        )
        session.commit()

    with closing(sqlite3.connect(_db_path(client))) as db:
        assert db.execute(
            "SELECT count(*) FROM contracts WHERE goal_row_id = ?",
            (goal_row,),
        ).fetchone()[0] == 0
    assert _count_rows(_db_path(client), "commits") == 0


def test_create_contract_maps_unique_race_to_409(
    client: TestClient, monkeypatch
):
    _make_goal(client, "sg-race")

    def boom(self):
        raise IntegrityError("UNIQUE constraint failed", {}, Exception())

    with monkeypatch.context() as patcher:
        patcher.setattr(Session, "commit", boom)
        response = client.post(
            "/api/v1/goals/sg-race/contracts",
            headers=HEADERS,
            json={
                "cadence": "weekly",
                "time_minutes": 30,
                "dimension": "will",
                "user_approved": True,
            },
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "contract_exists"


def _norm_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql.replace('"', "")).strip().lower()


def _schema_signature(path: Path) -> dict:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        tables = db.execute(
            "SELECT name, sql FROM sqlite_master"
            " WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {
            name: (
                _norm_sql(sql),
                tuple(
                    sorted(
                        _norm_sql(row[0])
                        for row in db.execute(
                            "SELECT sql FROM sqlite_master"
                            " WHERE type = 'index' AND tbl_name = ?"
                            " AND sql IS NOT NULL ORDER BY name",
                            (name,),
                        )
                    )
                ),
            )
            for name, sql in tables
        }


def _schema_version(path: Path) -> int:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        return int(db.execute("PRAGMA schema_version").fetchone()[0])


def _build_broken_live_shape(path: Path) -> dict[str, int]:
    """The exact table shapes of a database migrated by the old _ensure steps:
    FKs pointing at goals(id), missing CASCADE on goals.owner, dimension last."""
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            """
            CREATE TABLE users (
              id VARCHAR NOT NULL, username VARCHAR NOT NULL,
              display_name VARCHAR NOT NULL, created_at DATETIME NOT NULL,
              public_repo TEXT, PRIMARY KEY (id), UNIQUE (username));
            CREATE TABLE agent_keys (
              id VARCHAR NOT NULL, user_id VARCHAR NOT NULL,
              is_active BOOLEAN NOT NULL, created_at DATETIME NOT NULL,
              PRIMARY KEY (id),
              FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE);
            CREATE TABLE goals (
              row_id VARCHAR(32) PRIMARY KEY, id VARCHAR(32) NOT NULL,
              owner_user_id VARCHAR(32) REFERENCES users (id),
              title VARCHAR(32) NOT NULL, description VARCHAR(32) NOT NULL,
              visibility VARCHAR(32) NOT NULL, instance_id VARCHAR(32) NOT NULL,
              moderation_status VARCHAR(32) NOT NULL, created_at DATETIME NOT NULL);
            CREATE UNIQUE INDEX ux_goals_public_id ON goals (id)
              WHERE owner_user_id IS NULL;
            CREATE UNIQUE INDEX ux_goals_private_scope ON goals (owner_user_id, id)
              WHERE owner_user_id IS NOT NULL;
            CREATE TABLE contracts (
              id VARCHAR NOT NULL, goal_row_id VARCHAR NOT NULL,
              user_id VARCHAR NOT NULL, cadence VARCHAR NOT NULL,
              time_minutes INTEGER, is_active BOOLEAN NOT NULL,
              created_at DATETIME NOT NULL, dimension VARCHAR,
              PRIMARY KEY (id),
              FOREIGN KEY(goal_row_id) REFERENCES goals (id) ON DELETE CASCADE,
              FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE);
            CREATE TABLE partners (
              id VARCHAR NOT NULL, owner_user_id VARCHAR NOT NULL,
              created_at DATETIME NOT NULL, name TEXT, description TEXT,
              PRIMARY KEY (id),
              FOREIGN KEY(owner_user_id) REFERENCES users (id) ON DELETE CASCADE);
            CREATE TABLE partner_goals (
              partner_id VARCHAR NOT NULL, goal_row_id VARCHAR NOT NULL,
              PRIMARY KEY (partner_id, goal_row_id),
              FOREIGN KEY(partner_id) REFERENCES partners (id) ON DELETE CASCADE,
              FOREIGN KEY(goal_row_id) REFERENCES goals (id) ON DELETE CASCADE);
            CREATE TABLE subscriptions (
              contract_id VARCHAR NOT NULL, partner_id VARCHAR NOT NULL,
              created_at DATETIME NOT NULL, PRIMARY KEY (contract_id),
              FOREIGN KEY(contract_id) REFERENCES contracts (id) ON DELETE CASCADE,
              FOREIGN KEY(partner_id) REFERENCES partners (id) ON DELETE CASCADE);
            CREATE TABLE instructions (
              id VARCHAR NOT NULL, contract_id VARCHAR NOT NULL,
              partner_id VARCHAR NOT NULL, title VARCHAR NOT NULL,
              body VARCHAR NOT NULL, status VARCHAR NOT NULL,
              created_at DATETIME NOT NULL, published_at DATETIME,
              PRIMARY KEY (id),
              FOREIGN KEY(contract_id) REFERENCES contracts (id) ON DELETE CASCADE,
              FOREIGN KEY(partner_id) REFERENCES partners (id) ON DELETE CASCADE);
            CREATE TABLE commits (
              id VARCHAR NOT NULL, contract_id VARCHAR NOT NULL,
              time_minutes INTEGER, done VARCHAR, next_step VARCHAR,
              happy_moment VARCHAR, is_public BOOLEAN NOT NULL,
              source_ref VARCHAR, created_at DATETIME NOT NULL,
              kind VARCHAR NOT NULL DEFAULT 'report', PRIMARY KEY (id),
              FOREIGN KEY(contract_id) REFERENCES contracts (id) ON DELETE CASCADE);
            """
        )
        db.execute(
            "INSERT INTO users VALUES ('u-legacy', 'legacyuser', 'Legacy',"
            " '2026-01-01T00:00:00', NULL)"
        )
        db.execute(
            "INSERT INTO goals (row_id, id, owner_user_id, title, description,"
            " visibility, instance_id, moderation_status, created_at) VALUES"
            " ('gr-1', 'sg-legacy', NULL, 'Legacy goal', 'Text', 'public',"
            " 'default', 'approved', '2026-01-01T00:00:00')"
        )
        db.execute(
            "INSERT INTO contracts (id, goal_row_id, user_id, cadence,"
            " time_minutes, is_active, created_at, dimension) VALUES"
            " ('c-old', 'gr-1', 'u-legacy', 'weekly', 30, 0,"
            " '2026-01-01T10:00:00', 'faith')"
        )
        db.execute(
            "INSERT INTO contracts (id, goal_row_id, user_id, cadence,"
            " time_minutes, is_active, created_at, dimension) VALUES"
            " ('c-live', 'gr-1', 'u-legacy', 'monthly', 60, 1,"
            " '2026-01-05T10:00:00', 'mind')"
        )
        db.execute(
            "INSERT INTO commits (id, contract_id, time_minutes, done,"
            " next_step, happy_moment, is_public, source_ref, created_at, kind)"
            " VALUES ('k-1', 'c-live', 25, 'done', 'next', 'quiet joy', 0,"
            " NULL, '2026-01-06T09:00:00', 'report')"
        )
        db.execute(
            "INSERT INTO partners VALUES ('p-1', 'u-legacy',"
            " '2026-01-01T00:00:00', 'Forge', 'Helps')"
        )
        db.execute("INSERT INTO partner_goals VALUES ('p-1', 'gr-1')")
        db.execute(
            "INSERT INTO subscriptions VALUES ('c-live', 'p-1', '2026-01-05T11:00:00')"
        )
        db.execute(
            "INSERT INTO instructions VALUES ('i-1', 'c-live', 'p-1', 'Try',"
            " 'Do this', 'published', '2026-01-06T00:00:00',"
            " '2026-01-06T01:00:00')"
        )
        counts = {
            t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in Base.metadata.tables
        }
        db.commit()
    # Precondition: this legacy database really has the broken FK mismatch.
    with closing(sqlite3.connect(path)) as db, pytest.raises(sqlite3.OperationalError):
        db.execute("PRAGMA foreign_key_check").fetchall()
    return counts


def test_migrates_broken_live_shape_to_clean_schema_preserving_data(tmp_path):
    legacy_path = tmp_path / "legacy-live.db"
    fresh_path = tmp_path / "fresh.db"
    counts_before = _build_broken_live_shape(legacy_path)

    with TestClient(create_app(database_url=f"sqlite:///{legacy_path}")):
        pass

    assert _schema_signature(legacy_path).keys() == set(Base.metadata.tables)
    fresh_with = TestClient(create_app(database_url=f"sqlite:///{fresh_path}"))
    with fresh_with:
        pass
    assert _schema_signature(legacy_path) == _schema_signature(fresh_path)

    with closing(sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        goal_fks = [
            row
            for row in db.execute("PRAGMA foreign_key_list(contracts)")
            if row[2] == "goals"
        ]
        assert [(r[3], r[4], r[6]) for r in goal_fks] == [
            ("goal_row_id", "row_id", "CASCADE")
        ]
        for table, expected in counts_before.items():
            actual = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            if table in ("users", "agent_keys"):
                # Bootstrap adds its default user and agent key if absent.
                assert actual >= expected
            else:
                assert actual == expected
        assert db.execute(
            "SELECT dimension FROM contracts WHERE id = 'c-live'"
        ).fetchone() == ("mind",)
        assert db.execute(
            "SELECT happy_moment, created_at FROM commits WHERE id = 'k-1'"
        ).fetchone() == ("quiet joy", "2026-01-06T09:00:00")

    version_after_first = _schema_version(legacy_path)
    with TestClient(create_app(database_url=f"sqlite:///{legacy_path}")):
        pass
    assert _schema_version(legacy_path) == version_after_first
