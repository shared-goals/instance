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
            "joined_members": 1,
            "partners": [],
        }
    ]
    assert "secret joy" not in response.text


def _sql(path: str, sql: str, params: tuple = ()) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute(sql, params)
        db.commit()


def test_public_goals_carry_joined_members_and_partner_connectors(tmp_path):
    from shared_goals_instance.app import TEST_AGENT_KEY_ID, TEST_USER_ID

    headers = {"X-Agent-Key-Id": TEST_AGENT_KEY_ID}
    with _client(tmp_path) as client:
        for gid in ("sg-write", "sg-empty", "sg-secret-goal"):
            visibility = "personal" if gid == "sg-secret-goal" else "public"
            r = client.post(
                "/api/v1/goals",
                headers=headers,
                json={
                    "goal_id": gid,
                    "title": f"Title {gid}",
                    "description": f"About {gid}",
                    "visibility": visibility,
                    "user_approved": True,
                },
            )
            assert r.status_code == 201, r.text

        for pid in ("forge", "forge-two"):
            r = client.post(
                "/api/v1/partners",
                headers=headers,
                json={
                    "partner_id": pid,
                    "name": f"{pid.title()} connector",
                    "description": "Helps members.",
                    "goal_ids": ["sg-write"],
                    "user_approved": True,
                },
            )
            assert r.status_code == 201, r.text

        # One active Contract for OWNER on sg-write and one happy moment.
        r = client.post(
            "/api/v1/goals/sg-write/contracts",
            headers=headers,
            json={
                "cadence": "weekly",
                "time_minutes": 30,
                "dimension": "faith",
                "user_approved": True,
            },
        )
        assert r.status_code == 201
        cid = r.json()["contract_id"]
        r = client.post(
            f"/api/v1/contracts/{cid}/commits",
            headers=headers,
            json={
                "next_step": "next",
                "happy_moment": "a quiet joy",
                "user_approved": True,
            },
        )
        assert r.status_code == 201

        # Subscribe OWNER's contract on sg-write to forge: 1 active subscription
        # on this goal to forge, 0 to forge-two.
        r = client.post(
            f"/api/v1/contracts/{cid}/subscription",
            headers=headers,
            json={"partner_id": "forge", "user_approved": True},
        )
        assert r.status_code == 201

        path = str(client.database_url).split("sqlite:///", 1)[-1]
        # A second ACTIVE contract of the SAME member on sg-write is not allowed
        # by the schema, so stage an INACTIVE history row plus a second member:
        # joined_members counts distinct members with an active Contract.
        _sql(
            path,
            "INSERT INTO contracts (id, goal_row_id, user_id, dimension, cadence,"
            " time_minutes, is_active, created_at) SELECT 'c-owner-old', row_id,"
            " ?, 'mind', 'monthly', 20, 0, '2026-11-01' FROM goals"
            " WHERE id = 'sg-write'",
            (TEST_USER_ID,),
        )
        _sql(
            path,
            "INSERT INTO users (id, username, display_name, created_at)"
            " VALUES ('u-two', 'secretusername', 'Secret Name', '2026-12-01')",
        )
        _sql(
            path,
            "INSERT INTO contracts (id, goal_row_id, user_id, dimension, cadence,"
            " time_minutes, is_active, created_at) SELECT 'c-u-two', row_id,"
            " 'u-two', 'mind', 'weekly', 30, 1, '2026-12-02' FROM goals"
            " WHERE id = 'sg-write'",
        )
        _sql(
            path,
            "INSERT INTO subscriptions (contract_id, partner_id, created_at)"
            " VALUES ('c-u-two', 'forge', '2026-12-03')",
        )

        response = client.get("/api/v1/public/stats")

    public_goals = response.json()["public_goals"]
    by_id = {g["goal_id"]: g for g in public_goals}
    assert set(by_id) == {"sg-write", "sg-empty"}
    write = by_id["sg-write"]
    # Two connectors x two members must not multiply happy moments (no fan-out).
    assert write["happy_moments"] == 1
    assert write["joined_members"] == 2
    assert write["partners"] == [
        {"partner_id": "forge", "name": "Forge connector", "subscribers": 2},
        {"partner_id": "forge-two", "name": "Forge-Two connector", "subscribers": 0},
    ]
    assert by_id["sg-empty"]["joined_members"] == 0
    assert by_id["sg-empty"]["partners"] == []
    assert "secretusername" not in response.text
    assert "Secret Name" not in response.text


