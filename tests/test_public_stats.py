"""The public stats feed: what the landing dashboard shows to a stranger.

Aggregates only — happy moments as counts, never their texts, and public
goals only.
"""

import sqlite3
from contextlib import closing, contextmanager

from fastapi.testclient import TestClient

from shared_goals_instance.app import create_app

OWNER = "00000000-0000-4000-8000-000000000001"


@contextmanager
def _client(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'stats.db'}"
    with TestClient(create_app(database_url=database_url)) as client:
        client.database_url = database_url
        yield client


def _stage(client: TestClient, rows: dict[str, list[tuple]]) -> None:
    path = client.database_url.split("sqlite:///", 1)[-1]
    with closing(sqlite3.connect(path)) as db:
        for table, values in rows.items():
            for row in values:
                placeholders = ", ".join("?" for _ in row)
                db.execute(f"INSERT INTO {table} VALUES ({placeholders})", row)
        db.commit()


def _contract(client: TestClient, contract_id: str, goal_row: str) -> tuple:
    # Column order in models.Contract: id, goal_row_id, user_id, dimension,
    # cadence, time_minutes, is_active, created_at.
    return (
        contract_id,
        goal_row,
        OWNER,
        "faith",
        "weekly",
        30,
        1,
        "2026-12-01T00:00:00",
    )


