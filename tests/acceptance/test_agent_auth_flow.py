TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


def test_bootstrapped_bongiozzo_agent_key_can_access_agent_api(client):
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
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
        json={
            "cadence": "weekly",
            "time_minutes": 30,
            "dimension": "faith",
            "user_approved": True,
        },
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


def test_goal_catalog_requires_agent_key(client):
    # The instance is reachable through a public ingress: both catalog reads
    # and goal creation must demand an agent key (PRD: agent-facing platform).
    read_response = client.get("/api/v1/goals")
    assert read_response.status_code == 401
    assert read_response.json()["detail"]["code"] == "invalid_agent_key"

    create_response = client.post(
        "/api/v1/goals",
        # deliberately without TEST_AGENT_HEADERS: the negative path
        json={
            "title": "Anonymous catalog pollution attempt",
            "description": "Create a public goal without any key.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert create_response.status_code == 401
    assert create_response.json()["detail"]["code"] == "invalid_agent_key"


def test_goal_catalog_shows_public_goals_and_the_member_s_own_private_ones(client):
    public = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": "sg-visible",
            "title": "Practice music together",
            "description": "Build a shared practice habit.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert public.status_code == 201

    personal = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": "sg-hidden",
            "title": "Private music practice",
            "description": "A personal goal mentioning music privately.",
            "visibility": "personal",
            "user_approved": True,
        },
    )
    assert personal.status_code == 201

    catalog = client.get("/api/v1/goals", headers=TEST_AGENT_HEADERS)
    assert catalog.status_code == 200
    goal_ids = [goal["goal_id"] for goal in catalog.json()["goals"]]
    # The member sees the public goal and their own private one; another
    # member's private goal is not in the catalog at all.
    assert goal_ids == ["sg-visible", "sg-hidden"]

    search = client.get(
        "/api/v1/goals", headers=TEST_AGENT_HEADERS, params={"query": "music"}
    )
    assert search.status_code == 200
    assert [goal["goal_id"] for goal in search.json()["goals"]] == [
        "sg-visible",
        "sg-hidden",
    ]


def test_bootstrapped_key_can_create_and_find_public_goal(client):
    goal_response = client.post(
        "/api/v1/goals",
        headers=TEST_AGENT_HEADERS,
        json={
            "goal_id": "sg-auth-catalog",
            "title": "Bootstrap catalog flow",
            "description": "Verify the bootstrapped key drives the full goal flow.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal_response.status_code == 201

    search_response = client.get("/api/v1/goals", headers=TEST_AGENT_HEADERS)
    assert search_response.status_code == 200
    goal_ids = [goal["goal_id"] for goal in search_response.json()["goals"]]
    assert "sg-auth-catalog" in goal_ids
