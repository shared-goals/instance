from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy import text as sa_text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    username: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    # Public text repository the user publishes from; NULL means "no texts".
    public_repo: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class AgentKey(Base):
    __tablename__ = "agent_keys"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class Goal(Base):
    """One goal. A public goal has no owner and is unique by id across the
    instance; a private goal belongs to one user and is unique by id inside
    that user's scope, so two people may each have their own `sg-health`."""

    __tablename__ = "goals"

    # Surrogate key: `id` alone is not unique anymore (a private goal id is
    # scoped to its owner), so references point at `row_id`.
    row_id: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, nullable=False)
    # NULL owner = public. `visibility` keeps the API wording ("public",
    # "personal"); the owner is the scope truth.
    owner_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=False)
    visibility: Mapped[str] = mapped_column(String, nullable=False)
    instance_id: Mapped[str] = mapped_column(String, nullable=False, default="default")
    moderation_status: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    __table_args__ = (
        Index(
            "ux_goals_public_id",
            "id",
            unique=True,
            sqlite_where=sa_text("owner_user_id IS NULL"),
        ),
        Index(
            "ux_goals_private_scope",
            "owner_user_id",
            "id",
            unique=True,
            sqlite_where=sa_text("owner_user_id IS NOT NULL"),
        ),
    )


class Contract(Base):
    __tablename__ = "contracts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    goal_row_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("goals.row_id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # What the member's work on the goal is mostly about: faith, will, feeling
    # or mind. Nullable only so SQLite can add the column to old databases; the
    # API requires it for every new Contract.
    dimension: Mapped[str | None] = mapped_column(String, nullable=True)
    cadence: Mapped[str] = mapped_column(String, nullable=False)
    time_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class Partner(Base):
    """A partner connector, owned by one user; its agent acts for the owner."""

    __tablename__ = "partners"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # What a member reads when the skill offers the partner at a join.
    name: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    goals: Mapped[list["PartnerGoal"]] = relationship(
        back_populates="partner", cascade="all, delete-orphan"
    )


class PartnerGoal(Base):
    """One goal a partner serves; a partner serves one or more goals."""

    __tablename__ = "partner_goals"

    partner_id: Mapped[str] = mapped_column(
        String, ForeignKey("partners.id", ondelete="CASCADE"), primary_key=True
    )
    # Partners serve public goals only, so the reference is unambiguous.
    goal_row_id: Mapped[str] = mapped_column(
        String, ForeignKey("goals.row_id", ondelete="CASCADE"), primary_key=True
    )
    goal: Mapped["Goal"] = relationship()
    partner: Mapped["Partner"] = relationship(back_populates="goals")


class Subscription(Base):
    """A member's Contract linked to one partner."""

    __tablename__ = "subscriptions"

    contract_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("contracts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    partner_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("partners.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class Instruction(Base):
    """An Action Plan item a partner gives a member for one Contract.

    `status` stores only what the partner decided: draft or published. Whether
    the member accepted or completed it is read from the member's Commits that
    carry `source_ref = instruction:<id>`.
    """

    __tablename__ = "instructions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    contract_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False,
    )
    partner_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("partners.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    body: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="draft")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Commit(Base):
    __tablename__ = "commits"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    contract_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False,
    )
    time_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    done: Mapped[str | None] = mapped_column(String, nullable=True)
    next_step: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, default="report")
    happy_moment: Mapped[str | None] = mapped_column(String, nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
