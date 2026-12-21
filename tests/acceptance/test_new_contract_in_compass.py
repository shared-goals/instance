"""A Contract enters the compass with a next step, an open Instruction, or no
Commit yet: a goal just joined has nothing of the first two, and the member
writes its first step under the goal in Compass.md."""

import pytest


@pytest.fixture()
def joined_goal(client, member_headers) -> dict:
    goal = client.post(
        "/api/v1/goals",
        headers=member_headers,
        json={
            "goal_id": "sg-new",
            "title": "New Goal",
            "description": "A goal.",
            "visibility": "public",
            "user_approved": True,
        },
    )
    assert goal.status_code == 201
    contract = client.post(
        "/api/v1/goals/sg-new/contracts",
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


def _compass_goals(client, member_headers) -> list[dict]:
    response = client.get("/api/v1/compass/shared-goals", headers=member_headers)
    assert response.status_code == 200
    return [goal for block in response.json()["dimensions"] for goal in block["goals"]]


def test_a_contract_without_commits_is_in_the_compass(
    client, member_headers, joined_goal
):
    goals = _compass_goals(client, member_headers)

    assert [(goal["goal_id"], goal["next_step_text"]) for goal in goals] == [
        ("sg-new", "")
    ]


def test_a_contract_whose_last_commit_names_no_next_step_is_left_out(
    client, member_headers, joined_goal
):
    """A report Commit with done work and no next step closes the goal: it
    leaves the compass until a new next step is planned."""
    commit = client.post(
        f"/api/v1/contracts/{joined_goal['contract_id']}/commits",
        headers=member_headers,
        json={
            "kind": "report",
            "done": "Finished it.",
            "next_step": None,
            "user_approved": True,
        },
    )
    assert commit.status_code == 201

    assert _compass_goals(client, member_headers) == []