def test_public_stats_answers_without_a_key(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/api/v1/public/stats")

    assert response.status_code == 200
    body = response.json()
    assert body["total_happy_moments"] == 0
    assert body["timeline"] == []
    assert body["public_goals"] == []
    # A fresh instance tells the visitor nothing about how to ask for a key;
    # the owner opt in by setting the variable in the .env beside the database.
    assert body["key_request_url"] is None


def test_public_stats_carries_the_key_request_url_from_the_env_file(tmp_path):
    (tmp_path / ".env").write_text(
        "SG_URL=https://sg.example.org\n"
        "SG_KEY_REQUEST_URL=https://t.me/an_instance_chat\n",
        encoding="utf-8",
    )
    with _client(tmp_path) as client:
        response = client.get("/api/v1/public/stats")

    assert response.status_code == 200
    assert response.json()["key_request_url"] == "https://t.me/an_instance_chat"


def test_public_stats_carries_the_spheres_of_the_contracts(tmp_path):
    """Happy moments roll up to the sphere each person's Contract carries."""
    with _client(tmp_path) as client:
        _stage(
            client,
            {
                "goals": [
                    (
                        "g-row", "sg-write", None, "Writing", "d", "public",
                        "default", "approved", "2026-12-01T00:00:00",
                    ),
                    (
                        # One active Contract per member per goal: the second
                        # sphere comes from a second goal of this member.
                        "g-row-2", "sg-write-2", None, "Drawing", "d",
                        "public", "default", "approved", "2026-12-01T00:00:00",
                    ),
                ],
                "contracts": [
                    (
                        "c-1", "g-row", OWNER, "faith", "weekly", 30, 1,
                        "2026-12-01T00:00:00",
                    ),
                    (
                        # Column order: id, goal_row_id, user_id, dimension,
                        # cadence, time_minutes, is_active, created_at.
                        "c-2", "g-row-2", OWNER, "mind", "weekly", 30, 1,
                        "2026-12-01T00:00:00",
                    ),
                ],
                "commits": [
                    (
                        "k-1", "c-1", 30, "done", "s", "report", "a joy", 1,
                        None, "2026-12-04T10:00:00",
                    ),
                    (
                        "k-2", "c-1", 30, "done", "s", "report", "another", 1,
                        None, "2026-12-04T11:00:00",
                    ),
                    (
                        # A blank happy moment is not a moment.
                        "k-3", "c-1", 30, "done", "s", "report", "   ", 1,
                        None, "2026-12-04T12:00:00",
                    ),
                    (
                        "k-4", "c-2", 30, "done", "s", "report", "a spark", 1,
                        None, "2026-12-05T10:00:00",
                    ),
                ],
            },
        )
        body = client.get("/api/v1/public/stats").json()

    assert body["spheres"] == [
        {"sphere": "faith", "happy_moments": 2},
        {"sphere": "mind", "happy_moments": 1},
    ]


def test_public_stats_orders_the_spheres_by_happy_moments(tmp_path):
    with _client(tmp_path) as client:
        _stage(
            client,
            {
                "goals": [
                    (
                        "g-row", "sg-write", None, "Writing", "d", "public",
                        "default", "approved", "2026-12-01T00:00:00",
                    )
                ],
                "contracts": [
                    (
                        # Column order: id, goal_row_id, user_id, dimension,
                        # cadence, time_minutes, is_active, created_at.
                        "c-1", "g-row", OWNER, "will", "weekly", 30, 1,
                        "2026-12-01T00:00:00",
                    )
                ],
                "commits": [
                    (
                        f"k-{day}", "c-1", 30, "done", "s", "report",
                        f"joy {day}", 1, None,
                        f"2026-12-0{day + 3}T10:00:00",
                    )
                    for day in range(1, 4)
                ],
            },
        )
        body = client.get("/api/v1/public/stats").json()

    assert body["spheres"] == [{"sphere": "will", "happy_moments": 3}]


def test_public_stats_carries_the_cumulative_happy_timeline(tmp_path):
    with _client(tmp_path) as client:
        _stage(
            client,
            {
                "goals": [
                    (
                        "g-row",
                        "sg-write",
                        None,
                        "Writing",
                        "d",
                        "public",
                        "default",
                        "approved",
                        "2026-12-01T00:00:00",
                    )
                ],
                "contracts": [_contract(client, "c-1", "g-row")],
                "commits": [
                    (
                        "k-1",
                        "c-1",
                        30,
                        "done",
                        "s",
                        "report",
                        "a quiet morning",
                        1,
                        None,
                        "2026-12-04T10:00:00",
                    ),
                    (
                        "k-2",
                        "c-1",
                        30,
                        "done",
                        "s",
                        "report",
                        None,
                        0,
                        None,
                        "2026-12-05T10:00:00",
                    ),
                    (
                        "k-3",
                        "c-1",
                        30,
                        "done",
                        "s",
                        "report",
                        "yes",
                        1,
                        None,
                        "2026-12-06T10:00:00",
                    ),
                ],
            },
        )
        response = client.get("/api/v1/public/stats")

    assert response.status_code == 200
    body = response.json()
    assert body["total_happy_moments"] == 2
    assert body["timeline"] == [
        {"date": "2026-12-04", "count": 1, "total": 1},
        {"date": "2026-12-06", "count": 1, "total": 2},
    ]
    # The free-text answers are private; only counts travel.
    assert "a quiet morning" not in response.text


def test_public_stats_lists_public_goals_with_their_happy_spread(tmp_path):
    with _client(tmp_path) as client:
        _stage(
            client,
            {
                "goals": [
                    (
                        "g-pub",
                        "sg-write",
                        None,
                        "Writing",
                        "Write in the open.",
                        "public",
                        "default",
                        "approved",
                        "2026-12-01T00:00:00",
                    ),
                    (
                        "g-priv",
                        "sg-finance",
                        OWNER,
                        "Finance",
                        "d",
                        "personal",
                        "default",
                        "approved",
                        "2026-12-01T00:00:00",
                    ),
                ],
                "contracts": [
                    _contract(client, "c-1", "g-pub"),
                    _contract(client, "c-2", "g-priv"),
                ],
                "commits": [
                    (
                        "k-1",
                        "c-1",
                        30,
                        "done",
                        "s",
                        "report",
                        "yes",
                        1,
                        None,
                        "2026-12-04T10:00:00",
                    ),
                    (
                        "k-2",
                        "c-2",
                        30,
                        "done",
                        "s",
                        "report",
                        "secret joy",
                        1,
                        None,
                        "2026-12-04T11:00:00",
                    ),
                ],
            },
        )
        response = client.get("/api/v1/public/stats")

    body = response.json()
    assert body["public_goals"] == [
        {
            "goal_id": "sg-write",
            "title": "Writing",
            "description": "Write in the open.",
            "happy_moments": 1,
        }
    ]
    assert "secret joy" not in response.text