def test_goals_endpoint_carries_the_same_goal_metrics(tmp_path):
    from shared_goals_instance.app import TEST_AGENT_KEY_ID

    headers = {"X-Agent-Key-Id": TEST_AGENT_KEY_ID}
    with _client(tmp_path) as client:
        for gid, vis in (("sg-one", "public"), ("sg-priv", "personal")):
            r = client.post(
                "/api/v1/goals",
                headers=headers,
                json={
                    "goal_id": gid,
                    "title": f"Title {gid}",
                    "description": f"About {gid}",
                    "visibility": vis,
                    "user_approved": True,
                },
            )
            assert r.status_code == 201, r.text

        r = client.post(
            "/api/v1/partners",
            headers=headers,
            json={
                "partner_id": "forge",
                "name": "Forge",
                "description": "Helps members.",
                "goal_ids": ["sg-one"],
                "user_approved": True,
            },
        )
        assert r.status_code == 201

        r = client.post(
            "/api/v1/goals/sg-one/contracts",
            headers=headers,
            json={
                "cadence": "weekly",
                "time_minutes": 30,
                "dimension": "faith",
                "user_approved": True,
            },
        )
        cid = r.json()["contract_id"]
        for moment in ("a real joy", "   "):
            r = client.post(
                f"/api/v1/contracts/{cid}/commits",
                headers=headers,
                json={
                    "next_step": "next",
                    "happy_moment": moment,
                    "user_approved": True,
                },
            )
            assert r.status_code == 201
        r = client.post(
            f"/api/v1/contracts/{cid}/subscription",
            headers=headers,
            json={"partner_id": "forge", "user_approved": True},
        )
        assert r.status_code == 201

        path = str(client.database_url).split("sqlite:///", 1)[-1]
        _sql(
            path,
            "INSERT INTO users (id, username, display_name, created_at)"
            " VALUES ('u-two', 'secondmember', 'Second', '2026-12-01')",
        )
        _sql(
            path,
            "INSERT INTO goals (row_id, id, owner_user_id, title, description,"
            " visibility, instance_id, moderation_status, created_at)"
            " VALUES ('g-other-row', 'sg-other-priv', 'u-two', 'Other secret',"
            " 'secret', 'personal', 'default', 'approved', '2026-12-01')",
        )
        _sql(
            path,
            "INSERT INTO contracts (id, goal_row_id, user_id, dimension, cadence,"
            " time_minutes, is_active, created_at) SELECT 'c-u-two', row_id,"
            " 'u-two', 'mind', 'weekly', 30, 1, '2026-12-02' FROM goals"
            " WHERE id = 'sg-one'",
        )
        _sql(
            path,
            "INSERT INTO subscriptions (contract_id, partner_id, created_at)"
            " VALUES ('c-u-two', 'forge', '2026-12-03')",
        )

        listed = client.get("/api/v1/goals", headers=headers)
        public_stats = client.get("/api/v1/public/stats").json()

    assert listed.status_code == 200
    goals = {g["goal_id"]: g for g in listed.json()["goals"]}
    assert set(goals) == {"sg-one", "sg-priv"}  # other's private goal absent
    one = goals["sg-one"]
    assert one["happy_moments"] == 1  # the blank happy moment does not count
    assert one["joined_members"] == 2
    assert one["partners"] == [
        {"partner_id": "forge", "name": "Forge", "subscribers": 2}
    ]
    assert goals["sg-priv"]["joined_members"] == 0
    assert goals["sg-priv"]["happy_moments"] == 0

    # Public goals read the exact same metric source in both endpoints.
    pub = {
        g["goal_id"]: (g["happy_moments"], g["joined_members"], g["partners"])
        for g in public_stats["public_goals"]
    }
    got = (one["happy_moments"], one["joined_members"], one["partners"])
    assert got == pub["sg-one"]
