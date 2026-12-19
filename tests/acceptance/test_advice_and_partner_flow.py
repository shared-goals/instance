"""Goal advice for a Contract without a partner.

Advice comes from stored Instructions. A Contract with no subscription, or one
whose Instructions the member has already answered, gets the platform's plain
recommendation. The old placeholder (a fixed text matched on "computer club")
is gone: `robbo` and every other connector work through Instructions.
"""

TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


def test_contract_without_partner_gets_platform_advice(client):
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": "sg-computer-club",
            "title": "Start a computer club",
            "description": "Help young people learn computing through practice.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal_response.status_code == 201

    contract_response = client.post(
        "/api/v1/goals/sg-computer-club/contracts",
        headers=TEST_AGENT_HEADERS,
        json={
            "cadence": "weekly",
            "time_minutes": 60,
            "dimension": "mind",
            "user_approved": True,
        },
    )
    assert contract_response.status_code == 201
    contract_id = contract_response.json()["contract_id"]

    advice_response = client.get(
        f"/api/v1/contracts/{contract_id}/advice",
        headers=TEST_AGENT_HEADERS,
    )

    assert advice_response.status_code == 200
    advice = advice_response.json()
    assert advice["contract_id"] == contract_id
    assert advice["goal_id"] == "sg-computer-club"
    assert advice["partner_id"] is None
    assert advice["source"] == "platform"
    assert advice["instructions"] == []
    assert advice["recommended_next_steps"] == []
    assert "recommend" in advice["advice_text"].lower()
    assert "must" not in advice["advice_text"].lower()
    assert "private_source_text" not in advice
