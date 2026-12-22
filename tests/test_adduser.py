"""`make adduser`: a member of the instance and the lines the person passes to
an agent."""

import contextlib
import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from shared_goals_instance import adduser
from shared_goals_instance.app import create_app
from shared_goals_instance.models import AgentKey, User

URL = "https://sg.example.org"


@pytest.fixture(autouse=True)
def database_url(tmp_path, monkeypatch) -> str:
    """A fresh instance database. Every test gets it as the default too, so a
    test without `--database` can never reach the database beside the package."""
    url = f"sqlite:///{tmp_path / 'shared_goals.db'}"
    monkeypatch.setenv("SHARED_GOALS_DATABASE_URL", url)
    with TestClient(create_app(database_url=url)):
        yield url


@contextlib.contextmanager
def _session(database_url: str):
    engine = create_engine(database_url)
    try:
        with sessionmaker(bind=engine)() as session:
            yield session
    finally:
        engine.dispose()


def member_keys(database_url: str) -> list[tuple[str, str, bool]]:
    """The keys `adduser` made: the instance's own first key is not one."""
    return [row for row in _rows(database_url) if row[1].startswith("sg_")]


def _rows(database_url: str) -> list[tuple[str, str, bool]]:
    with _session(database_url) as session:
        keys = session.scalars(select(AgentKey)).all()
        return [(key.user_id, key.id, key.is_active) for key in keys]


def test_adduser_creates_a_member_with_one_active_key(database_url, capsys):
    """A member is a user and one active agent key. The terminal shows the
    lines the owner passes to the person, once."""
    code = adduser.main(["--url", URL, "andreevvs"])

    out = capsys.readouterr().out
    assert code == 0
    with _session(database_url) as session:
        user = session.scalar(select(User).where(User.username == "andreevvs"))
    assert user is not None
    own = [row for row in _rows(database_url) if row[0] == user.id]
    assert len(own) == 1 and own[0][2] is True
    assert re.fullmatch(r"sg_[0-9a-f]{32}", own[0][1])
    assert out == (
        "Install Shared Goals for me.\n"
        f"Instance: {URL}\n"
        f"My agent key: {own[0][1]}\n"
        "Guide: https://github.com/shared-goals/skill#for-agents\n"
    )


def test_a_member_who_exists_gets_a_new_key_and_loses_the_old_one(database_url, capsys):
    """`make adduser` on a member again is a reset: one new active key, the
    old one closed, the Contracts kept."""
    assert adduser.main(["--database", database_url, "--url", URL, "andreevvs"]) == 0
    first = member_keys(database_url)[0][1]
    capsys.readouterr()

    assert adduser.main(["--database", database_url, "--url", URL, "andreevvs"]) == 0

    keys = member_keys(database_url)
    assert [(key, active) for _, key, active in keys] == [
        (first, False),
        (keys[1][1], True),
    ]
    assert f"My agent key: {keys[1][1]}" in capsys.readouterr().out


def test_adduser_refuses_a_wrong_name(database_url, capsys):
    code = adduser.main(["--database", database_url, "--url", URL, "Bad Name!"])

    assert code == 2
    assert "letters" in capsys.readouterr().err
    assert member_keys(database_url) == []


def test_adduser_needs_the_address_of_the_instance(database_url):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = adduser.main(["--database", database_url, "andreevvs"])

    assert code == 2
    assert "SG_URL" in err.getvalue()
    with _session(database_url) as session:
        assert session.scalar(select(User).where(User.username == "andreevvs")) is None


def test_default_database_is_the_one_beside_the_package():
    path = Path(adduser.DEFAULT_DATABASE_URL.removeprefix("sqlite:///"))

    assert path.is_absolute() and path.name == "shared_goals.db"


def test_adduser_refuses_a_database_that_is_not_an_instance(tmp_path):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = adduser.main(
            ["--url", URL, "--database", f"sqlite:///{tmp_path / 'no.db'}", "x"]
        )

    assert code == 2
    assert "make run" in err.getvalue()
