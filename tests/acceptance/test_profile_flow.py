"""Acceptance tests for the profile endpoints: /me and /texts.

The text-site directory (`/texts`) lists which users publish texts from which
public repository, so it exposes identity + repo URL only — never ids or goals.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

TEST_AGENT_HEADERS = {"X-Agent-Key-Id": "test-agent-key"}
BOOTSTRAPPED_USER_ID = "00000000-0000-4000-8000-000000000001"

PUBLIC_REPO = "https://github.com/bongiozzo/whattodo"


@contextmanager
def _engine(database_url: str) -> Iterator[Engine]:
    """Engine that is always disposed.

    `filterwarnings = error` turns the ResourceWarning of a GC'd sqlite
    connection into a test failure, so nothing here leaks an engine.
    """
    engine = create_engine(database_url)
    try:
        yield engine
    finally:
        engine.dispose()


def _add_user(client, *, user_id: str, username: str, display_name: str) -> None:
    """Insert a second user straight into the tmp sqlite file.

    Seeding through the HTTP seed endpoints would drag in goals/commits, and
    /texts must be proven to work from user rows alone.
    """
    database_url = str(client.app.state.database_url)
    with _engine(database_url) as engine:
        with Session(engine) as session:
            session.execute(
                text(
                    "INSERT INTO users (id, username, display_name, created_at)"
                    " VALUES (:id, :username, :display_name, :created_at)"
                ),
                {
                    "id": user_id,
                    "username": username,
                    "display_name": display_name,
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            session.commit()


def test_me_returns_profile_with_empty_public_repo(client):
    response = client.get("/api/v1/me", headers=TEST_AGENT_HEADERS)

    assert response.status_code == 200
    assert response.json() == {
        "id": BOOTSTRAPPED_USER_ID,
        "username": "bongiozzo",
        "display_name": "bongiozzo (I Am)",
        "public_repo": None,
    }


def test_patch_me_sets_public_repo_and_roundtrips(client):
    patch_response = client.patch(
        "/api/v1/me",
        headers=TEST_AGENT_HEADERS,
        json={"public_repo": PUBLIC_REPO},
    )
    assert patch_response.status_code == 200
    assert patch_response.json()["public_repo"] == PUBLIC_REPO

    get_response = client.get("/api/v1/me", headers=TEST_AGENT_HEADERS)
    assert get_response.status_code == 200
    assert get_response.json()["public_repo"] == PUBLIC_REPO


def test_patch_me_with_null_clears_public_repo(client):
    client.patch(
        "/api/v1/me",
        headers=TEST_AGENT_HEADERS,
        json={"public_repo": PUBLIC_REPO},
    )

    clear_response = client.patch(
        "/api/v1/me",
        headers=TEST_AGENT_HEADERS,
        json={"public_repo": None},
    )
    assert clear_response.status_code == 200
    assert clear_response.json()["public_repo"] is None

    get_response = client.get("/api/v1/me", headers=TEST_AGENT_HEADERS)
    assert get_response.status_code == 200
    assert get_response.json()["public_repo"] is None


@pytest.mark.parametrize(
    "value",
    ["ftp://example.com", "not-a-url", "https://", "http:// space.test"],
)
def test_patch_me_rejects_non_http_urls(client, value):
    response = client.patch(
        "/api/v1/me",
        headers=TEST_AGENT_HEADERS,
        json={"public_repo": value},
    )
    assert response.status_code == 422


def test_me_endpoints_require_agent_key(client):
    get_response = client.get("/api/v1/me")
    assert get_response.status_code == 401
    assert get_response.json()["detail"]["code"] == "invalid_agent_key"

    patch_response = client.patch("/api/v1/me", json={"public_repo": PUBLIC_REPO})
    assert patch_response.status_code == 401
    assert patch_response.json()["detail"]["code"] == "invalid_agent_key"


def test_texts_endpoint_requires_agent_key(client):
    response = client.get("/api/v1/texts")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_agent_key"


def test_texts_lists_only_users_with_public_repo(client):
    # The bootstrapped user has no public_repo yet, so the directory is empty
    # for a database that holds only users without a repo.
    _add_user(
        client,
        user_id="00000000-0000-4000-8000-0000000000aa",
        username="zoe",
        display_name="zoe (quiet)",
    )
    empty_response = client.get("/api/v1/texts", headers=TEST_AGENT_HEADERS)
    assert empty_response.status_code == 200
    assert empty_response.json() == {"texts": []}

    # A second user publishes texts; the bootstrapped user follows.
    _add_user(
        client,
        user_id="00000000-0000-4000-8000-0000000000bb",
        username="anna",
        display_name="anna (writer)",
    )
    with _engine(str(client.app.state.database_url)) as engine:
        with Session(engine) as session:
            session.execute(
                text(
                    "UPDATE users SET public_repo = :repo"
                    " WHERE username = 'anna'"
                ),
                {"repo": "https://github.com/anna/texts"},
            )
            session.commit()

    client.patch(
        "/api/v1/me",
        headers=TEST_AGENT_HEADERS,
        json={"public_repo": PUBLIC_REPO},
    )

    response = client.get("/api/v1/texts", headers=TEST_AGENT_HEADERS)
    assert response.status_code == 200
    assert response.json() == {
        "texts": [
            {
                "username": "anna",
                "display_name": "anna (writer)",
                "public_repo": "https://github.com/anna/texts",
            },
            {
                "username": "bongiozzo",
                "display_name": "bongiozzo (I Am)",
                "public_repo": PUBLIC_REPO,
            },
        ]
    }

    # Identity-only contract: no user id, no goals data, no extra keys.
    for entry in response.json()["texts"]:
        assert set(entry) == {"username", "display_name", "public_repo"}
