from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)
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

    __table_args__ = (
        CheckConstraint("is_active IN (0, 1)", name="ck_agent_keys_is_active_bool"),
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
        CheckConstraint(
            "visibility IN ('public', 'personal')", name="ck_goals_visibility"
        ),
        # A public goal has no owner, a private one belongs to its owner.
        CheckConstraint(
            "(owner_user_id IS NULL) = (visibility = 'public')",
            name="ck_goals_owner_matches_visibility",
        ),
        CheckConstraint("length(title) > 0", name="ck_goals_title_nonempty"),
        CheckConstraint(
            "length(description) > 0", name="ck_goals_description_nonempty"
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
    # Nullable only so a legacy orphan contract whose goal is gone can keep
    # its row; values are restricted to the four spheres, and the API requires
    # one on every new Contract.
    dimension: Mapped[str | None] = mapped_column(String, nullable=True)
    cadence: Mapped[str] = mapped_column(String, nullable=False)
    time_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    __table_args__ = (
        CheckConstraint(
            "dimension IS NULL OR dimension IN ('faith', 'will', 'feeling', 'mind')",
            name="ck_contracts_dimension",
        ),
        CheckConstraint(
            "cadence IN ('daily', 'weekly', 'monthly', 'occasionally')",
            name="ck_contracts_cadence",
        ),
        CheckConstraint(
            "time_minutes IS NULL OR time_minutes >= 0",
            name="ck_contracts_time_nonnegative",
        ),
        CheckConstraint(
            "is_active IN (0, 1)", name="ck_contracts_is_active_bool"
        ),
        # At most one active Contract per member per goal (inactive history is
        # allowed); the index decides races that pass the pre-check together.
        Index(
            "ux_contracts_one_active",
            "user_id",
            "goal_row_id",
            unique=True,
            sqlite_where=sa_text("is_active = 1"),
        ),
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
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published')", name="ck_instructions_status"
        ),
        CheckConstraint(
            "status = 'draft' OR published_at IS NOT NULL",
            name="ck_instructions_published_at",
        ),
        CheckConstraint("length(title) > 0", name="ck_instructions_title_nonempty"),
        CheckConstraint("length(body) > 0", name="ck_instructions_body_nonempty"),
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
    __table_args__ = (
        CheckConstraint(
            "kind IN ('report', 'planning')", name="ck_commits_kind"
        ),
        CheckConstraint(
            "time_minutes IS NULL OR time_minutes >= 0",
            name="ck_commits_time_nonnegative",
        ),
        CheckConstraint(
            "is_public IN (0, 1)", name="ck_commits_is_public_bool"
        ),
    )
