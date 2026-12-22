"""Add a member to the instance: a user with one active agent key.

A member who exists gets a new key and loses the old ones. The terminal shows
the lines the owner passes to the person, who passes them to an agent. The key
is shown once, here, and stored nowhere else.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from shared_goals_instance.models import AgentKey, User

GUIDE = "https://github.com/shared-goals/skill#for-agents"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_URL = f"sqlite:///{ROOT / 'shared_goals.db'}"
USERNAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
URL = re.compile(r"https?://[^\s]+")


def add_member(database_url: str, username: str) -> str:
    """Give the user one active agent key, new or existing; return the key."""
    engine = create_engine(database_url)
    try:
        with sessionmaker(bind=engine)() as session:
            user = session.scalar(select(User).where(User.username == username))
            if user is None:
                user = User(
                    id=str(uuid4()),
                    username=username,
                    display_name=username,
                    created_at=datetime.now(UTC),
                )
                session.add(user)
                session.flush()
            for old in session.scalars(
                select(AgentKey).where(AgentKey.user_id == user.id)
            ):
                old.is_active = False
            key = f"sg_{secrets.token_hex(16)}"
            session.add(
                AgentKey(
                    id=key,
                    user_id=user.id,
                    is_active=True,
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
            return key
    finally:
        engine.dispose()


def prompt(instance_url: str, key: str) -> str:
    """The lines the person passes to an agent."""
    return (
        "Install Shared Goals for me.\n"
        f"Instance: {instance_url}\n"
        f"My agent key: {key}\n"
        f"Guide: {GUIDE}\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="adduser",
        description=(
            "Add a member to the instance and print the lines for the member's agent."
        ),
    )
    parser.add_argument(
        "username", help="the member's name: small letters, digits, - and _"
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("SG_URL", ""),
        help="the address of the instance, as a member's agent reaches it (or SG_URL)",
    )
    parser.add_argument(
        "--database",
        default=os.environ.get("SHARED_GOALS_DATABASE_URL", DEFAULT_DATABASE_URL),
        help=(
            "the database of the instance (default: shared_goals.db beside the package)"
        ),
    )
    args = parser.parse_args(argv)

    if not URL.fullmatch(args.url):
        print(
            "Give the address of the instance: "
            "make adduser USER=<name> SG_URL=https://…",
            file=sys.stderr,
        )
        return 2
    if not USERNAME.fullmatch(args.username):
        print(
            "A member's name has small letters, digits, - and _, "
            "and starts with a letter or a digit.",
            file=sys.stderr,
        )
        return 2
    try:
        key = add_member(args.database, args.username)
    except OperationalError:
        print(
            "The database is not an instance; run `make run` once to create it.",
            file=sys.stderr,
        )
        return 2
    except ValueError as error:
        print(str(error).capitalize(), file=sys.stderr)
        return 1
    print(prompt(args.url.rstrip("/"), key), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
