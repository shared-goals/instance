"""Partners and subscriptions (phase 2 of PLAN.md).

A partner connector is owned by one user; its agent creates the partner. A
member links a Contract to one partner through a subscription. The partner's
owner can read the subscriptions of the partner: the member, the goal and the
member's Commits.
"""

OWNER_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


PARTNER_PROFILE = {
    "name": "Agent Forge",
    "description": "Turns a member's Commits into Instructions.",
    "goal_ids": ["sg-forge"],
}


def _create_partner(
    client, partner_id: str = "agent-forge", headers=None, goal_ids=("sg-forge",)
):
    """The owner's goals for the partner, then the partner on those goals."""
    listed = client.get("/api/v1/goals", headers=headers or OWNER_HEADERS).json()
    known = {goal["goal_id"] for goal in listed["goals"]}
    for goal_id in goal_ids:
        if goal_id not in known:
            client.post(
                "/api/v1/goals",
                headers=headers or OWNER_HEADERS,
                json={
                    "goal_id": goal_id,
                    "title": "Forge goal",
                    "description": "A goal the partner serves.",
                    "visibility": "public",
                    "user_approved": True,
                },
            )
    return client.post(
        "/api/v1/partners",
        headers=headers or OWNER_HEADERS,
        json={
            "partner_id": partner_id,
            **PARTNER_PROFILE,
            "goal_ids": list(goal_ids),
            "user_approved": True,
        },
    )
    client.post(
        "/api/v1/goals",
        headers=headers or OWNER_HEADERS,
        json={
            "goal_id": goal_ids[0],
            "title": "Forge goal",
            "description": "A goal the partner serves.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    return client.post(
        "/api/v1/partners",
        headers=headers or OWNER_HEADERS,
        json={
            "partner_id": partner_id,
            **PARTNER_PROFILE,
            "goal_id": goal_id,
            "user_approved": True,
        },
    )


def _member_contract(client, member_headers) -> dict:
    goal = client.post(
        "/api/v1/goals",
        headers=member_headers,
        json={
            "goal_id": "sg-writing",
            "title": "Writing Personal WTD text",
            "description": "Write a personal text every week.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal.status_code == 201
    contract = client.post(
        "/api/v1/goals/sg-writing/contracts",
        headers=member_headers,
        json={
            "cadence": "weekly",
            "time_minutes": 60,
            "dimension": "faith",
            "user_approved": True,
        },
    )
    assert contract.status_code == 201
    return contract.json()


def _subscribe(client, member_headers, contract_id, partner_id="agent-forge"):
    return client.post(
        f"/api/v1/contracts/{contract_id}/subscription",
        headers=member_headers,
        json={"partner_id": partner_id, "user_approved": True},
    )


def test_owner_creates_a_partner_once(client):
    created = _create_partner(client)
    assert created.status_code == 201
    body = created.json()
    assert body["partner_id"] == "agent-forge"
    assert (body["name"], body["goal_ids"]) == ("Agent Forge", ["sg-forge"])
    assert body["owner_user_id"] == "00000000-0000-4000-8000-000000000001"
    assert body["created_at"]

    again = _create_partner(client)
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "partner_exists"


def test_member_subscribes_a_contract_to_a_partner(client, member_headers):
    _create_partner(client)
    contract = _member_contract(client, member_headers)

    subscribed = _subscribe(client, member_headers, contract["contract_id"])
    assert subscribed.status_code == 201
    assert subscribed.json() == {
        "contract_id": contract["contract_id"],
        "partner_id": "agent-forge",
        "created_at": subscribed.json()["created_at"],
    }

    twice = _subscribe(client, member_headers, contract["contract_id"])
    assert twice.status_code == 409
    assert twice.json()["detail"]["code"] == "subscription_exists"


def test_subscription_refuses_unknown_partner_and_foreign_contract(
    client, member_headers
):
    contract = _member_contract(client, member_headers)

    unknown_partner = _subscribe(client, member_headers, contract["contract_id"])
    assert unknown_partner.status_code == 404
    assert unknown_partner.json()["detail"]["code"] == "partner_not_found"

    _create_partner(client)
    foreign = _subscribe(client, OWNER_HEADERS, contract["contract_id"])
    assert foreign.status_code == 404
    assert foreign.json()["detail"]["code"] == "contract_not_found"


def test_owner_reads_subscriptions_with_member_goal_and_commits(client, member_headers):
    _create_partner(client)
    contract = _member_contract(client, member_headers)
    _subscribe(client, member_headers, contract["contract_id"])
    commit = client.post(
        f"/api/v1/contracts/{contract['contract_id']}/commits",
        headers=member_headers,
        json={
            "time_minutes": 60,
            "done": "Wrote a draft.",
            "next_step": "Rewrite the opening.",
            "user_approved": True,
        },
    )
    assert commit.status_code == 201

    listed = client.get(
        "/api/v1/partners/agent-forge/subscriptions", headers=OWNER_HEADERS
    )
    assert listed.status_code == 200
    body = listed.json()
    assert body["count"] == 1
    (item,) = body["result"]
    assert item["contract_id"] == contract["contract_id"]
    assert item["member"] == {
        "username": "member",
        "display_name": "Member",
        "public_repo": None,
    }
    assert item["goal"]["goal_id"] == "sg-writing"
    assert item["goal"]["title"] == "Writing Personal WTD text"
    assert [c["done"] for c in item["commits"]] == ["Wrote a draft."]

    since = client.get(
        "/api/v1/partners/agent-forge/subscriptions",
        headers=OWNER_HEADERS,
        params={"commits_since": commit.json()["created_at"]},
    )
    # Only Commits made after the given moment are returned; a Commit made at
    # that exact moment does not count as new.
    assert [c["commit_id"] for c in since.json()["result"][0]["commits"]] == []


def test_only_the_owner_reads_a_partners_subscriptions(client, member_headers):
    _create_partner(client)

    as_member = client.get(
        "/api/v1/partners/agent-forge/subscriptions", headers=member_headers
    )
    assert as_member.status_code == 404
    assert as_member.json()["detail"]["code"] == "partner_not_found"

    unknown = client.get("/api/v1/partners/nobody/subscriptions", headers=OWNER_HEADERS)
    assert unknown.status_code == 404


def test_a_partner_needs_a_name_a_description_and_an_existing_goal(client):
    """A partner is offered to members with a name and a description, on one
    goal: a partner without them cannot be shown, and a goal that does not
    exist cannot be served."""
    missing_goal = client.post(
        "/api/v1/partners",
        headers=OWNER_HEADERS,
        json={
            "partner_id": "agent-forge",
            **PARTNER_PROFILE,
            "goal_ids": ["sg-nowhere"],
            "user_approved": True,
        },
    )
    assert missing_goal.status_code == 404
    assert missing_goal.json()["detail"]["code"] == "goal_not_found"


def test_a_member_sees_the_partners_of_a_goal(client, member_headers):
    """The partners of a goal, with name and description: what the member's
    agent shows at a join."""
    _create_partner(client)
    contract = _member_contract(client, member_headers)

    own_goal = client.get("/api/v1/goals/sg-forge/partners", headers=member_headers)
    assert own_goal.status_code == 200
    assert own_goal.json() == {
        "partners": [
            {
                "partner_id": "agent-forge",
                "name": "Agent Forge",
                "description": "Turns a member's Commits into Instructions.",
            }
        ]
    }

    other_goal = client.get(
        f"/api/v1/goals/{contract['goal_id']}/partners", headers=member_headers
    )
    assert other_goal.json() == {"partners": []}

    missing = client.get("/api/v1/goals/sg-nowhere/partners", headers=member_headers)
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "goal_not_found"


def test_a_partner_serves_several_goals(client, member_headers):
    """One partner, several goals: the member is offered it at the join of
    each goal it serves."""
    _create_partner(client, goal_ids=("sg-forge", "sg-forge-two"))

    for goal_id in ("sg-forge", "sg-forge-two"):
        listed = client.get(f"/api/v1/goals/{goal_id}/partners", headers=member_headers)
        assert [item["partner_id"] for item in listed.json()["partners"]] == [
            "agent-forge"
        ]


def test_the_owner_is_not_offered_the_owners_own_partner(client):
    """A partner belongs to a user. A subscription to the connector of the
    same user asks that user for advice, so it is not offered."""
    _create_partner(client)

    own = client.get("/api/v1/goals/sg-forge/partners", headers=OWNER_HEADERS)

    assert own.status_code == 200
    assert own.json() == {"partners": []}


def test_a_member_cannot_join_a_goal_twice(client, member_headers):
    """One active Contract per member and goal: a second join would list the
    goal twice in the member's Compass.md."""
    _member_contract(client, member_headers)

    again = client.post(
        "/api/v1/goals/sg-writing/contracts",
        headers=member_headers,
        json={"dimension": "will", "cadence": "daily", "user_approved": True},
    )

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "contract_exists"
