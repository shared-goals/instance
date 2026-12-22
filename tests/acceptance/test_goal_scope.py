"""Goal scope: a private goal lives inside its owner's scope, a public goal
is unique by id across the instance."""

from fastapi.testclient import TestClient

GOAL = "/api/v1/goals"


def _create(client: TestClient, headers: dict, goal_id: str, visibility: str) -> dict:
    return client.post(
        GOAL,
        headers=headers,
        json={
            "goal_id": goal_id,
            "title": goal_id.title(),
            "description": f"Work on {goal_id} step by step.",
            "visibility": visibility,
            "user_approved": True,
        },
    )


def test_a_private_goal_is_invisible_to_another_member(client, member_headers):
    """bongiozzo's private goal is not in the member's catalog; the public one
    is."""
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-mine", "personal"
        ).status_code
        == 201
    )
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-shared", "public"
        ).status_code
        == 201
    )

    seen = client.get(GOAL, headers=member_headers).json()["goals"]

    assert [goal["goal_id"] for goal in seen] == ["sg-shared"]


def test_two_members_may_each_have_their_own_private_goal_id(client, member_headers):
    """The same id in two scopes is two goals; the same id twice in one scope
    is refused."""
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-health", "personal"
        ).status_code
        == 201
    )
    assert _create(client, member_headers, "sg-health", "personal").status_code == 201
    again = _create(
        client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-health", "personal"
    )

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "goal_exists"


def test_a_public_goal_id_is_taken_across_the_instance(client, member_headers):
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-music", "public"
        ).status_code
        == 201
    )
    other = _create(client, member_headers, "sg-music", "public")

    assert other.status_code == 409
    assert other.json()["detail"]["code"] == "goal_exists"


def test_another_member_s_private_goal_cannot_be_joined(client, member_headers):
    """The join resolves the id inside the caller's scope: a private goal of
    another member reads as absent."""
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-finance", "personal"
        ).status_code
        == 201
    )

    joined = client.post(
        f"{GOAL}/sg-finance/contracts",
        headers=member_headers,
        json={
            "cadence": "weekly",
            "dimension": "mind",
            "user_approved": True,
        },
    )

    assert joined.status_code == 404
    assert joined.json()["detail"]["code"] == "goal_not_found"


def test_a_partner_serves_public_goals_only(client, member_headers):
    assert _create(client, member_headers, "sg-private", "personal").status_code == 201

    partner = client.post(
        "/api/v1/partners",
        headers=member_headers,
        json={
            "partner_id": "outside-forge",
            "name": "Outside Forge",
            "description": "Serves one public goal.",
            "goal_ids": ["sg-private"],
            "user_approved": True,
        },
    )

    assert partner.status_code == 422
    assert partner.json()["detail"]["code"] == "goal_not_public"


def test_the_owner_makes_a_private_goal_public(client, member_headers):
    """Publishing runs the same moderation and uniqueness rules as creation."""
    owner = {"X-Agent-Key-Id": "test-agent-key"}
    assert _create(client, owner, "sg-health", "personal").status_code == 201

    published = client.patch(
        f"{GOAL}/sg-health",
        headers=owner,
        json={
            "visibility": "public",
            "description": "Keep a steady health practice together.",
        },
    )

    assert published.status_code == 200
    body = published.json()
    assert body["visibility"] == "public"
    assert body["description"] == "Keep a steady health practice together."

    # Now the goal belongs to the instance: another member sees it.
    seen = client.get(GOAL, headers=member_headers).json()
    assert [goal["goal_id"] for goal in seen["goals"]] == ["sg-health"]


def test_publishing_refuses_a_taken_public_id(client, member_headers):
    owner = {"X-Agent-Key-Id": "test-agent-key"}
    assert _create(client, owner, "sg-music", "personal").status_code == 201
    assert _create(client, member_headers, "sg-music", "public").status_code == 201

    published = client.patch(
        f"{GOAL}/sg-music",
        headers=owner,
        json={"visibility": "public"},
    )

    assert published.status_code == 409
    assert published.json()["detail"]["code"] == "goal_exists"


def test_publishing_refuses_competitive_text(client):
    owner = {"X-Agent-Key-Id": "test-agent-key"}
    assert _create(client, owner, "sg-rank", "personal").status_code == 201

    published = client.patch(
        f"{GOAL}/sg-rank",
        headers=owner,
        json={"visibility": "public", "description": "Let us rank people by effort."},
    )

    assert published.status_code == 422
    assert published.json()["detail"]["code"] == "public_goal_rejected"


def test_a_public_goal_is_edited_by_the_instance_owner_only(client, member_headers):
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-open", "public"
        ).status_code
        == 201
    )

    stranger = client.patch(
        f"{GOAL}/sg-open",
        headers=member_headers,
        json={"description": "A stranger's wording."},
    )

    assert stranger.status_code == 403
    assert stranger.json()["detail"]["code"] == "not_goal_owner"


def test_a_private_goal_is_edited_by_its_owner_only(client, member_headers):
    assert (
        _create(
            client, {"X-Agent-Key-Id": "test-agent-key"}, "sg-mine", "personal"
        ).status_code
        == 201
    )

    stranger = client.patch(
        f"{GOAL}/sg-mine",
        headers=member_headers,
        json={"description": "Not my goal."},
    )

    assert stranger.status_code == 404  # not visible to a stranger at all
