TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}
TEST_USER_ID = "00000000-0000-4000-8000-000000000001"


def test_agent_can_join_goal_with_contract_and_reduce_time(client):
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "title": "Practice programming together",
            "description": "Build a steady computer club practice habit.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    goal_id = goal_response.json()["goal_id"]

    contract_response = client.post(
        f"/api/v1/goals/{goal_id}/contracts",
        headers=TEST_AGENT_HEADERS,
        json={
            "cadence": "weekly",
            "time_minutes": 60,
            "dimension": "mind",
            "user_approved": True,
        },
    )

    assert contract_response.status_code == 201
    contract = contract_response.json()
    assert contract["contract_id"]
    assert contract["goal_id"] == goal_id
    assert contract["user_id"] == TEST_USER_ID
    assert contract["cadence"] == "weekly"
    assert contract["time_minutes"] == 60
    assert contract["is_active"] is True
    assert contract["created_at"]
    assert "reminder" not in contract
    assert "streak" not in contract
    assert "ranking" not in contract

    reduced_response = client.patch(
        f"/api/v1/contracts/{contract['contract_id']}",
        headers=TEST_AGENT_HEADERS,
        json={"time_minutes": 30, "user_approved": True},
    )

    assert reduced_response.status_code == 200
    reduced_contract = reduced_response.json()
    assert reduced_contract["contract_id"] == contract["contract_id"]
    assert reduced_contract["time_minutes"] == 30
    assert reduced_contract["is_active"] is True


def test_agent_can_log_compass_commit_against_contract(client):
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": "sg-oss-coding",
            "title": "Contribute to open source together",
            "description": "Build public software through steady shared practice.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal_response.status_code == 201

    contract_response = client.post(
        "/api/v1/goals/sg-oss-coding/contracts",
        headers=TEST_AGENT_HEADERS,
        json={
            "cadence": "weekly",
            "time_minutes": 45,
            "dimension": "will",
            "user_approved": True,
        },
    )
    assert contract_response.status_code == 201
    contract_id = contract_response.json()["contract_id"]

    commit_response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={
            "time_minutes": 45,
            "done": "Completed the first Compass coding step.",
            "next_step": "Submit the first small patch.",
            "happy_moment": "The first Compass coding step felt real.",
            "is_public": False,
            "source_ref": "Compass.md#sg-oss-coding-first-step",
            "user_approved": True,
        },
    )

    assert commit_response.status_code == 201
    commit = commit_response.json()
    assert commit["commit_id"]
    assert commit["contract_id"] == contract_id
    assert commit["time_minutes"] == 45
    assert commit["done"] == "Completed the first Compass coding step."
    assert commit["next_step"] == "Submit the first small patch."
    assert commit["happy_moment"] == "The first Compass coding step felt real."
    assert commit["is_public"] is False
    assert commit["created_at"]
    assert "source_ref" not in commit

    contracts_response = client.get("/api/v1/contracts", headers=TEST_AGENT_HEADERS)

    assert contracts_response.status_code == 200
    contracts = contracts_response.json()["contracts"]
    assert contracts[0]["latest_next_step"] == "Submit the first small patch."


def _goal_and_contract(
    client, goal_id: str, contract_payload: dict | None = None
) -> str:
    """Helper: create a goal + active contract, return the contract id."""
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": goal_id,
            "title": f"Practice {goal_id} together",
            "description": "Build a steady shared habit for this goal.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal_response.status_code == 201

    contract_response = client.post(
        f"/api/v1/goals/{goal_id}/contracts",
        headers=TEST_AGENT_HEADERS,
        json=contract_payload
        or {
            "cadence": "weekly",
            "time_minutes": 45,
            "dimension": "will",
            "user_approved": True,
        },
    )
    assert contract_response.status_code == 201
    return str(contract_response.json()["contract_id"])


def test_planning_commit_keeps_done_null_and_reports_planning_kind(client):
    # A planning commit carries no completed work: `done` must stay NULL and must
    # NOT be fabricated from the previous next_step.
    contract_id = _goal_and_contract(client, "sg-planning-kind")

    first_response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={
            "time_minutes": 45,
            "done": "Completed the first platform step.",
            "next_step": "Draft the follow-up plan.",
            "user_approved": True,
        },
    )
    assert first_response.status_code == 201
    assert first_response.json()["kind"] == "report"

    planning_response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={
            "kind": "planning",
            "done": None,
            "next_step": "step A\nstep B",
            "user_approved": True,
        },
    )

    assert planning_response.status_code == 201
    planning = planning_response.json()
    assert planning["kind"] == "planning"
    # the phantom-done fallback is gone: done stays NULL
    assert planning["done"] is None
    assert planning["next_step"] == "step A\nstep B"
    assert planning["time_minutes"] is None


def test_commit_defaults_to_report_kind(client):
    contract_id = _goal_and_contract(client, "sg-kind-default")

    response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={
            "time_minutes": 30,
            "done": "Completed a default-kind step.",
            "next_step": "Pick the next default step.",
            "user_approved": True,
        },
    )

    assert response.status_code == 201
    assert response.json()["kind"] == "report"


def test_report_commit_with_null_done_stays_null(client):
    # The old fallback prefilled `done` from the contract's latest next_step;
    # a report commit with done=None must now store NULL.
    contract_id = _goal_and_contract(client, "sg-no-fallback")

    seed = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={
            "done": "Seeded work.",
            "next_step": "Pending next step.",
            "user_approved": True,
        },
    )
    assert seed.status_code == 201
    assert seed.json()["done"] == "Seeded work."

    response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={"kind": "report", "done": None, "user_approved": True},
    )

    assert response.status_code == 201
    assert response.json()["done"] is None
    assert response.json()["kind"] == "report"


def test_invalid_commit_kind_is_rejected(client):
    contract_id = _goal_and_contract(client, "sg-kind-invalid")

    response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=TEST_AGENT_HEADERS,
        json={"kind": "bogus", "done": "Some work.", "user_approved": True},
    )

    assert response.status_code == 422
