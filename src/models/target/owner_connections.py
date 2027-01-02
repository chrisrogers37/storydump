"""Delegated read access, distinct from the existing API and service tokens."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from src.models.target.base import TargetBase
from src.models.target.columns import TZ, fk, pk


class OwnerReadPerson(TargetBase):
    """A personal stop changes the epoch for every workspace in one update."""

    __tablename__ = "owner_read_people"

    user_id = fk("users.id", "CASCADE", primary_key=True)
    epoch = Column(BigInteger, nullable=False, server_default=text("0"))

    __table_args__ = (CheckConstraint("epoch >= 0", name="ck_owner_read_epoch"),)


class OwnerReadConnection(TargetBase):
    """One pending or approved selection bound to a membership and session."""

    __tablename__ = "owner_read_connections"

    id = pk()
    user_id = fk("owner_read_people.user_id", "CASCADE", nullable=False)
    workspace_id = Column(UUID, nullable=False)
    session_id = fk("session_tokens.id", "CASCADE", nullable=False)
    workspace_ref = Column(
        Text,
        nullable=False,
        unique=True,
        server_default=text("'ws_' || replace(gen_random_uuid()::text, '-', '')"),
    )
    epoch = Column(BigInteger, nullable=False)
    client_id = Column(Text, nullable=False)
    audience = Column(Text, nullable=False)
    resource = Column(Text, nullable=False)
    scopes = Column(ARRAY(Text), nullable=False)
    generation = Column(BigInteger, nullable=False, server_default=text("0"))
    created_at = Column(TZ, nullable=False, server_default=text("clock_timestamp()"))
    pending_until = Column(
        TZ,
        nullable=False,
        server_default=text("clock_timestamp() + interval '10 minutes'"),
    )
    approved_at = Column(TZ)
    revoked_at = Column(TZ)
    expires_at = Column(TZ)
    access_hash = Column(Text, unique=True)
    access_until = Column(TZ)
    first_read_at = Column(TZ)
    last_read_at = Column(TZ)

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "user_id", "workspace_id", name="uq_owner_read_subject"),
        CheckConstraint("audience IN ('cli','mcp')", name="ck_owner_read_audience"),
        CheckConstraint(
            "cardinality(scopes) > 0 AND array_position(scopes,NULL) IS NULL",
            name="ck_owner_read_scopes",
        ),
        CheckConstraint("access_hash ~ '^[0-9a-f]{64}$'", name="ck_owner_read_hash"),
        CheckConstraint(
            "(approved_at IS NULL AND generation = 0 AND access_hash IS NULL"
            " AND expires_at IS NULL AND access_until IS NULL)"
            " OR (approved_at IS NOT NULL AND generation > 0 AND access_hash IS NOT NULL"
            " AND expires_at IS NOT NULL AND access_until IS NOT NULL"
            " AND access_until <= expires_at)",
            name="ck_owner_read_approval",
        ),
        Index("ix_owner_read_person", "user_id", "workspace_id"),
        Index("ix_owner_read_session", "session_id"),
        Index("ix_owner_read_workspace", "workspace_id"),
    )


class OwnerReadCall(TargetBase):
    """Append-only outcomes without arguments, result data or credentials."""

    __tablename__ = "owner_read_calls"

    id = pk()
    connection_id = Column(UUID, nullable=False)
    user_id = Column(UUID, nullable=False)
    workspace_id = Column(UUID, nullable=False)
    generation = Column(BigInteger, nullable=False)
    operation = Column(Text, nullable=False)
    version = Column(Integer, nullable=False)
    outcome = Column(Text, nullable=False)
    occurred_at = Column(TZ, nullable=False, server_default=text("clock_timestamp()"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "user_id", "workspace_id"],
            [
                "owner_read_connections.id",
                "owner_read_connections.user_id",
                "owner_read_connections.workspace_id",
            ],
            ondelete="CASCADE",
        ),
        Index("ix_owner_read_latest", "connection_id", occurred_at.desc()),
    )


class OwnerReadIssued(TargetBase):
    """Prevent reuse of a retired handle even after its connection disappears."""

    __tablename__ = "owner_read_issued"

    digest = Column(Text, primary_key=True)
    __table_args__ = (
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="ck_owner_read_digest"),
    )


class OwnerChange(TargetBase):
    """Immutable review and one decision. Erasure follows its exact connection."""

    __tablename__ = "owner_changes"

    id = pk()
    connection_id = Column(UUID, nullable=False)
    user_id = Column(UUID, nullable=False)
    workspace_id = Column(UUID, nullable=False)
    generation = Column(BigInteger, nullable=False)
    operation = Column(Text, nullable=False)
    params = Column(JSONB, nullable=False)
    proposal = Column(JSONB, nullable=False)
    confirmation = Column(Text, nullable=False)
    created_at = Column(
        TZ, nullable=False, server_default=text("statement_timestamp()")
    )
    expires_at = Column(TZ, nullable=False)
    state = Column(Text, nullable=False, server_default=text("'pending'"))
    decided_at = Column(TZ)
    decided_via = Column(Text)
    review_ref = Column(Text)

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "user_id", "workspace_id"],
            [
                "owner_read_connections.id",
                "owner_read_connections.user_id",
                "owner_read_connections.workspace_id",
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "generation > 0 AND operation IN ('preview_settings','preview_reschedule','preview_publish','preview_plan','preview_story','preview_item','preview_source','preview_workspace','preview_mix','preview_team','preview_destination')"
            " AND confirmation IN ('browser','chat')"
            " AND expires_at > created_at AND expires_at <= created_at + interval '10 minutes'",
            name="ck_owner_change_review",
        ),
        CheckConstraint(
            "((state='verified' AND operation='preview_publish') = (review_ref IS NOT NULL))"
            " AND (review_ref IS NULL OR review_ref ~ '^[a-f0-9]{64}$') AND ("
            "(state = 'pending' AND decided_at IS NULL AND decided_via IS NULL)"
            " OR (state IN ('verified','declined','stale','refused','expired')"
            " AND decided_at IS NOT NULL AND decided_via IS NOT NULL"
            " AND decided_via IN ('browser','chat')"
            " AND (state <> 'verified' OR (decided_at < expires_at"
            " AND (decided_via = 'browser' OR confirmation = 'chat')))))",
            name="ck_owner_change_decision",
        ),
        Index("ix_owner_changes_latest", "connection_id", created_at.desc(), id.desc()),
    )
