"""Goal scope: a private goal lives inside its owner's scope, a public goal
is unique by id across the instance."""

from fastapi.testclient import TestClient

GOAL = "/api/v1/goals"


OWNER_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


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
    """The instance owner's private goal is not in the member's catalog; the
    public one is."""
    assert (
        _create(
            client, OWNER_HEADERS, "sg-mine", "personal"
        ).status_code
        == 201
    )
    assert (
        _create(
            client, OWNER_HEADERS, "sg-shared", "public"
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
            client, OWNER_HEADERS, "sg-health", "personal"
        ).status_code
        == 201
    )
    assert _create(client, member_headers, "sg-health", "personal").status_code == 201
    again = _create(
        client, OWNER_HEADERS, "sg-health", "personal"
    )

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "goal_exists"


def test_a_public_goal_id_is_taken_across_the_instance(client, member_headers):
    assert (
        _create(
            client, OWNER_HEADERS, "sg-music", "public"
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
            client, OWNER_HEADERS, "sg-finance", "personal"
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
    owner = OWNER_HEADERS
    assert _create(client, owner, "sg-health", "personal").status_code == 201

    published = client.patch(
        f"{GOAL}/sg-health",
        headers=owner,
        json={
            "visibility": "public",
            "description": "Keep a steady health practice together.",
            "user_approved": True,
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
    owner = OWNER_HEADERS
    assert _create(client, owner, "sg-music", "personal").status_code == 201
    assert _create(client, member_headers, "sg-music", "public").status_code == 201

    published = client.patch(
        f"{GOAL}/sg-music",
        headers=owner,
        json={"visibility": "public", "user_approved": True},
    )

    assert published.status_code == 409
    assert published.json()["detail"]["code"] == "goal_exists"


def test_publishing_refuses_competitive_text(client):
    owner = OWNER_HEADERS
    assert _create(client, owner, "sg-rank", "personal").status_code == 201

    published = client.patch(
        f"{GOAL}/sg-rank",
        headers=owner,
        json={
            "visibility": "public",
            "description": "Let us rank people by effort.",
            "user_approved": True,
        },
    )

    assert published.status_code == 422
    assert published.json()["detail"]["code"] == "public_goal_rejected"


def test_a_public_goal_is_edited_by_the_instance_owner_only(client, member_headers):
    assert (
        _create(
            client, OWNER_HEADERS, "sg-open", "public"
        ).status_code
        == 201
    )

    stranger = client.patch(
        f"{GOAL}/sg-open",
        headers=member_headers,
        json={"description": "A stranger's wording.", "user_approved": True},
    )

    assert stranger.status_code == 403
    assert stranger.json()["detail"]["code"] == "not_goal_owner"


def test_goal_update_needs_the_persons_approval(client, member_headers):
    """A goal edit is a write: it carries the person's approval like every
    other write does."""
    assert _create(client, OWNER_HEADERS, "sg-open", "public").status_code == 201

    edited = client.patch(
        f"{GOAL}/sg-open",
        headers=OWNER_HEADERS,
        json={"description": "New wording without an approval."},
    )

    assert edited.status_code == 422


def test_public_text_is_moderated_on_every_edit(client):
    """The catalog text passes moderation whenever the goal is public, not
    only on the way from private to public."""
    assert _create(client, OWNER_HEADERS, "sg-open", "public").status_code == 201

    edited = client.patch(
        f"{GOAL}/sg-open",
        headers=OWNER_HEADERS,
        json={
            "description": "Let us rank people by effort.",
            "user_approved": True,
        },
    )

    assert edited.status_code == 422
    assert edited.json()["detail"]["code"] == "public_goal_rejected"


def test_making_a_public_goal_private_keeps_the_owner_in_step(client, member_headers):
    """A private goal lives in its owner's scope: taking a public goal
    private gives it to the editor, so other members read it as absent."""
    assert _create(client, OWNER_HEADERS, "sg-open", "public").status_code == 201

    taken = client.patch(
        f"{GOAL}/sg-open",
        headers=OWNER_HEADERS,
        json={"visibility": "personal", "user_approved": True},
    )

    assert taken.status_code == 200
    assert taken.json()["visibility"] == "personal"
    seen = client.get(GOAL, headers=member_headers).json()
    assert seen["goals"] == []


def test_a_private_goal_is_edited_by_its_owner_only(client, member_headers):
    assert (
        _create(
            client, OWNER_HEADERS, "sg-mine", "personal"
        ).status_code
        == 201
    )

    stranger = client.patch(
        f"{GOAL}/sg-mine",
        headers=member_headers,
        json={"description": "Not my goal.", "user_approved": True},
    )

    assert stranger.status_code == 404  # not visible to a stranger at all
