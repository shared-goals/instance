"""Instructions (phase 3 of PLAN.md).

The partner's agent drafts an Instruction for a subscribed Contract; the
partner's owner approves it, which publishes it; the member's agent reads it.
Accepted and completed are not stored: they are read from the member's Commits
that refer to the Instruction through `source_ref`.
"""

OWNER_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}
INSTRUCTION_BODY = {
    "title": "Start with one short chapter",
    "body": "Write the chapter you know best, in one sitting.",
    "user_approved": True,
}


def _setup_subscription(client, member_headers) -> dict:
    """Owner's partner, the member's goal and Contract, and a subscription."""
    assert (
        client.post(
            "/api/v1/goals",
            headers=member_headers,
            json={
                "goal_id": "sg-writing",
                "title": "Writing Personal WTD text",
                "description": "Write a personal text every week.",
                "visibility": "public",
                "user_approved": True,
            },
        ).status_code
        == 201
    )
    # The partner serves the member's goal: the goal exists first.
    assert (
        client.post(
            "/api/v1/partners",
            headers=OWNER_HEADERS,
            json={
                "partner_id": "agent-forge",
                "name": "Agent Forge",
                "description": "Turns a member's Commits into Instructions.",
                "goal_ids": ["sg-writing"],
                "user_approved": True,
            },
        ).status_code
        == 201
    )
    contract = client.post(
        "/api/v1/goals/sg-writing/contracts",
        headers=member_headers,
        json={
            "cadence": "weekly",
            "time_minutes": 60,
            "dimension": "faith",
            "user_approved": True,
        },
    ).json()
    subscribed = client.post(
        f"/api/v1/contracts/{contract['contract_id']}/subscription",
        headers=member_headers,
        json={"partner_id": "agent-forge", "user_approved": True},
    )
    assert subscribed.status_code == 201
    return contract


def _create_draft(client, contract_id):
    return client.post(
        f"/api/v1/contracts/{contract_id}/instructions",
        headers=OWNER_HEADERS,
        json=INSTRUCTION_BODY,
    )


def _member_commits(client, member_headers, contract_id, kind, source_ref):
    response = client.post(
        f"/api/v1/contracts/{contract_id}/commits",
        headers=member_headers,
        json={
            "kind": kind,
            "done": "Accepted the instruction." if kind == "report" else None,
            "next_step": "Write the chapter I know best.",
            "source_ref": source_ref,
            "user_approved": True,
        },
    )
    assert response.status_code == 201


def _statuses(client, member_headers, contract_id) -> list[str]:
    listed = client.get(
        f"/api/v1/contracts/{contract_id}/instructions", headers=member_headers
    )
    assert listed.status_code == 200
    return [item["status"] for item in listed.json()["result"]]


def test_draft_is_private_until_the_owner_publishes_it(client, member_headers):
    contract = _setup_subscription(client, member_headers)

    draft = _create_draft(client, contract["contract_id"])
    assert draft.status_code == 201
    assert draft.json()["status"] == "draft"
    assert draft.json()["published_at"] is None
    assert _statuses(client, member_headers, contract["contract_id"]) == []

    published = client.patch(
        f"/api/v1/instructions/{draft.json()['instruction_id']}",
        headers=OWNER_HEADERS,
        json={"status": "published", "user_approved": True},
    )
    assert published.status_code == 200
    assert published.json()["published_at"]

    listed = client.get(
        f"/api/v1/contracts/{contract['contract_id']}/instructions",
        headers=member_headers,
    )
    item = listed.json()["result"][0]
    assert item["title"] == INSTRUCTION_BODY["title"]
    assert item["body"] == INSTRUCTION_BODY["body"]
    assert item["status"] == "proposed"


def test_owner_can_edit_a_draft_but_not_a_published_instruction(client, member_headers):
    contract = _setup_subscription(client, member_headers)
    instruction_id = _create_draft(client, contract["contract_id"]).json()[
        "instruction_id"
    ]

    edited = client.patch(
        f"/api/v1/instructions/{instruction_id}",
        headers=OWNER_HEADERS,
        json={"body": "A better wording.", "user_approved": True},
    )
    assert edited.status_code == 200
    assert edited.json()["body"] == "A better wording."
    assert edited.json()["status"] == "draft"

    client.patch(
        f"/api/v1/instructions/{instruction_id}",
        headers=OWNER_HEADERS,
        json={"status": "published", "user_approved": True},
    )
    late = client.patch(
        f"/api/v1/instructions/{instruction_id}",
        headers=OWNER_HEADERS,
        json={"body": "Too late.", "user_approved": True},
    )
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "instruction_not_draft"


def test_member_status_is_read_from_commits_that_refer_to_the_instruction(
    client, member_headers
):
    contract = _setup_subscription(client, member_headers)
    instruction_id = _create_draft(client, contract["contract_id"]).json()[
        "instruction_id"
    ]
    client.patch(
        f"/api/v1/instructions/{instruction_id}",
        headers=OWNER_HEADERS,
        json={"status": "published", "user_approved": True},
    )
    contract_id = contract["contract_id"]
    ref = f"instruction:{instruction_id}"

    assert _statuses(client, member_headers, contract_id) == ["proposed"]

    _member_commits(client, member_headers, contract_id, "planning", ref)
    assert _statuses(client, member_headers, contract_id) == ["accepted"]

    _member_commits(client, member_headers, contract_id, "report", ref)
    assert _statuses(client, member_headers, contract_id) == ["completed"]


