import json

TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}


def _write_seed_file(path):
    payload = {
        "user": {
            "id": "00000000-0000-4000-8000-000000000001",
            "username": "bongiozzo",
            "display_name": "bongiozzo (I Am)",
        },
        "shared_goals": [
            {
                "goal_id": "sg-sharedgoals-dev",
                "title": "Shared Goals Development",
                "description": "Shared Goals Development seed.",
                "dimension": "faith",
                "hours_per_week": 5,
                "next_steps": [
                    "Unite Daily Compass with Shared Goals MVP development loop",
                    "Try Fabric for Daily Compass synthesis",
                ],
            },
            {
                "goal_id": "sg-homelab",
                "title": "Homelab",
                "description": "Homelab seed.",
                "dimension": "mind",
                "hours_per_week": 5,
                "next_steps": [
                    "Configure stable homelab infrastructure",
                    "Install or evaluate Keenetic MCP",
                ],
            },
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_seed_mvp_and_generate_shared_goals_section(client, tmp_path, monkeypatch):
    seed_file = tmp_path / "mvp-seed.json"
    _write_seed_file(seed_file)
    monkeypatch.setenv("SHARED_GOALS_MVP_SEED_FILE", str(seed_file))

    seed_response = client.post("/api/v1/admin/seed-mvp", headers=TEST_AGENT_HEADERS)

    assert seed_response.status_code == 200
    seed_payload = seed_response.json()
    assert seed_payload["user_id"] == "00000000-0000-4000-8000-000000000001"
    assert seed_payload["contracts_created"] >= 1
    assert seed_payload["commits_created"] >= 1

    section_response = client.get(
        "/api/v1/compass/shared-goals", headers=TEST_AGENT_HEADERS
    )

    assert section_response.status_code == 200
    payload = section_response.json()
    assert payload["generated_at"]
    assert payload["dimension_order"] == ["will", "feeling", "faith", "mind"]
    diagnostics = payload["hunger_diagnostics"]
    assert [item["dimension"] for item in diagnostics] == [
        "will",
        "feeling",
        "faith",
        "mind",
    ]
    # The seed made one Commit per Contract: faith and mind are fed, and each
    # Contract feeds only its own sphere.
    assert diagnostics[0]["last_fed_at"] is None
    assert diagnostics[1]["last_fed_at"] is None
    assert diagnostics[2]["last_fed_at"]
    assert diagnostics[3]["last_fed_at"]
    assert isinstance(payload["dimensions"], list)
    assert payload["dimensions"]
    assert [item["dimension"] for item in payload["dimensions"]] == [
        "will",
        "feeling",
        "faith",
        "mind",
    ]

    dim_index = {item["dimension"]: item for item in payload["dimensions"]}
    for key in ["faith", "will", "feeling", "mind"]:
        assert key in dim_index
        assert isinstance(dim_index[key]["goals"], list)

    found_homelab = False
    found_sharedgoals_dev = False
    sharedgoals_dev_dimensions = []
    sharedgoals_next_step_text = ""
    homelab_next_step_text = ""

    for dimension in payload["dimensions"]:
        dim_name = dimension["dimension"]
        for goal in dimension["goals"]:
            assert "goal_id" in goal
            assert "goal_tag" in goal
            assert "goal_title" in goal
            assert "contract" in goal
            assert "next_step_text" in goal
            assert isinstance(goal["next_step_text"], str)
            assert goal["next_step_text"]
            assert "private_source_text" not in goal
            assert "source_ref" not in goal
            if goal["goal_id"] == "sg-homelab":
                found_homelab = True
                assert "#" not in goal["next_step_text"]
                homelab_next_step_text = goal["next_step_text"]
            if goal["goal_id"] == "sg-sharedgoals-dev":
                found_sharedgoals_dev = True
                sharedgoals_dev_dimensions.append(dim_name)
                sharedgoals_next_step_text = goal["next_step_text"]

    assert found_homelab
    assert found_sharedgoals_dev
    assert sharedgoals_dev_dimensions == ["faith"]
    assert (
        "Unite Daily Compass with Shared Goals MVP development loop"
        in sharedgoals_next_step_text
    )
    assert "Try Fabric for Daily Compass synthesis" in sharedgoals_next_step_text
    assert "\n" in sharedgoals_next_step_text
    assert "Configure stable homelab infrastructure" in homelab_next_step_text
    assert "Install or evaluate Keenetic MCP" in homelab_next_step_text
    assert "\n" in homelab_next_step_text


def test_seed_mvp_is_idempotent(client, tmp_path, monkeypatch):
    seed_file = tmp_path / "mvp-seed.json"
    _write_seed_file(seed_file)
    monkeypatch.setenv("SHARED_GOALS_MVP_SEED_FILE", str(seed_file))

    first = client.post("/api/v1/admin/seed-mvp", headers=TEST_AGENT_HEADERS)
    second = client.post("/api/v1/admin/seed-mvp", headers=TEST_AGENT_HEADERS)

    assert first.status_code == 200
    assert second.status_code == 200
    second_payload = second.json()
    assert second_payload["goals_created"] == 0
    assert second_payload["contracts_created"] == 0
    assert second_payload["commits_created"] == 0
