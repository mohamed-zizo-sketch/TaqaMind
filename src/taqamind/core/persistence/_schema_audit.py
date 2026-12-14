"""SQLAlchemy definitions for audit."""

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import (
    JSONB,
    UUID,
)

from ._schema_base import metadata

# =============================================================================
# SCHEMA 8: audit (4 parent tables; monthly partitions filtered in env.py)
# =============================================================================
audit_chain_heads = Table(
    "audit_chain_heads",
    metadata,
    Column("chain_scope", Text, primary_key=True),
    Column("last_seq", BigInteger, nullable=False, server_default=text("0")),
    Column("last_occurred_at", DateTime(timezone=True), nullable=True),
    Column("last_event_sha256", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    schema="audit",
)

security_audit_events = Table(
    "security_audit_events",
    metadata,
    Column("audit_event_id", BigInteger, Identity(always=True), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("chain_scope", Text, nullable=False),
    Column("chain_seq", BigInteger, nullable=False),
    Column("canonical_encoding_version", SmallInteger, nullable=False, server_default=text("1")),
    Column("organization_id", UUID(as_uuid=True), nullable=True),
    Column("actor_user_id", UUID(as_uuid=True), nullable=True),
    Column("actor_role", Text, nullable=False),
    Column("event_category", Text, nullable=False),
    Column("action_code", Text, nullable=False),
    Column("target_schema", Text, nullable=True),
    Column("target_table", Text, nullable=True),
    Column("target_id", Text, nullable=True),
    Column("outcome", Text, nullable=False),
    Column("request_id", UUID(as_uuid=True), nullable=True),
    Column("ip_hash", LargeBinary, nullable=True),
    Column("metadata_redacted_jsonb", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("prev_chain_sha256", Text, nullable=False),
    Column("event_sha256", Text, nullable=False),
    PrimaryKeyConstraint("occurred_at", "audit_event_id", name="pk_security_audit_events"),
    UniqueConstraint("occurred_at", "chain_scope", "chain_seq", name="uq_sec_audit_chain_seq"),
    postgresql_partition_by="RANGE (occurred_at)",
    schema="audit",
)

Index(
    "idx_audit_events_org_keyset",
    security_audit_events.c.organization_id,
    security_audit_events.c.occurred_at.desc(),
    security_audit_events.c.audit_event_id.desc(),
    postgresql_include=[
        "actor_user_id",
        "actor_role",
        "event_category",
        "action_code",
        "outcome",
        "chain_scope",
        "chain_seq",
    ],
)
Index(
    "idx_audit_events_chain_seq",
    security_audit_events.c.chain_scope,
    security_audit_events.c.chain_seq.asc(),
    security_audit_events.c.occurred_at.asc(),
)
Index(
    "idx_audit_events_metadata_gin",
    security_audit_events.c.metadata_redacted_jsonb,
    postgresql_using="gin",
    postgresql_ops={"metadata_redacted_jsonb": "jsonb_path_ops"},
)

audit_export_checkpoints = Table(
    "audit_export_checkpoints",
    metadata,
    Column("checkpoint_id", BigInteger, Identity(always=True), primary_key=True),
    Column("partition_name", Text, nullable=False),
    Column("chain_scope", Text, nullable=False),
    Column("from_seq", BigInteger, nullable=False),
    Column("to_seq", BigInteger, nullable=False),
    Column("from_occurred_at", DateTime(timezone=True), nullable=False),
    Column("to_occurred_at", DateTime(timezone=True), nullable=False),
    Column("event_count", BigInteger, nullable=False),
    Column("chain_tip_sha256", Text, nullable=False),
    Column("external_worm_uri", Text, nullable=False),
    Column("exported_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("verified_at", DateTime(timezone=True), nullable=True),
    schema="audit",
)

legal_hold_records = Table(
    "legal_hold_records",
    metadata,
    Column(
        "legal_hold_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("scope_type", Text, nullable=False),
    Column("scope_id", Text, nullable=False),
    Column("reason_code", Text, nullable=False),
    Column(
        "placed_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("placed_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column(
        "released_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column("released_at", DateTime(timezone=True), nullable=True),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    schema="audit",
)

Index(
    "idx_legal_holds_org_active",
    legal_hold_records.c.organization_id,
    legal_hold_records.c.scope_type,
    legal_hold_records.c.scope_id,
    postgresql_where=text("status = 'active'"),
)
Index("idx_legal_holds_placed_by", legal_hold_records.c.placed_by_user_id)
Index("idx_legal_holds_released_by", legal_hold_records.c.released_by_user_id)