def test_only_the_partner_owner_may_write_instructions(client, member_headers):
    contract = _setup_subscription(client, member_headers)

    as_member = client.post(
        f"/api/v1/contracts/{contract['contract_id']}/instructions",
        headers=member_headers,
        json=INSTRUCTION_BODY,
    )
    assert as_member.status_code == 403
    assert as_member.json()["detail"]["code"] == "partner_not_owned"

    assert (
        client.post(
            "/api/v1/goals",
            headers=member_headers,
            json={
                "goal_id": "sg-unsubscribed",
                "title": "Unsubscribed goal",
                "description": "No partner here.",
                "visibility": "public",
                "user_approved": True,
            },
        ).status_code
        == 201
    )
    unsubscribed = client.post(
        "/api/v1/goals/sg-unsubscribed/contracts",
        headers=member_headers,
        json={
            "cadence": "weekly",
            "time_minutes": 30,
            "dimension": "mind",
            "user_approved": True,
        },
    )
    assert unsubscribed.status_code == 201
    goalless = _create_draft(client, unsubscribed.json()["contract_id"])
    assert goalless.status_code == 404
    assert goalless.json()["detail"]["code"] == "subscription_not_found"


def test_instruction_is_invisible_to_everyone_but_owner_and_member(
    client, member_headers
):
    contract = _setup_subscription(client, member_headers)
    instruction_id = _create_draft(client, contract["contract_id"]).json()[
        "instruction_id"
    ]

    foreign = client.patch(
        f"/api/v1/instructions/{instruction_id}",
        headers=member_headers,
        json={"status": "published", "user_approved": True},
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"]["code"] == "instruction_not_found"


def test_advice_returns_the_published_instruction(client, member_headers):
    contract = _setup_subscription(client, member_headers)
    instruction_id = _create_draft(client, contract["contract_id"]).json()[
        "instruction_id"
    ]
    client.patch(
        f"/api/v1/instructions/{instruction_id}",
        headers=OWNER_HEADERS,
        json={"status": "published", "user_approved": True},
    )

    advice = client.get(
        f"/api/v1/contracts/{contract['contract_id']}/advice",
        headers=member_headers,
    )
    assert advice.status_code == 200
    body = advice.json()
    assert body["partner_id"] == "agent-forge"
    assert body["source"] == "partner"
    assert [item["instruction_id"] for item in body["instructions"]] == [instruction_id]
    assert body["recommended_next_steps"] == [INSTRUCTION_BODY["body"]]
    assert body["advice_text"] == INSTRUCTION_BODY["body"]
    assert "must" not in body["advice_text"].lower()


def test_compass_shows_instructions_to_the_member_and_drafts_to_the_owner(
    client, member_headers
):
    contract = _setup_subscription(client, member_headers)
    owner_contract = client.post(
        "/api/v1/goals/sg-writing/contracts",
        headers=OWNER_HEADERS,
        json={
            "cadence": "weekly",
            "time_minutes": 60,
            "dimension": "faith",
            "user_approved": True,
        },
    ).json()
    for headers, contract_id in ((OWNER_HEADERS, owner_contract["contract_id"]),):
        assert (
            client.post(
                f"/api/v1/contracts/{contract_id}/commits",
                headers=headers,
                json={"next_step": "Keep writing.", "user_approved": True},
            ).status_code
            == 201
        )
    # The member's Contract has no Commit and no next step: the Instruction
    # alone must bring the goal into the member's compass.
    draft_id = _create_draft(client, contract["contract_id"]).json()["instruction_id"]
    second_id = _create_draft(client, contract["contract_id"]).json()["instruction_id"]
    client.patch(
        f"/api/v1/instructions/{second_id}",
        headers=OWNER_HEADERS,
        json={"status": "published", "user_approved": True},
    )

    def items(headers):
        payload = client.get("/api/v1/compass/shared-goals", headers=headers).json()
        return [
            goal
            for block in payload["dimensions"]
            for goal in block["goals"]
            if goal["goal_id"] == "sg-writing"
        ]

    (member_item,) = items(member_headers)
    assert [i["instruction_id"] for i in member_item["instructions"]] == [second_id]
    assert member_item["instructions"][0]["status"] == "proposed"
    assert "drafts" not in member_item
    assert (
        client.get("/api/v1/compass/shared-goals", headers=member_headers).json()[
            "drafts"
        ]
        == []
    )

    # Drafts are requests to the partner owner, not steps of the owner's goals:
    # they travel as one list of the feed, with the goal and the member named.
    (owner_item,) = items(OWNER_HEADERS)
    assert "drafts" not in owner_item
    assert owner_item["instructions"] == []
    feed = client.get("/api/v1/compass/shared-goals", headers=OWNER_HEADERS).json()
    (draft,) = feed["drafts"]
    assert draft["instruction_id"] == draft_id
    assert draft["body"] == INSTRUCTION_BODY["body"]
    assert draft["status"] == "draft"
    assert draft["goal_id"] == "sg-writing"
    assert draft["member"]["username"] == "member"


def test_owner_gets_drafts_without_a_contract_on_the_goal(client, member_headers):
    """A draft is a request to the partner owner: it reaches the owner even when
    the owner has no Contract on the member's goal."""
    contract = _setup_subscription(client, member_headers)
    draft_id = _create_draft(client, contract["contract_id"]).json()["instruction_id"]

    feed = client.get("/api/v1/compass/shared-goals", headers=OWNER_HEADERS).json()

    assert [d["instruction_id"] for d in feed["drafts"]] == [draft_id]
    assert [
        goal["goal_id"] for block in feed["dimensions"] for goal in block["goals"]
    ] == []
