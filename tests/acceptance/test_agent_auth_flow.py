TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


def test_bootstrapped_bongiozzo_agent_key_can_access_agent_api(client):
    goal_response = client.post(
        "/api/v1/goals",
        json={
            "goal_id": "sg-auth-bootstrap",
            "title": "Bootstrap auth access",
            "description": "Verify the dev bootstrap agent key is DB-backed.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal_response.status_code == 201

    contract_response = client.post(
        "/api/v1/goals/sg-auth-bootstrap/contracts",
        headers=TEST_AGENT_HEADERS,
        json={"cadence": "weekly", "time_minutes": 30, "user_approved": True},
    )

    assert contract_response.status_code == 201
    payload = contract_response.json()
    assert payload["user_id"] == "00000000-0000-4000-8000-000000000001"


def test_unknown_agent_key_is_rejected(client):
    response = client.get(
        "/api/v1/contracts",
        headers={"X-Agent-Key-Id": "unknown-agent-key"},
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_agent_key"