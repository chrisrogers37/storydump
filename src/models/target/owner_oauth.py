"""Credentials for delegated reads and the history of personal stops."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from src.models.target.base import TargetBase
from src.models.target.columns import TZ, fk


def _connection():
    """The credential and its parent must belong to the same member and tenant."""
    return ForeignKeyConstraint(
        ["connection_id", "user_id", "workspace_id"],
        [
            "owner_read_connections.id",
            "owner_read_connections.user_id",
            "owner_read_connections.workspace_id",
        ],
        ondelete="CASCADE",
    )


class OwnerReadExchange(TargetBase):
    """A single decision, with only digests of the state and optional code."""

    __tablename__ = "owner_read_exchanges"

    connection_id = Column(UUID, primary_key=True)
    user_id = Column(UUID, nullable=False)
    workspace_id = Column(UUID, nullable=False)
    issuer = Column(Text, nullable=False)
    redirect_uri = Column(Text, nullable=False)
    state_hash = Column(Text, nullable=False)
    code_challenge = Column(Text, nullable=False)
    decided_at = Column(TZ)
    code_hash = Column(Text, unique=True)
    code_until = Column(TZ)
    consumed_at = Column(TZ)

    __table_args__ = (
        _connection(),
        CheckConstraint("state_hash ~ '^[0-9a-f]{64}$'", name="ck_owner_read_state"),
        CheckConstraint(
            "code_challenge ~ '^[A-Za-z0-9_-]{43}$'", name="ck_owner_read_s256"
        ),
        CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name="ck_owner_read_code"),
        CheckConstraint(
            "(code_hash IS NULL AND code_until IS NULL AND consumed_at IS NULL)"
            " OR (decided_at IS NOT NULL AND code_hash IS NOT NULL AND code_until IS NOT NULL)",
            name="ck_owner_read_decision",
        ),
    )


class OwnerReadRefresh(TargetBase):
    """Keep used digests for replay detection through the family's lifetime."""

    __tablename__ = "owner_read_refreshes"

    digest = Column(Text, primary_key=True)
    connection_id = Column(UUID, nullable=False)
    user_id = Column(UUID, nullable=False)
    workspace_id = Column(UUID, nullable=False)
    generation = Column(BigInteger, nullable=False)
    expires_at = Column(TZ, nullable=False)
    used_at = Column(TZ)

    __table_args__ = (
        _connection(),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="ck_owner_read_refresh"),
        CheckConstraint("generation > 0", name="ck_owner_read_generation"),
        UniqueConstraint(
            "connection_id", "generation", name="uq_owner_read_generation"
        ),
        Index(
            "uq_owner_read_unused",
            "connection_id",
            unique=True,
            postgresql_where=text("used_at IS NULL"),
        ),
    )


class OwnerReadRetirement(TargetBase):
    """An epoch ends once, even when its member withdraws access repeatedly."""

    __tablename__ = "owner_read_retirements"

    user_id = fk("owner_read_people.user_id", "CASCADE", primary_key=True)
    epoch = Column(BigInteger, primary_key=True)
    retired_at = Column(TZ, nullable=False, server_default=text("clock_timestamp()"))
    operation_id = Column(Text)

    __table_args__ = (
        UniqueConstraint("user_id", "operation_id", name="uq_owner_read_stop"),
        CheckConstraint(
            "octet_length(operation_id) BETWEEN 1 AND 100", name="ck_owner_read_stop"
        ),
        Index("ix_owner_read_retired", "retired_at"),
    )
