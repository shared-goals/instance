"""Sphere on the Contract (phase 1 of PLAN.md).

A Contract says what the member's work on the goal is mostly about: Mind, Will,
Feeling or Faith. The sphere belongs to the Contract, not to the Goal: it is
required when a Contract is created, the compass shows the goal under that one
sphere, and a Commit feeds that same sphere only.
"""

import json

TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


def _create_goal(client, goal_id: str = "sg-dimension") -> None:
    response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": goal_id,
            "title": "Learn to write",
            "description": "Practice writing every week.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert response.status_code == 201


def _create_contract(client, goal_id: str, **overrides):
    body = {"cadence": "weekly", "time_minutes": 30, "user_approved": True}
    body.update(overrides)
    return client.post(
        f"/api/v1/goals/{goal_id}/contracts",
        headers=TEST_AGENT_HEADERS,
        json=body,
    )


def test_contract_requires_a_valid_dimension(client):
    _create_goal(client)

    missing = _create_contract(client, "sg-dimension")
    assert missing.status_code == 422

    unknown = _create_contract(client, "sg-dimension", dimension="luck")
    assert unknown.status_code == 422

    valid = _create_contract(client, "sg-dimension", dimension="will")
    assert valid.status_code == 201
    assert valid.json()["dimension"] == "will"


def test_goal_does_not_carry_spheres(client):
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": "sg-no-goal-spheres",
            "title": "Read more",
            "description": "Read one book a month.",
            "visibility": "public",
            "dimensions": ["faith", "will"],
            "user_approved": True,
        },
    )
    assert goal_response.status_code == 201
    assert "dimensions" not in goal_response.json()

    listed = client.get("/api/v1/goals", headers=TEST_AGENT_HEADERS).json()
    listed_goal = next(
        g for g in listed["goals"] if g["goal_id"] == "sg-no-goal-spheres"
    )
    assert "dimensions" not in listed_goal


def test_goal_is_shown_under_and_feeds_only_the_contract_sphere(client):
    _create_goal(client)
    contract = _create_contract(client, "sg-dimension", dimension="will")
    assert contract.status_code == 201

    commit = client.post(
        f"/api/v1/contracts/{contract.json()['contract_id']}/commits",
        headers=TEST_AGENT_HEADERS,
        json={
            "time_minutes": 30,
            "done": "Wrote one page.",
            "next_step": "Write two pages.",
            "user_approved": True,
        },
    )
    assert commit.status_code == 201

    payload = client.get(
        "/api/v1/compass/shared-goals", headers=TEST_AGENT_HEADERS
    ).json()

    groups = {item["dimension"]: item["goals"] for item in payload["dimensions"]}
    assert [goal["goal_id"] for goal in groups["will"]] == ["sg-dimension"]
    for sphere in ("faith", "feeling", "mind"):
        assert groups[sphere] == []

    fed = {
        item["dimension"]: item["last_fed_at"] for item in payload["hunger_diagnostics"]
    }
    assert fed["will"] is not None
    assert fed["faith"] is None
    assert fed["feeling"] is None
    assert fed["mind"] is None


def test_contract_lists_carry_the_dimension(client):
    _create_goal(client)
    contract = _create_contract(client, "sg-dimension", dimension="mind")

    contracts = client.get("/api/v1/contracts", headers=TEST_AGENT_HEADERS).json()
    listed = next(
        c
        for c in contracts["contracts"]
        if c["contract_id"] == contract.json()["contract_id"]
    )
    assert listed["dimension"] == "mind"


def test_seed_gives_the_seeded_contract_its_one_dimension(
    client, tmp_path, monkeypatch
):
    seed_file = tmp_path / "mvp-seed.json"
    seed_file.write_text(
        json.dumps(
            {
                "user": {
                    "id": "00000000-0000-4000-8000-000000000001",
                    "username": "bongiozzo",
                    "display_name": "bongiozzo (I Am)",
                },
                "shared_goals": [
                    {
                        "goal_id": "sg-seeded",
                        "title": "Seeded goal",
                        "description": "Seeded goal seed.",
                        "dimension": "feeling",
                        "hours_per_week": 1,
                        "next_steps": ["One seeded step"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SHARED_GOALS_MVP_SEED_FILE", str(seed_file))

    seeded = client.post("/api/v1/admin/seed-mvp", headers=TEST_AGENT_HEADERS)
    assert seeded.status_code == 200
    assert "dimensions_created" not in seeded.json()

    again = client.post("/api/v1/admin/seed-mvp", headers=TEST_AGENT_HEADERS)
    assert again.status_code == 200
    assert again.json()["contracts_created"] == 0

    contracts = client.get("/api/v1/contracts", headers=TEST_AGENT_HEADERS).json()
    seeded_contract = next(
        c for c in contracts["contracts"] if c["goal_id"] == "sg-seeded"
    )
    assert seeded_contract["dimension"] == "feeling"
