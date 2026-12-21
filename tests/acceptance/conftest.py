"""A second platform user for acceptance tests that need two sides.

The `client` fixture comes with one user (`bongiozzo`, `test-agent-key`). Tests
about partners and members need another one: a member whose agent uses the
`member_headers` fixture.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from shared_goals_instance.models import AgentKey, User

MEMBER_AGENT_KEY_ID = "member-agent-key"
MEMBER_USER_ID = "00000000-0000-4000-8000-0000000000be"
MEMBER_USERNAME = "member"


@pytest.fixture()
def member_headers(client) -> dict[str, str]:
    """Headers of a second user with an active agent key, inserted directly."""
    engine = create_engine(str(client.app.state.database_url))
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            session.merge(
                User(
                    id=MEMBER_USER_ID,
                    username=MEMBER_USERNAME,
                    display_name="Member",
                    created_at=now,
                )
            )
            session.merge(
                AgentKey(
                    id=MEMBER_AGENT_KEY_ID,
                    user_id=MEMBER_USER_ID,
                    is_active=True,
                    created_at=now,
                )
            )
            session.commit()
    finally:
        engine.dispose()
    return {"X-Agent-Key-Id": MEMBER_AGENT_KEY_ID}
