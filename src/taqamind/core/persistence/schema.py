"""SQLAlchemy metadata for the deployed persistence foundation and DB-WP02/DB-WP03 schemas."""

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import (
    ARRAY,
    JSONB,
    TSTZRANGE,
    UUID,
    ExcludeConstraint,
)
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.types import UserDefinedType


class XID8(UserDefinedType):
    """PostgreSQL 64-bit transaction identifier (`xid8`)."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


ischema_names.setdefault("xid8", XID8)

DOMAIN_SCHEMAS = (
    "identity",
    "industrial",
    "ml",
    "analytics",
    "optimization",
    "integration",
    "operations",
    "audit",
)

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

# =============================================================================
# SCHEMA 1: identity (17 tables)
# =============================================================================
context_signing_keys = Table(
    "context_signing_keys",
    metadata,
    Column("key_id", SmallInteger, primary_key=True, autoincrement=False),
    Column("hmac_secret", LargeBinary, nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column(
        "rotated_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    ),
    CheckConstraint("key_id > 0", name="positive_id"),
    CheckConstraint("octet_length(hmac_secret) = 32", name="key_size"),
    schema="identity",
)

capability_registry = Table(
    "capability_registry",
    metadata,
    Column("capability_code", Text, primary_key=True),
    Column("operation_category", Text, nullable=False),
    Column("scope_level", Text, nullable=False),
    Column("min_factory_rank", SmallInteger, nullable=False),
    Column("description", Text, nullable=False),
    schema="identity",
)

organizations = Table(
    "organizations",
    metadata,
    Column(
        "organization_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("slug", Text, nullable=False, unique=True),
    Column("display_name", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("isolation_tier", Text, nullable=False, server_default=text("'shared_schema'")),
    Column("kms_key_alias", Text, nullable=False),
    Column("legal_hold_active", Boolean, nullable=False, server_default=text("false")),
    Column("offboarding_state", Text, nullable=False, server_default=text("'none'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    schema="identity",
)

factories = Table(
    "factories",
    metadata,
    Column(
        "factory_id",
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
    Column("sector_code", Text, nullable=False),
    Column("factory_code", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("timezone", Text, nullable=False, server_default=text("'UTC'")),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", name="uq_factories_org_factory"),
    UniqueConstraint(
        "organization_id", "factory_id", "sector_code", name="uq_factories_org_fac_sec"
    ),
    UniqueConstraint("organization_id", "factory_code", name="uq_factories_org_code"),
    schema="identity",
)

Index(
    "idx_factories_org_status_covering",
    factories.c.organization_id,
    factories.c.status,
    factories.c.factory_id,
    postgresql_include=["sector_code", "factory_code", "display_name", "timezone", "created_at"],
)

scientific_catalog_processes = Table(
    "scientific_catalog_processes",
    metadata,
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("contract_version", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("contract_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint("sector_code", "process_code", name="pk_scientific_catalog_processes"),
    schema="identity",
)

scientific_catalog_tasks = Table(
    "scientific_catalog_tasks",
    metadata,
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("platform_module", Text, nullable=False),
    Column("task_type", Text, nullable=False),
    Column("contract_version", Text, nullable=False),
    Column("contract_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint(
        "sector_code", "process_code", "task_id", name="pk_scientific_catalog_tasks"
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code"],
        [
            "identity.scientific_catalog_processes.sector_code",
            "identity.scientific_catalog_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_sci_tasks_process",
    ),
    schema="identity",
)

factory_enabled_processes = Table(
    "factory_enabled_processes",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'enabled'")),
    Column("enabled_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint(
        "organization_id",
        "factory_id",
        "sector_code",
        "process_code",
        name="pk_factory_enabled_processes",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code"],
        [
            "identity.factories.organization_id",
            "identity.factories.factory_id",
            "identity.factories.sector_code",
        ],
        ondelete="RESTRICT",
        name="fk_fac_enabled_proc_factory",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code"],
        [
            "identity.scientific_catalog_processes.sector_code",
            "identity.scientific_catalog_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_fac_enabled_proc_catalog",
    ),
    schema="identity",
)

system_role_templates = Table(
    "system_role_templates",
    metadata,
    Column("system_role_code", Text, primary_key=True),
    Column("display_name", Text, nullable=False),
    Column("is_admin_role", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    schema="identity",
)

system_role_template_permissions = Table(
    "system_role_template_permissions",
    metadata,
    Column(
        "system_role_code",
        Text,
        ForeignKey("identity.system_role_templates.system_role_code", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "permission_code",
        Text,
        ForeignKey("identity.capability_registry.capability_code", ondelete="RESTRICT"),
        nullable=False,
    ),
    PrimaryKeyConstraint("system_role_code", "permission_code", name="pk_sys_role_tpl_perms"),
    schema="identity",
)

users = Table(
    "users",
    metadata,
    Column(
        "user_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("email_normalized", Text, nullable=False, unique=True),
    Column("display_name", Text, nullable=False),
    Column("account_status", Text, nullable=False, server_default=text("'active'")),
    Column("mfa_enforced", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    schema="identity",
)

user_credentials = Table(
    "user_credentials",
    metadata,
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column("password_hash", Text, nullable=False),
    Column("password_algo_version", SmallInteger, nullable=False, server_default=text("1")),
    Column("mfa_secret_ciphertext", LargeBinary, nullable=True),
    Column("kms_key_id", Text, nullable=True),
    Column("failed_login_count", SmallInteger, nullable=False, server_default=text("0")),
    Column("locked_until", DateTime(timezone=True), nullable=True),
    Column(
        "password_rotated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")
    ),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    schema="identity",
)

roles = Table(
    "roles",
    metadata,
    Column(
        "role_id",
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
    Column("role_code", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("is_protected_system_role", Boolean, nullable=False, server_default=text("false")),
    Column(
        "source_template_code",
        Text,
        ForeignKey("identity.system_role_templates.system_role_code", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "role_id", name="uq_roles_org_role"),
    UniqueConstraint("organization_id", "role_code", name="uq_roles_org_code"),
    schema="identity",
)

Index("idx_roles_template", roles.c.source_template_code)

role_permissions = Table(
    "role_permissions",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("role_id", UUID(as_uuid=True), nullable=False),
    Column(
        "permission_code",
        Text,
        ForeignKey("identity.capability_registry.capability_code", ondelete="RESTRICT"),
        nullable=False,
    ),
    PrimaryKeyConstraint(
        "organization_id", "role_id", "permission_code", name="pk_role_permissions"
    ),
    ForeignKeyConstraint(
        ["organization_id", "role_id"],
        ["identity.roles.organization_id", "identity.roles.role_id"],
        ondelete="CASCADE",
        name="fk_role_permissions_role",
    ),
    schema="identity",
)

organization_memberships = Table(
    "organization_memberships",
    metadata,
    Column(
        "membership_id",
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
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("role_id", UUID(as_uuid=True), nullable=False),
    Column("membership_status", Text, nullable=False, server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("organization_id", "user_id", name="uq_org_memberships_org_user"),
    UniqueConstraint("organization_id", "membership_id", name="uq_org_memberships_org_mem"),
    ForeignKeyConstraint(
        ["organization_id", "role_id"],
        ["identity.roles.organization_id", "identity.roles.role_id"],
        ondelete="RESTRICT",
        name="fk_org_memberships_role",
    ),
    schema="identity",
)

Index(
    "idx_org_memberships_user_active",
    organization_memberships.c.user_id,
    organization_memberships.c.organization_id,
    postgresql_include=["membership_id", "role_id", "membership_status"],
    postgresql_where=text("membership_status = 'active' AND revoked_at IS NULL"),
)
Index(
    "idx_org_memberships_org_role",
    organization_memberships.c.organization_id,
    organization_memberships.c.role_id,
    postgresql_where=text("membership_status = 'active' AND revoked_at IS NULL"),
)

factory_access_grants = Table(
    "factory_access_grants",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("membership_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("access_level", Text, nullable=False),
    Column(
        "granted_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("granted_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    PrimaryKeyConstraint(
        "organization_id", "membership_id", "factory_id", name="pk_factory_access_grants"
    ),
    ForeignKeyConstraint(
        ["organization_id", "membership_id"],
        [
            "identity.organization_memberships.organization_id",
            "identity.organization_memberships.membership_id",
        ],
        ondelete="RESTRICT",
        name="fk_fac_grants_membership",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id"],
        ["identity.factories.organization_id", "identity.factories.factory_id"],
        ondelete="RESTRICT",
        name="fk_fac_grants_factory",
    ),
    schema="identity",
)

Index(
    "idx_factory_grants_active_lookup",
    factory_access_grants.c.organization_id,
    factory_access_grants.c.membership_id,
    factory_access_grants.c.factory_id,
    postgresql_include=["access_level"],
    postgresql_where=text("revoked_at IS NULL"),
)
Index(
    "idx_factory_grants_factory",
    factory_access_grants.c.organization_id,
    factory_access_grants.c.factory_id,
    factory_access_grants.c.membership_id,
    postgresql_include=["access_level"],
    postgresql_where=text("revoked_at IS NULL"),
)
Index("idx_factory_grants_granted_by", factory_access_grants.c.granted_by_user_id)

auth_sessions = Table(
    "auth_sessions",
    metadata,
    Column(
        "session_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "active_organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("session_token_hash", LargeBinary, nullable=False, unique=True),
    Column("ip_hash", LargeBinary, nullable=True),
    Column("user_agent_hash", LargeBinary, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("last_seen_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    ForeignKeyConstraint(
        ["active_organization_id", "user_id"],
        [
            "identity.organization_memberships.organization_id",
            "identity.organization_memberships.user_id",
        ],
        ondelete="RESTRICT",
        name="fk_auth_sessions_membership",
    ),
    schema="identity",
)

Index(
    "idx_auth_sessions_user_active",
    auth_sessions.c.user_id,
    auth_sessions.c.expires_at.desc(),
    postgresql_where=text("revoked_at IS NULL"),
)
Index(
    "idx_auth_sessions_org_user",
    auth_sessions.c.active_organization_id,
    auth_sessions.c.user_id,
)

auth_tokens = Table(
    "auth_tokens",
    metadata,
    Column(
        "token_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column("token_purpose", Text, nullable=False),
    Column("token_hash", LargeBinary, nullable=False, unique=True),
    Column("token_family_id", UUID(as_uuid=True), nullable=True),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("consumed_at", DateTime(timezone=True), nullable=True),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    schema="identity",
)

Index(
    "idx_auth_tokens_user_purpose",
    auth_tokens.c.user_id,
    auth_tokens.c.token_purpose,
    auth_tokens.c.expires_at.desc(),
    postgresql_where=text("revoked_at IS NULL AND consumed_at IS NULL"),
)
Index("idx_auth_tokens_org", auth_tokens.c.organization_id)

# =============================================================================
# SCHEMA 2: industrial (9 tables)
# =============================================================================
artifact_blobs = Table(
    "artifact_blobs",
    metadata,
    Column(
        "artifact_id",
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
    Column("factory_id", UUID(as_uuid=True), nullable=True),
    Column("artifact_scope", Text, nullable=False, server_default=text("'factory'")),
    Column("content_sha256", Text, nullable=False),
    Column("byte_size", BigInteger, nullable=False),
    Column("media_type", Text, nullable=False),
    Column("storage_bucket", Text, nullable=False),
    Column("storage_key", Text, nullable=False),
    Column("storage_generation", BigInteger, nullable=False, server_default=text("1")),
    Column("kms_key_ref", Text, nullable=False),
    Column("classification", Text, nullable=False),
    Column("scan_status", Text, nullable=False, server_default=text("'pending'")),
    Column("scanner_attestation_sha256", Text, nullable=True),
    Column("scanned_at", DateTime(timezone=True), nullable=True),
    Column("scanned_by_role", Text, nullable=True),
    Column("lifecycle_state", Text, nullable=False, server_default=text("'pending_admission'")),
    Column("deletion_fence_token", BigInteger, nullable=False, server_default=text("0")),
    Column("deletion_started_at", DateTime(timezone=True), nullable=True),
    Column("deletion_worker_id", Text, nullable=True),
    Column("legal_hold_count", Integer, nullable=False, server_default=text("0")),
    Column("retention_until", DateTime(timezone=True), nullable=True),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "artifact_id", name="uq_artifact_blobs_org_art"),
    UniqueConstraint(
        "storage_bucket", "storage_key", "storage_generation", name="uq_artifact_blobs_loc_gen"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id"],
        ["identity.factories.organization_id", "identity.factories.factory_id"],
        ondelete="RESTRICT",
        name="fk_artifact_blobs_factory",
    ),
    schema="industrial",
)

Index(
    "uq_artifact_blobs_active_content",
    artifact_blobs.c.organization_id,
    artifact_blobs.c.content_sha256,
    artifact_blobs.c.media_type,
    unique=True,
    postgresql_where=text(
        "lifecycle_state <> 'deleted' AND storage_bucket <> 'taqamind-worker-private'"
    ),
)
Index(
    "idx_artifact_blobs_org_active_lookup",
    artifact_blobs.c.organization_id,
    artifact_blobs.c.created_at.desc(),
    artifact_blobs.c.artifact_id,
    postgresql_include=[
        "factory_id",
        "artifact_scope",
        "content_sha256",
        "byte_size",
        "media_type",
        "storage_generation",
        "scan_status",
        "lifecycle_state",
        "legal_hold_count",
    ],
    postgresql_where=text("lifecycle_state <> 'deleted'"),
)
Index(
    "idx_artifact_blobs_stuck_deleting",
    artifact_blobs.c.deletion_started_at.asc(),
    postgresql_where=text("lifecycle_state = 'deleting'"),
)

upload_records = Table(
    "upload_records",
    metadata,
    Column(
        "upload_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    Column(
        "uploaded_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("sanitized_filename", Text, nullable=False),
    Column("ingestion_status", Text, nullable=False, server_default=text("'staged'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "upload_id", name="uq_upload_records_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_upload_records_process",
    ),
    ForeignKeyConstraint(
        ["organization_id", "artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_upload_records_artifact",
    ),
    schema="industrial",
)

Index(
    "idx_upload_records_org_factory_created",
    upload_records.c.organization_id,
    upload_records.c.factory_id,
    upload_records.c.created_at.desc(),
    upload_records.c.upload_id,
    postgresql_include=["sector_code", "process_code", "artifact_id", "ingestion_status"],
)
Index("idx_upload_records_artifact", upload_records.c.organization_id, upload_records.c.artifact_id)
Index("idx_upload_records_user", upload_records.c.uploaded_by_user_id)

datasets = Table(
    "datasets",
    metadata,
    Column(
        "dataset_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("purpose", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "dataset_id", name="uq_datasets_scope"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "sector_code",
        "process_code",
        "task_id",
        "dataset_id",
        name="uq_datasets_task_scope",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_datasets_process",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_datasets_task",
    ),
    schema="industrial",
)

Index(
    "idx_datasets_org_factory_task",
    datasets.c.organization_id,
    datasets.c.factory_id,
    datasets.c.task_id,
    datasets.c.created_at.desc(),
    datasets.c.dataset_id,
    postgresql_include=["sector_code", "process_code", "purpose", "display_name", "status"],
)

dataset_revisions = Table(
    "dataset_revisions",
    metadata,
    Column(
        "revision_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("dataset_id", UUID(as_uuid=True), nullable=False),
    Column("revision_number", Integer, nullable=False),
    Column("parent_revision_id", UUID(as_uuid=True), nullable=True),
    Column("upload_id", UUID(as_uuid=True), nullable=False),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    Column("row_count", Integer, nullable=False),
    Column("canonical_content_sha256", Text, nullable=False),
    Column("contract_sha256", Text, nullable=False),
    Column("schema_fingerprint_sha256", Text, nullable=False),
    Column("feature_identities_jsonb", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("is_synthetic_reference", Boolean, nullable=False, server_default=text("false")),
    Column("status", Text, nullable=False, server_default=text("'registered'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "dataset_id", "revision_number", name="uq_drev_org_ds_num"),
    UniqueConstraint("organization_id", "factory_id", "revision_id", name="uq_drev_org_fac_rev"),
    UniqueConstraint(
        "organization_id", "factory_id", "dataset_id", "revision_id", name="uq_drev_full_scope"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_id"],
        [
            "industrial.datasets.organization_id",
            "industrial.datasets.factory_id",
            "industrial.datasets.dataset_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_dataset",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_id", "parent_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.dataset_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_parent_revision",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "upload_id"],
        [
            "industrial.upload_records.organization_id",
            "industrial.upload_records.factory_id",
            "industrial.upload_records.upload_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_upload",
    ),
    ForeignKeyConstraint(
        ["organization_id", "artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_drev_artifact",
    ),
    schema="industrial",
)

Index(
    "idx_dataset_revisions_org_dataset_rev",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.dataset_id,
    dataset_revisions.c.revision_number.desc(),
    dataset_revisions.c.revision_id,
    postgresql_include=[
        "factory_id",
        "parent_revision_id",
        "row_count",
        "status",
        "is_synthetic_reference",
        "canonical_content_sha256",
        "schema_fingerprint_sha256",
        "created_at",
    ],
)
Index(
    "idx_dataset_revisions_artifact",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.artifact_id,
)
Index(
    "idx_dataset_revisions_upload",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.factory_id,
    dataset_revisions.c.upload_id,
)
Index(
    "idx_dataset_revisions_parent",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.factory_id,
    dataset_revisions.c.dataset_id,
    dataset_revisions.c.parent_revision_id,
)

dataset_revision_status_events = Table(
    "dataset_revision_status_events",
    metadata,
    Column(
        "revision_status_event_id",
        BigInteger,
        Identity(always=True),
        primary_key=True,
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("status", Text, nullable=False),
    Column(
        "changed_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("reason", Text, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_status_events_rev",
    ),
    schema="industrial",
)

Index(
    "idx_dataset_rev_status_events_rev",
    dataset_revision_status_events.c.organization_id,
    dataset_revision_status_events.c.revision_id,
    dataset_revision_status_events.c.occurred_at.desc(),
)
Index(
    "idx_dataset_rev_status_events_actor",
    dataset_revision_status_events.c.changed_by_user_id,
)

mapping_and_unit_approvals = Table(
    "mapping_and_unit_approvals",
    metadata,
    Column(
        "approval_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("mapping_spec_jsonb", JSONB, nullable=False),
    Column("unit_conversions_jsonb", JSONB, nullable=False),
    Column("spec_sha256", Text, nullable=False),
    Column("approval_status", Text, nullable=False, server_default=text("'approved'")),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("approved_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id", "revision_id", "spec_sha256", name="uq_map_app_org_rev_sha"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_map_app_rev",
    ),
    schema="industrial",
)

Index(
    "idx_mapping_approvals_rev",
    mapping_and_unit_approvals.c.organization_id,
    mapping_and_unit_approvals.c.factory_id,
    mapping_and_unit_approvals.c.revision_id,
    mapping_and_unit_approvals.c.approved_at.desc(),
)
Index("idx_mapping_approvals_actor", mapping_and_unit_approvals.c.approved_by_user_id)

validation_and_readiness_records = Table(
    "validation_and_readiness_records",
    metadata,
    Column(
        "validation_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("readiness_status", Text, nullable=False),
    Column("blocking_issue_count", Integer, nullable=False),
    Column("warning_count", Integer, nullable=False),
    Column("profile_summary_jsonb", JSONB, nullable=False),
    Column("evidence_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("validated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("source_job_id", BigInteger),
    Column("published_by_worker_id", Text),
    Column("published_fencing_token", BigInteger),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_val_ready_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_val_ready_artifact",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_vrr_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_vrr_source_finalization",
    ),
    schema="industrial",
)

Index(
    "idx_validation_readiness_org_rev_time",
    validation_and_readiness_records.c.organization_id,
    validation_and_readiness_records.c.factory_id,
    validation_and_readiness_records.c.revision_id,
    validation_and_readiness_records.c.validated_at.desc(),
    postgresql_include=[
        "readiness_status",
        "blocking_issue_count",
        "warning_count",
        "evidence_artifact_id",
    ],
)
Index(
    "idx_validation_readiness_artifact",
    validation_and_readiness_records.c.organization_id,
    validation_and_readiness_records.c.evidence_artifact_id,
)

record_lineage_events = Table(
    "record_lineage_events",
    metadata,
    Column("lineage_id", BigInteger, Identity(always=True), primary_key=True),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("parent_revision_id", UUID(as_uuid=True), nullable=True),
    Column("record_canonical_id", Text, nullable=False),
    Column("observation_id", Text, nullable=False),
    Column("row_position", Integer, nullable=False),
    Column("record_sha256", Text, nullable=False),
    Column("trust_status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("source_job_id", BigInteger),
    Column("published_by_worker_id", Text),
    Column("published_fencing_token", BigInteger),
    UniqueConstraint("organization_id", "revision_id", "row_position", name="uq_rec_lineage_row"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_rec_lineage_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "parent_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_rec_lineage_parent_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_rle_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_rle_source_finalization",
    ),
    schema="industrial",
)

Index(
    "idx_record_lineage_org_rev_obs",
    record_lineage_events.c.organization_id,
    record_lineage_events.c.revision_id,
    record_lineage_events.c.observation_id,
    postgresql_include=["lineage_id", "row_position", "record_sha256", "trust_status"],
)
Index(
    "idx_record_lineage_parent",
    record_lineage_events.c.organization_id,
    record_lineage_events.c.factory_id,
    record_lineage_events.c.parent_revision_id,
)

observed_measurements = Table(
    "observed_measurements",
    metadata,
    Column("measurement_id", BigInteger, Identity(always=True), primary_key=True),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("event_id", Text, nullable=False),
    Column("observation_id", Text, nullable=False),
    Column("metric_code", Text, nullable=False),
    Column("measured_value", Numeric(20, 6), nullable=False),
    Column("unit_code", Text, nullable=False),
    Column("receipt_sha256", Text, nullable=False),
    Column("is_synthetic_reference", Boolean, nullable=False, server_default=text("false")),
    Column("measured_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("source_job_id", BigInteger),
    Column("published_by_worker_id", Text),
    Column("published_fencing_token", BigInteger),
    UniqueConstraint("organization_id", "factory_id", "measurement_id", name="uq_obs_meas_scope"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "event_id",
        "observation_id",
        "metric_code",
        name="uq_obs_meas_event",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_obs_meas_process",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_obs_meas_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_om_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_om_source_finalization",
    ),
    schema="industrial",
)

Index(
    "idx_observed_measurements_tenant_factory_metric_time",
    observed_measurements.c.organization_id,
    observed_measurements.c.factory_id,
    observed_measurements.c.metric_code,
    observed_measurements.c.measured_at.desc(),
    postgresql_include=[
        "measurement_id",
        "measured_value",
        "unit_code",
        "observation_id",
        "is_synthetic_reference",
    ],
)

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

# =============================================================================
# DB-WP03: scientific schemas + operations + submitted_observation_batches
# =============================================================================
submitted_observation_batches = Table(
    "submitted_observation_batches",
    metadata,
    Column(
        "submission_batch_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("dataset_revision_id", UUID(as_uuid=True), nullable=True),
    Column("source_artifact_id", UUID(as_uuid=True), nullable=False),
    Column(
        "submitted_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_sub_obs_user"),
        nullable=False,
    ),
    Column("batch_label", Text, nullable=False),
    Column("observation_payload_sha256", Text, nullable=False),
    Column("row_count", Integer, nullable=False),
    Column("submission_notes_jsonb", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("submitted_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "submission_batch_id", name="uq_sob_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_sob_process",
    ),
    ForeignKeyConstraint(
        ["organization_id", "source_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_sob_artifact",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_sob_revision",
    ),
    PrimaryKeyConstraint("submission_batch_id", name="pk_submitted_observation_batches"),
    schema="industrial",
)

Index(
    "idx_sub_obs_batches_org_fac_time",
    submitted_observation_batches.c.organization_id,
    submitted_observation_batches.c.factory_id,
    submitted_observation_batches.c.submitted_at.desc(),
)

Index(
    "idx_sub_obs_batches_art",
    submitted_observation_batches.c.organization_id,
    submitted_observation_batches.c.source_artifact_id,
)

preprocessing_and_split_records = Table(
    "preprocessing_and_split_records",
    metadata,
    Column(
        "split_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("dataset_revision_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("split_strategy", Text, nullable=False),
    Column("preparation_semantic_sha256", Text, nullable=False),
    Column("split_manifest_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("train_row_count", Integer, nullable=False),
    Column("val_row_count", Integer, nullable=False),
    Column("test_row_count", Integer, nullable=False),
    Column("leakage_checked", Boolean, nullable=False, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "split_id", name="uq_psr_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_psr_rev",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_psr_task",
    ),
    ForeignKeyConstraint(
        ["organization_id", "split_manifest_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_psr_art",
    ),
    PrimaryKeyConstraint("split_id", name="pk_preprocessing_and_split_records"),
    schema="ml",
)

training_runs = Table(
    "training_runs",
    metadata,
    Column(
        "training_run_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("dataset_revision_id", UUID(as_uuid=True), nullable=False),
    Column("split_id", UUID(as_uuid=True), nullable=False),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_tr_user"),
        nullable=False,
    ),
    Column("status", Text, nullable=False),
    Column("candidate_config_jsonb", JSONB, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "training_run_id", name="uq_tr_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_tr_proc",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_tr_task",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_tr_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "split_id"],
        [
            "ml.preprocessing_and_split_records.organization_id",
            "ml.preprocessing_and_split_records.factory_id",
            "ml.preprocessing_and_split_records.split_id",
        ],
        ondelete="RESTRICT",
        name="fk_tr_split",
    ),
    PrimaryKeyConstraint("training_run_id", name="pk_training_runs"),
    schema="ml",
)

model_versions = Table(
    "model_versions",
    metadata,
    Column(
        "model_version_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("version_number", Integer, nullable=False),
    Column("training_run_id", UUID(as_uuid=True), nullable=False),
    Column("training_dataset_revision_id", UUID(as_uuid=True), nullable=False),
    Column("split_id", UUID(as_uuid=True), nullable=False),
    Column("model_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("contract_sha256", Text, nullable=False),
    Column("implementation_sha256", Text, nullable=False),
    Column("preparation_semantic_sha256", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'candidate'")),
    Column("primary_metric_name", Text, nullable=False),
    Column("primary_metric_value", Numeric(20, 6), nullable=False),
    Column("metrics_jsonb", JSONB, nullable=False),
    Column("previous_model_version_id", UUID(as_uuid=True), nullable=True),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "sector_code",
        "process_code",
        "task_id",
        "version_number",
        name="uq_mv_scope_ver",
    ),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "sector_code",
        "process_code",
        "task_id",
        "model_version_id",
        name="uq_mv_scope_id",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "training_run_id"],
        [
            "ml.training_runs.organization_id",
            "ml.training_runs.factory_id",
            "ml.training_runs.training_run_id",
        ],
        ondelete="RESTRICT",
        name="fk_mv_tr",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "training_dataset_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_mv_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "split_id"],
        [
            "ml.preprocessing_and_split_records.organization_id",
            "ml.preprocessing_and_split_records.factory_id",
            "ml.preprocessing_and_split_records.split_id",
        ],
        ondelete="RESTRICT",
        name="fk_mv_split",
    ),
    ForeignKeyConstraint(
        ["organization_id", "model_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_mv_art",
    ),
    PrimaryKeyConstraint("model_version_id", name="pk_model_versions"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_mv_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_mv_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_mv_source_job"),
    schema="ml",
)

active_model_pointers = Table(
    "active_model_pointers",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("active_model_version_id", UUID(as_uuid=True), nullable=False),
    Column("active_generation", BigInteger, nullable=False, server_default=text("1")),
    Column("last_transition_id", BigInteger, nullable=False),
    Column(
        "promoted_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_amp_user"),
        nullable=False,
    ),
    Column("promoted_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint(
        "organization_id",
        "factory_id",
        "sector_code",
        "process_code",
        "task_id",
        name="pk_active_model_pointers",
    ),
    ForeignKeyConstraint(
        [
            "organization_id",
            "factory_id",
            "sector_code",
            "process_code",
            "task_id",
            "active_model_version_id",
        ],
        [
            "ml.model_versions.organization_id",
            "ml.model_versions.factory_id",
            "ml.model_versions.sector_code",
            "ml.model_versions.process_code",
            "ml.model_versions.task_id",
            "ml.model_versions.model_version_id",
        ],
        ondelete="RESTRICT",
        name="fk_amp_mv",
    ),
    ForeignKeyConstraint(
        ["organization_id", "last_transition_id"],
        [
            "ml.model_registry_transitions.organization_id",
            "ml.model_registry_transitions.transition_id",
        ],
        ondelete="RESTRICT",
        name="fk_active_model_pointers_last_transition",
    ),
    schema="ml",
)

model_registry_transitions = Table(
    "model_registry_transitions",
    metadata,
    Column("transition_id", BigInteger, Identity(always=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("request_id", UUID(as_uuid=True), nullable=False),
    Column("action", Text, nullable=False),
    Column("from_model_version_id", UUID(as_uuid=True), nullable=True),
    Column("to_model_version_id", UUID(as_uuid=True), nullable=False),
    Column("expected_generation", BigInteger, nullable=True),
    Column("resulting_generation", BigInteger, nullable=True),
    Column("comparison_evidence_artifact_id", UUID(as_uuid=True), nullable=True),
    Column("active_mae", Numeric(20, 6), nullable=True),
    Column("challenger_mae", Numeric(20, 6), nullable=True),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_mrt_user"),
        nullable=False,
    ),
    Column("reason", Text, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "transition_id", name="uq_mrt_org_trans"),
    UniqueConstraint("organization_id", "request_id", name="uq_mrt_org_req"),
    ForeignKeyConstraint(
        [
            "organization_id",
            "factory_id",
            "sector_code",
            "process_code",
            "task_id",
            "to_model_version_id",
        ],
        [
            "ml.model_versions.organization_id",
            "ml.model_versions.factory_id",
            "ml.model_versions.sector_code",
            "ml.model_versions.process_code",
            "ml.model_versions.task_id",
            "ml.model_versions.model_version_id",
        ],
        ondelete="RESTRICT",
        name="fk_mrt_mv",
    ),
    ForeignKeyConstraint(
        ["organization_id", "comparison_evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_mrt_art",
    ),
    PrimaryKeyConstraint("transition_id", name="pk_model_registry_transitions"),
    schema="ml",
)

prediction_executions = Table(
    "prediction_executions",
    metadata,
    Column(
        "prediction_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("model_version_id", UUID(as_uuid=True), nullable=False),
    Column("request_revision_id", UUID(as_uuid=True), nullable=False),
    Column("engineered_revision_id", UUID(as_uuid=True), nullable=False),
    Column("issuer_id", Text, nullable=False),
    Column("receipt_sha256", Text, nullable=False),
    Column("payload_sha256", Text, nullable=False),
    Column("canonical_payload_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("is_synthetic_reference", Boolean, nullable=False, server_default=text("false")),
    Column("row_count", Integer, nullable=False),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("issued_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "prediction_id", name="uq_pe_scope"),
    UniqueConstraint("organization_id", "receipt_sha256", name="uq_pe_receipt"),
    ForeignKeyConstraint(
        [
            "organization_id",
            "factory_id",
            "sector_code",
            "process_code",
            "task_id",
            "model_version_id",
        ],
        [
            "ml.model_versions.organization_id",
            "ml.model_versions.factory_id",
            "ml.model_versions.sector_code",
            "ml.model_versions.process_code",
            "ml.model_versions.task_id",
            "ml.model_versions.model_version_id",
        ],
        ondelete="RESTRICT",
        name="fk_pe_mv",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "request_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_pe_req_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "engineered_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_pe_eng_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_payload_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_pe_art",
    ),
    PrimaryKeyConstraint("prediction_id", name="pk_prediction_executions"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_pe_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_pe_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_pe_source_job"),
    schema="ml",
)

prediction_rows_and_drift = Table(
    "prediction_rows_and_drift",
    metadata,
    Column("prediction_row_id", BigInteger, Identity(always=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("prediction_id", UUID(as_uuid=True), nullable=False),
    Column("row_position", Integer, nullable=False),
    Column("observation_id", Text, nullable=False),
    Column("record_id", Text, nullable=False),
    Column("predicted_value", Numeric(20, 6), nullable=True),
    Column("prediction_status", Text, nullable=False),
    Column("drift_score", Numeric(12, 6), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "prediction_id", "row_position", name="uq_prd_row"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "prediction_id"],
        [
            "ml.prediction_executions.organization_id",
            "ml.prediction_executions.factory_id",
            "ml.prediction_executions.prediction_id",
        ],
        ondelete="RESTRICT",
        name="fk_prd_pred",
    ),
    PrimaryKeyConstraint("prediction_row_id", name="pk_prediction_rows_and_drift"),
    schema="ml",
)

metric_definitions = Table(
    "metric_definitions",
    metadata,
    Column(
        "metric_def_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT", name="fk_md_org"),
        nullable=False,
    ),
    Column("metric_code", Text, nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("platform_module", Text, nullable=False),
    Column("formula_version", Text, nullable=False),
    Column("unit_code", Text, nullable=False),
    Column("assumptions_jsonb", JSONB, nullable=False),
    Column("definition_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "metric_code", "formula_version", name="uq_md_org_code"),
    PrimaryKeyConstraint("metric_def_id", name="pk_metric_definitions"),
    schema="analytics",
)

approved_material_prices = Table(
    "approved_material_prices",
    metadata,
    Column(
        "price_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("material_code", Text, nullable=False),
    Column("price_kind", Text, nullable=False),
    Column("currency_code", CHAR(3), nullable=False),
    Column("unit_price", Numeric(20, 6), nullable=False),
    Column("unit_code", Text, nullable=False),
    Column("effective_range", TSTZRANGE, nullable=False),
    Column("policy_version", Text, nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_amp_user"),
        nullable=False,
    ),
    Column("approved_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "price_id", name="uq_amp_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id"],
        ["identity.factories.organization_id", "identity.factories.factory_id"],
        ondelete="RESTRICT",
        name="fk_amp_fac",
    ),
    ExcludeConstraint(
        ("organization_id", "="),
        ("factory_id", "="),
        ("material_code", "="),
        ("price_kind", "="),
        ("effective_range", "&&"),
        name="ex_amp_no_overlap",
        using="gist",
    ),
    PrimaryKeyConstraint("price_id", name="pk_approved_material_prices"),
    schema="analytics",
)

approved_energy_tariffs = Table(
    "approved_energy_tariffs",
    metadata,
    Column(
        "tariff_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("billing_scope", Text, nullable=False),
    Column("tariff_mode", Text, nullable=False),
    Column("currency_code", CHAR(3), nullable=False),
    Column("rate_per_kwh", Numeric(20, 6), nullable=False),
    Column("demand_charge", Numeric(20, 6), nullable=False, server_default=text("0")),
    Column("effective_range", TSTZRANGE, nullable=False),
    Column("tariff_schedule_jsonb", JSONB, nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_aet_user"),
        nullable=False,
    ),
    Column("approved_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "tariff_id", name="uq_aet_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id"],
        ["identity.factories.organization_id", "identity.factories.factory_id"],
        ondelete="RESTRICT",
        name="fk_aet_fac",
    ),
    ExcludeConstraint(
        ("organization_id", "="),
        ("factory_id", "="),
        ("billing_scope", "="),
        ("tariff_mode", "="),
        ("effective_range", "&&"),
        name="ex_aet_no_overlap",
        using="gist",
    ),
    PrimaryKeyConstraint("tariff_id", name="pk_approved_energy_tariffs"),
    schema="analytics",
)

indicative_financial_outcomes = Table(
    "indicative_financial_outcomes",
    metadata,
    Column(
        "outcome_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("prediction_id", UUID(as_uuid=True), nullable=False),
    Column("platform_module", Text, nullable=False),
    Column("accounting_scope", Text, nullable=False),
    Column("price_id", UUID(as_uuid=True), nullable=True),
    Column("tariff_id", UUID(as_uuid=True), nullable=True),
    Column("currency_code", CHAR(3), nullable=False),
    Column("indicative_amount", Numeric(20, 6), nullable=False),
    Column("is_realized_savings", Boolean, nullable=False, server_default=text("false")),
    Column("is_synthetic_reference", Boolean, nullable=False, server_default=text("false")),
    Column("canonical_evidence_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("evidence_sha256", Text, nullable=False),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("as_of", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "outcome_id", name="uq_ifo_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "prediction_id"],
        [
            "ml.prediction_executions.organization_id",
            "ml.prediction_executions.factory_id",
            "ml.prediction_executions.prediction_id",
        ],
        ondelete="RESTRICT",
        name="fk_ifo_pred",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "price_id"],
        [
            "analytics.approved_material_prices.organization_id",
            "analytics.approved_material_prices.factory_id",
            "analytics.approved_material_prices.price_id",
        ],
        ondelete="RESTRICT",
        name="fk_ifo_price",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "tariff_id"],
        [
            "analytics.approved_energy_tariffs.organization_id",
            "analytics.approved_energy_tariffs.factory_id",
            "analytics.approved_energy_tariffs.tariff_id",
        ],
        ondelete="RESTRICT",
        name="fk_ifo_tariff",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_ifo_art",
    ),
    PrimaryKeyConstraint("outcome_id", name="pk_indicative_financial_outcomes"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_ifo_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_ifo_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_ifo_source_job"),
    schema="analytics",
)

observed_financial_outcomes = Table(
    "observed_financial_outcomes",
    metadata,
    Column(
        "observed_outcome_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("platform_module", Text, nullable=False),
    Column("accounting_scope", Text, nullable=False),
    Column("measurement_revision_id", UUID(as_uuid=True), nullable=False),
    Column("price_id", UUID(as_uuid=True), nullable=True),
    Column("tariff_id", UUID(as_uuid=True), nullable=True),
    Column("currency_code", CHAR(3), nullable=False),
    Column("approved_accounting_cost", Numeric(20, 6), nullable=False),
    Column("period_range", TSTZRANGE, nullable=False),
    Column("supersedes_outcome_id", UUID(as_uuid=True), nullable=True),
    Column("canonical_evidence_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("evidence_sha256", Text, nullable=False),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "observed_outcome_id", name="uq_ofo_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "measurement_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_ofo_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "price_id"],
        [
            "analytics.approved_material_prices.organization_id",
            "analytics.approved_material_prices.factory_id",
            "analytics.approved_material_prices.price_id",
        ],
        ondelete="RESTRICT",
        name="fk_ofo_price",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "tariff_id"],
        [
            "analytics.approved_energy_tariffs.organization_id",
            "analytics.approved_energy_tariffs.factory_id",
            "analytics.approved_energy_tariffs.tariff_id",
        ],
        ondelete="RESTRICT",
        name="fk_ofo_tariff",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "supersedes_outcome_id"],
        [
            "analytics.observed_financial_outcomes.organization_id",
            "analytics.observed_financial_outcomes.factory_id",
            "analytics.observed_financial_outcomes.observed_outcome_id",
        ],
        ondelete="RESTRICT",
        name="fk_ofo_super",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_ofo_art",
    ),
    PrimaryKeyConstraint("observed_outcome_id", name="pk_observed_financial_outcomes"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_ofo_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_ofo_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_ofo_source_job"),
    schema="analytics",
)

monitoring_matches_and_corrections = Table(
    "monitoring_matches_and_corrections",
    metadata,
    Column("match_id", BigInteger, Identity(always=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("prediction_id", UUID(as_uuid=True), nullable=False),
    Column("measurement_id", BigInteger, nullable=False),
    Column("observation_id", Text, nullable=False),
    Column("predicted_value", Numeric(20, 6), nullable=False),
    Column("observed_value", Numeric(20, 6), nullable=False),
    Column("absolute_error", Numeric(20, 6), nullable=False),
    Column("qualification_status", Text, nullable=False),
    Column("monitoring_result_sha256", Text, nullable=False),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("matched_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id", "factory_id", "prediction_id", "measurement_id", name="uq_mmc_pair"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "prediction_id"],
        [
            "ml.prediction_executions.organization_id",
            "ml.prediction_executions.factory_id",
            "ml.prediction_executions.prediction_id",
        ],
        ondelete="RESTRICT",
        name="fk_mmc_pred",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "measurement_id"],
        [
            "industrial.observed_measurements.organization_id",
            "industrial.observed_measurements.factory_id",
            "industrial.observed_measurements.measurement_id",
        ],
        ondelete="RESTRICT",
        name="fk_mmc_meas",
    ),
    PrimaryKeyConstraint("match_id", name="pk_monitoring_matches_and_corrections"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_mmc_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_mmc_source_finalization",
    ),
    schema="analytics",
)

optimization_requests = Table(
    "optimization_requests",
    metadata,
    Column(
        "opt_request_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("operation_type", Text, nullable=False),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_orq_user"),
        nullable=False,
    ),
    Column("status", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("request_payload_sha256", Text, nullable=False),
    Column("canonical_request_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "opt_request_id", name="uq_orq_scope"),
    UniqueConstraint(
        "organization_id", "factory_id", "operation_type", "idempotency_key", name="uq_orq_idem"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_orq_proc",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_orq_task",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_request_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_orq_art",
    ),
    PrimaryKeyConstraint("opt_request_id", name="pk_optimization_requests"),
    schema="optimization",
)

solver_policies = Table(
    "solver_policies",
    metadata,
    Column(
        "solver_policy_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT", name="fk_sp_org"),
        nullable=False,
    ),
    Column("solver_engine", Text, nullable=False),
    Column("policy_version", Text, nullable=False),
    Column("max_time_seconds", Integer, nullable=False),
    Column("mip_gap_tolerance", Numeric(12, 8), nullable=False),
    Column("deterministic_seed", Integer, nullable=False),
    Column("policy_config_jsonb", JSONB, nullable=False),
    Column("policy_sha256", Text, nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "solver_policy_id", name="uq_sp_org_id"),
    UniqueConstraint("organization_id", "solver_engine", "policy_version", name="uq_sp_org_ver"),
    PrimaryKeyConstraint("solver_policy_id", name="pk_solver_policies"),
    schema="optimization",
)

optimization_scenarios = Table(
    "optimization_scenarios",
    metadata,
    Column(
        "scenario_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("opt_request_id", UUID(as_uuid=True), nullable=False),
    Column("solver_policy_id", UUID(as_uuid=True), nullable=False),
    Column("scenario_name", Text, nullable=False),
    Column("problem_digest_sha256", Text, nullable=False),
    Column("canonical_problem_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("constraints_summary_jsonb", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "scenario_id", name="uq_os_scope"),
    UniqueConstraint(
        "organization_id", "factory_id", "opt_request_id", "scenario_id", name="uq_os_req_scen"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_request_id"],
        [
            "optimization.optimization_requests.organization_id",
            "optimization.optimization_requests.factory_id",
            "optimization.optimization_requests.opt_request_id",
        ],
        ondelete="RESTRICT",
        name="fk_os_req",
    ),
    ForeignKeyConstraint(
        ["organization_id", "solver_policy_id"],
        [
            "optimization.solver_policies.organization_id",
            "optimization.solver_policies.solver_policy_id",
        ],
        ondelete="RESTRICT",
        name="fk_os_pol",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_problem_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_os_art",
    ),
    PrimaryKeyConstraint("scenario_id", name="pk_optimization_scenarios"),
    schema="optimization",
)

optimization_results_and_attestations = Table(
    "optimization_results_and_attestations",
    metadata,
    Column(
        "opt_result_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("opt_request_id", UUID(as_uuid=True), nullable=False),
    Column("scenario_id", UUID(as_uuid=True), nullable=False),
    Column("solver_status", Text, nullable=False),
    Column("objective_value", Numeric(20, 6), nullable=True),
    Column("effective_policy_consistent", Boolean, nullable=False),
    Column(
        "is_approved_operational_decision", Boolean, nullable=False, server_default=text("false")
    ),
    Column("operation_digest_sha256", Text, nullable=False),
    Column("attestation_digest_sha256", Text, nullable=False),
    Column("canonical_attestation_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "opt_result_id", name="uq_ora_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_request_id"],
        [
            "optimization.optimization_requests.organization_id",
            "optimization.optimization_requests.factory_id",
            "optimization.optimization_requests.opt_request_id",
        ],
        ondelete="RESTRICT",
        name="fk_ora_req",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "scenario_id"],
        [
            "optimization.optimization_scenarios.organization_id",
            "optimization.optimization_scenarios.factory_id",
            "optimization.optimization_scenarios.scenario_id",
        ],
        ondelete="RESTRICT",
        name="fk_ora_scen",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_attestation_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_ora_art",
    ),
    PrimaryKeyConstraint("opt_result_id", name="pk_optimization_results_and_attestations"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_ora_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_ora_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_ora_source_job"),
    schema="optimization",
)

human_operational_approvals = Table(
    "human_operational_approvals",
    metadata,
    Column(
        "human_approval_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("opt_result_id", UUID(as_uuid=True), nullable=False),
    Column("decision_status", Text, nullable=False),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_hoa_user"),
        nullable=False,
    ),
    Column("approval_rationale", Text, nullable=False),
    Column("approval_signature_sha256", Text, nullable=False),
    Column("decided_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "opt_result_id", name="uq_hoa_res"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_result_id"],
        [
            "optimization.optimization_results_and_attestations.organization_id",
            "optimization.optimization_results_and_attestations.factory_id",
            "optimization.optimization_results_and_attestations.opt_result_id",
        ],
        ondelete="RESTRICT",
        name="fk_hoa_res",
    ),
    PrimaryKeyConstraint("human_approval_id", name="pk_human_operational_approvals"),
    schema="optimization",
)

integrated_workflows = Table(
    "integrated_workflows",
    metadata,
    Column(
        "workflow_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("workflow_kind", Text, nullable=False),
    Column("request_id", UUID(as_uuid=True), nullable=False),
    Column("status", Text, nullable=False),
    Column("prediction_id", UUID(as_uuid=True), nullable=True),
    Column("indicative_outcome_id", UUID(as_uuid=True), nullable=True),
    Column("observed_outcome_id", UUID(as_uuid=True), nullable=True),
    Column("opt_result_id", UUID(as_uuid=True), nullable=True),
    Column("is_replayed", Boolean, nullable=False, server_default=text("false")),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_iw_user"),
        nullable=False,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("organization_id", "factory_id", "workflow_id", name="uq_iw_scope"),
    UniqueConstraint("organization_id", "request_id", name="uq_iw_req"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_iw_proc",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "prediction_id"],
        [
            "ml.prediction_executions.organization_id",
            "ml.prediction_executions.factory_id",
            "ml.prediction_executions.prediction_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_pred",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "indicative_outcome_id"],
        [
            "analytics.indicative_financial_outcomes.organization_id",
            "analytics.indicative_financial_outcomes.factory_id",
            "analytics.indicative_financial_outcomes.outcome_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_ind",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "observed_outcome_id"],
        [
            "analytics.observed_financial_outcomes.organization_id",
            "analytics.observed_financial_outcomes.factory_id",
            "analytics.observed_financial_outcomes.observed_outcome_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_obs",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_result_id"],
        [
            "optimization.optimization_results_and_attestations.organization_id",
            "optimization.optimization_results_and_attestations.factory_id",
            "optimization.optimization_results_and_attestations.opt_result_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_or",
    ),
    PrimaryKeyConstraint("workflow_id", name="pk_integrated_workflows"),
    schema="integration",
)

workflow_idempotency_reservations = Table(
    "workflow_idempotency_reservations",
    metadata,
    Column(
        "reservation_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("workflow_kind", Text, nullable=False),
    Column("scope_fingerprint_sha256", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("request_sha256", Text, nullable=False),
    Column("workflow_id", UUID(as_uuid=True), nullable=True),
    Column("reservation_state", Text, nullable=False),
    Column("lease_expires_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id", "factory_id", "workflow_kind", "idempotency_key", name="uq_wir_idem"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "workflow_id"],
        [
            "integration.integrated_workflows.organization_id",
            "integration.integrated_workflows.factory_id",
            "integration.integrated_workflows.workflow_id",
        ],
        ondelete="RESTRICT",
        name="fk_wir_wf",
    ),
    PrimaryKeyConstraint("reservation_id", name="pk_workflow_idempotency_reservations"),
    schema="integration",
)

integrated_decision_evidence = Table(
    "integrated_decision_evidence",
    metadata,
    Column(
        "evidence_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("workflow_id", UUID(as_uuid=True), nullable=False),
    Column("dependency_binding_sha256", Text, nullable=False),
    Column("projection_sha256", Text, nullable=False),
    Column("economics_sha256", Text, nullable=False),
    Column("evidence_sha256", Text, nullable=False),
    Column("issuance_receipt_sha256", Text, nullable=False),
    Column("canonical_evidence_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("non_execution_attestation", Boolean, nullable=False, server_default=text("true")),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "workflow_id", name="uq_ide_wf"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "workflow_id"],
        [
            "integration.integrated_workflows.organization_id",
            "integration.integrated_workflows.factory_id",
            "integration.integrated_workflows.workflow_id",
        ],
        ondelete="RESTRICT",
        name="fk_ide_wf",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_ide_art",
    ),
    PrimaryKeyConstraint("evidence_id", name="pk_integrated_decision_evidence"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_ide_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_ide_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_ide_source_job"),
    schema="integration",
)

result_kind_registry = Table(
    "result_kind_registry",
    metadata,
    Column("result_kind", Text, nullable=False),
    Column(
        "publish_capability",
        Text,
        ForeignKey(
            "identity.capability_registry.capability_code", ondelete="RESTRICT", name="fk_rkr_cap"
        ),
        nullable=False,
    ),
    PrimaryKeyConstraint("result_kind", name="pk_result_kind_registry"),
    schema="operations",
)

job_type_registry = Table(
    "job_type_registry",
    metadata,
    Column("job_type", Text, nullable=False),
    Column("job_scope", Text, nullable=False),
    Column("request_kind", Text, nullable=False),
    Column(
        "execute_capability",
        Text,
        ForeignKey(
            "identity.capability_registry.capability_code",
            ondelete="RESTRICT",
            name="fk_jtr_exec_cap",
        ),
        nullable=False,
    ),
    Column(
        "cancel_capability",
        Text,
        ForeignKey(
            "identity.capability_registry.capability_code",
            ondelete="RESTRICT",
            name="fk_jtr_cancel_cap",
        ),
        nullable=False,
    ),
    Column("expected_result_kinds", ARRAY(Text), nullable=False),
    Column(
        "requires_atomic_finalization",
        Boolean,
        Computed("cardinality(expected_result_kinds) > 0", persisted=True),
    ),
    UniqueConstraint("job_type", "request_kind", name="uq_jtr_pair"),
    PrimaryKeyConstraint("job_type", name="pk_job_type_registry"),
    schema="operations",
)

durable_jobs = Table(
    "durable_jobs",
    metadata,
    Column("job_id", BigInteger, Identity(always=True), nullable=False),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT", name="fk_dj_org"),
        nullable=False,
    ),
    Column("factory_id", UUID(as_uuid=True), nullable=True),
    Column(
        "job_type",
        Text,
        ForeignKey("operations.job_type_registry.job_type", ondelete="RESTRICT", name="fk_dj_type"),
        nullable=False,
    ),
    Column("subject_id", UUID(as_uuid=True), nullable=True),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_dj_user"),
        nullable=False,
    ),
    Column("auth_scope_jsonb", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("status", Text, nullable=False, server_default=text("'queued'")),
    Column("priority", SmallInteger, nullable=False, server_default=text("100")),
    Column("idempotency_key", Text, nullable=False),
    Column("payload_sha256", Text, nullable=False),
    Column("payload_jsonb", JSONB, nullable=False),
    Column("fencing_token", BigInteger, nullable=False, server_default=text("0")),
    Column("attempt_count", SmallInteger, nullable=False, server_default=text("0")),
    Column("max_attempts", SmallInteger, nullable=False, server_default=text("5")),
    Column("deadline_at", DateTime(timezone=True), nullable=False),
    Column("cancel_requested_at", DateTime(timezone=True), nullable=True),
    Column(
        "cancel_requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_dj_cancel_user"),
        nullable=True,
    ),
    Column("result_digest_sha256", Text, nullable=True),
    Column("result_artifact_id", UUID(as_uuid=True), nullable=True),
    Column("available_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("lease_expires_at", DateTime(timezone=True), nullable=True),
    Column("locked_by_worker_id", Text, nullable=True),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "requested_by_user_id",
        "job_type",
        "idempotency_key",
        name="uq_durable_jobs_idem_namespace",
        postgresql_nulls_not_distinct=True,
    ),
    UniqueConstraint("organization_id", "job_id", name="uq_dj_org_job"),
    UniqueConstraint(
        "organization_id",
        "job_id",
        "factory_id",
        name="uq_dj_org_job_fac",
        postgresql_nulls_not_distinct=True,
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id"],
        ["identity.factories.organization_id", "identity.factories.factory_id"],
        ondelete="RESTRICT",
        name="fk_dj_fac",
    ),
    ForeignKeyConstraint(
        ["organization_id", "result_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_dj_art",
    ),
    PrimaryKeyConstraint("job_id", name="pk_durable_jobs"),
    schema="operations",
)

job_request_bindings = Table(
    "job_request_bindings",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=True),
    Column("job_id", BigInteger, nullable=False),
    Column("job_type", Text, nullable=False),
    Column("request_kind", Text, nullable=False),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_jrb_user"),
        nullable=False,
    ),
    Column("sector_code", Text, nullable=True),
    Column("process_code", Text, nullable=True),
    Column("task_id", Text, nullable=True),
    Column("training_run_id", UUID(as_uuid=True), nullable=True),
    Column("dataset_revision_id", UUID(as_uuid=True), nullable=True),
    Column("engineered_revision_id", UUID(as_uuid=True), nullable=True),
    Column("model_version_id", UUID(as_uuid=True), nullable=True),
    Column("prediction_id", UUID(as_uuid=True), nullable=True),
    Column("price_id", UUID(as_uuid=True), nullable=True),
    Column("tariff_id", UUID(as_uuid=True), nullable=True),
    Column("opt_request_id", UUID(as_uuid=True), nullable=True),
    Column("scenario_id", UUID(as_uuid=True), nullable=True),
    Column("operation_type", Text, nullable=True),
    Column("workflow_id", UUID(as_uuid=True), nullable=True),
    Column("submission_batch_id", UUID(as_uuid=True), nullable=True),
    Column("measurement_revision_id", UUID(as_uuid=True), nullable=True),
    Column("supersedes_outcome_id", UUID(as_uuid=True), nullable=True),
    Column("expected_result_kinds", ARRAY(Text), nullable=False),
    Column("payload_sha256", Text, nullable=False),
    Column("canonical_request_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint("organization_id", "job_id", name="pk_job_request_bindings"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "job_id",
        name="uq_jrb_scope",
        postgresql_nulls_not_distinct=True,
    ),
    ForeignKeyConstraint(
        ["organization_id", "job_id", "factory_id"],
        [
            "operations.durable_jobs.organization_id",
            "operations.durable_jobs.job_id",
            "operations.durable_jobs.factory_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_dj",
    ),
    ForeignKeyConstraint(
        ["job_type", "request_kind"],
        ["operations.job_type_registry.job_type", "operations.job_type_registry.request_kind"],
        ondelete="RESTRICT",
        name="fk_jrb_jtr",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_task",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "training_run_id"],
        [
            "ml.training_runs.organization_id",
            "ml.training_runs.factory_id",
            "ml.training_runs.training_run_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_tr",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "engineered_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_eng",
    ),
    ForeignKeyConstraint(
        [
            "organization_id",
            "factory_id",
            "sector_code",
            "process_code",
            "task_id",
            "model_version_id",
        ],
        [
            "ml.model_versions.organization_id",
            "ml.model_versions.factory_id",
            "ml.model_versions.sector_code",
            "ml.model_versions.process_code",
            "ml.model_versions.task_id",
            "ml.model_versions.model_version_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_mv",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "prediction_id"],
        [
            "ml.prediction_executions.organization_id",
            "ml.prediction_executions.factory_id",
            "ml.prediction_executions.prediction_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_pred",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "price_id"],
        [
            "analytics.approved_material_prices.organization_id",
            "analytics.approved_material_prices.factory_id",
            "analytics.approved_material_prices.price_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_price",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "tariff_id"],
        [
            "analytics.approved_energy_tariffs.organization_id",
            "analytics.approved_energy_tariffs.factory_id",
            "analytics.approved_energy_tariffs.tariff_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_tariff",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_request_id"],
        [
            "optimization.optimization_requests.organization_id",
            "optimization.optimization_requests.factory_id",
            "optimization.optimization_requests.opt_request_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_orq",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_request_id", "scenario_id"],
        [
            "optimization.optimization_scenarios.organization_id",
            "optimization.optimization_scenarios.factory_id",
            "optimization.optimization_scenarios.opt_request_id",
            "optimization.optimization_scenarios.scenario_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_scen",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "workflow_id"],
        [
            "integration.integrated_workflows.organization_id",
            "integration.integrated_workflows.factory_id",
            "integration.integrated_workflows.workflow_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_wf",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "submission_batch_id"],
        [
            "industrial.submitted_observation_batches.organization_id",
            "industrial.submitted_observation_batches.factory_id",
            "industrial.submitted_observation_batches.submission_batch_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_sob",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "measurement_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_mrev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "supersedes_outcome_id"],
        [
            "analytics.observed_financial_outcomes.organization_id",
            "analytics.observed_financial_outcomes.factory_id",
            "analytics.observed_financial_outcomes.observed_outcome_id",
        ],
        ondelete="RESTRICT",
        name="fk_jrb_sofo",
    ),
    schema="operations",
)

job_finalizations = Table(
    "job_finalizations",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, nullable=False),
    Column("fencing_token", BigInteger, nullable=False),
    Column("worker_id", Text, nullable=False),
    Column("attempt_number", SmallInteger, nullable=False),
    Column("xact_id", XID8(), nullable=False),
    Column("state", Text, nullable=False),
    Column("result_manifest_sha256", Text, nullable=False),
    Column("canonical_request_sha256", Text, nullable=False),
    Column("published_set_sha256", Text, nullable=True),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    Column("committed_at", DateTime(timezone=True), nullable=True),
    PrimaryKeyConstraint("organization_id", "job_id", "fencing_token", name="pk_job_finalizations"),
    UniqueConstraint(
        "organization_id", "factory_id", "job_id", "fencing_token", name="uq_jf_scope"
    ),
    ForeignKeyConstraint(
        ["organization_id", "job_id", "factory_id"],
        [
            "operations.durable_jobs.organization_id",
            "operations.durable_jobs.job_id",
            "operations.durable_jobs.factory_id",
        ],
        ondelete="RESTRICT",
        name="fk_jf_dj",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_jf_bind",
    ),
    schema="operations",
)

job_finalization_results = Table(
    "job_finalization_results",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, nullable=False),
    Column("fencing_token", BigInteger, nullable=False),
    Column(
        "result_kind",
        Text,
        ForeignKey(
            "operations.result_kind_registry.result_kind", ondelete="RESTRICT", name="fk_jfr_kind"
        ),
        nullable=False,
    ),
    Column("result_id", UUID(as_uuid=True), nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column("published_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint(
        "organization_id",
        "job_id",
        "fencing_token",
        "result_kind",
        name="pk_job_finalization_results",
    ),
    UniqueConstraint("organization_id", "result_kind", "result_id", name="uq_jfr_res"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id", "fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_jfr_fin",
    ),
    schema="operations",
)

durable_job_attempts = Table(
    "durable_job_attempts",
    metadata,
    Column("attempt_id", BigInteger, Identity(always=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=True),
    Column("job_id", BigInteger, nullable=False),
    Column("attempt_number", SmallInteger, nullable=False),
    Column("fencing_token", BigInteger, nullable=False),
    Column("worker_id", Text, nullable=False),
    Column("outcome_status", Text, nullable=False),
    Column("error_class", Text, nullable=True),
    Column("error_summary_redacted", Text, nullable=True),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("duration_ms", Integer, nullable=True),
    ForeignKeyConstraint(
        ["organization_id", "job_id", "factory_id"],
        [
            "operations.durable_jobs.organization_id",
            "operations.durable_jobs.job_id",
            "operations.durable_jobs.factory_id",
        ],
        ondelete="RESTRICT",
        name="fk_dja_dj",
    ),
    PrimaryKeyConstraint("attempt_id", name="pk_durable_job_attempts"),
    schema="operations",
)

tenant_resource_quotas = Table(
    "tenant_resource_quotas",
    metadata,
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey(
            "identity.organizations.organization_id", ondelete="RESTRICT", name="fk_trq_org"
        ),
        nullable=False,
    ),
    Column("max_concurrent_jobs", Integer, nullable=False, server_default=text("10")),
    Column("active_leased_jobs", Integer, nullable=False, server_default=text("0")),
    Column("max_concurrent_ml_jobs", Integer, nullable=False, server_default=text("2")),
    Column("max_concurrent_or_jobs", Integer, nullable=False, server_default=text("2")),
    Column("max_upload_bytes", BigInteger, nullable=False, server_default=text("536870912")),
    Column("max_storage_bytes", BigInteger, nullable=False, server_default=text("53687091200")),
    Column("api_rpm_limit", Integer, nullable=False, server_default=text("600")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    PrimaryKeyConstraint("organization_id", name="pk_tenant_resource_quotas"),
    schema="operations",
)

tenant_lifecycle_requests = Table(
    "tenant_lifecycle_requests",
    metadata,
    Column(
        "lifecycle_request_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey(
            "identity.organizations.organization_id", ondelete="RESTRICT", name="fk_tlr_org"
        ),
        nullable=False,
    ),
    Column("request_type", Text, nullable=False),
    Column(
        "target_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_tlr_tuser"),
        nullable=True,
    ),
    Column("status", Text, nullable=False),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_tlr_ruser"),
        nullable=False,
    ),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_tlr_auser"),
        nullable=True,
    ),
    Column("export_artifact_id", UUID(as_uuid=True), nullable=True),
    Column("retention_deadline_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    ForeignKeyConstraint(
        ["organization_id", "export_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_tlr_art",
    ),
    PrimaryKeyConstraint("lifecycle_request_id", name="pk_tenant_lifecycle_requests"),
    schema="operations",
)

Index(
    "idx_prep_splits_org_rev",
    preprocessing_and_split_records.c.organization_id,
    preprocessing_and_split_records.c.factory_id,
    preprocessing_and_split_records.c.dataset_revision_id,
    preprocessing_and_split_records.c.task_id,
)

Index(
    "idx_prep_splits_artifact",
    preprocessing_and_split_records.c.organization_id,
    preprocessing_and_split_records.c.split_manifest_artifact_id,
)

Index(
    "idx_training_runs_org_scope_created",
    training_runs.c.organization_id,
    training_runs.c.factory_id,
    training_runs.c.task_id,
    training_runs.c.created_at.desc(),
    postgresql_include=["status", "dataset_revision_id", "split_id"],
)

Index(
    "idx_model_versions_registry_list",
    model_versions.c.organization_id,
    model_versions.c.factory_id,
    model_versions.c.sector_code,
    model_versions.c.process_code,
    model_versions.c.task_id,
    model_versions.c.version_number.desc(),
    postgresql_include=[
        "model_version_id",
        "status",
        "primary_metric_name",
        "primary_metric_value",
        "model_artifact_id",
        "source_job_id",
        "created_at",
    ],
)

Index(
    "idx_model_versions_artifact",
    model_versions.c.organization_id,
    model_versions.c.model_artifact_id,
)

Index(
    "idx_model_transitions_org_scope_time",
    model_registry_transitions.c.organization_id,
    model_registry_transitions.c.factory_id,
    model_registry_transitions.c.task_id,
    model_registry_transitions.c.occurred_at.desc(),
    model_registry_transitions.c.transition_id.desc(),
)

Index(
    "uq_mrt_promote_evidence_once",
    model_registry_transitions.c.organization_id,
    model_registry_transitions.c.comparison_evidence_artifact_id,
    unique=True,
    postgresql_where=text("action = 'promote'"),
)

Index(
    "uq_mrt_scope_generation",
    model_registry_transitions.c.organization_id,
    model_registry_transitions.c.factory_id,
    model_registry_transitions.c.sector_code,
    model_registry_transitions.c.process_code,
    model_registry_transitions.c.task_id,
    model_registry_transitions.c.resulting_generation,
    unique=True,
    postgresql_where=text("action IN ('promote', 'rollback')"),
)

Index(
    "idx_prediction_exec_org_factory_issued",
    prediction_executions.c.organization_id,
    prediction_executions.c.factory_id,
    prediction_executions.c.issued_at.desc(),
    prediction_executions.c.prediction_id.desc(),
    postgresql_include=[
        "sector_code",
        "process_code",
        "task_id",
        "model_version_id",
        "receipt_sha256",
        "is_synthetic_reference",
        "row_count",
        "source_job_id",
    ],
)

Index(
    "idx_prediction_exec_artifact",
    prediction_executions.c.organization_id,
    prediction_executions.c.canonical_payload_artifact_id,
)

Index(
    "idx_prediction_exec_model",
    prediction_executions.c.organization_id,
    prediction_executions.c.factory_id,
    prediction_executions.c.sector_code,
    prediction_executions.c.process_code,
    prediction_executions.c.task_id,
    prediction_executions.c.model_version_id,
)

Index(
    "idx_prediction_rows_org_pred_obs",
    prediction_rows_and_drift.c.organization_id,
    prediction_rows_and_drift.c.prediction_id,
    prediction_rows_and_drift.c.observation_id,
    postgresql_include=[
        "prediction_row_id",
        "row_position",
        "predicted_value",
        "prediction_status",
        "drift_score",
    ],
)

Index(
    "idx_material_prices_lookup",
    approved_material_prices.c.organization_id,
    approved_material_prices.c.factory_id,
    approved_material_prices.c.material_code,
    approved_material_prices.c.price_kind,
    approved_material_prices.c.effective_range,
    postgresql_using="gist",
    postgresql_ops={
        "organization_id": "extensions.gist_uuid_ops",
        "factory_id": "extensions.gist_uuid_ops",
        "material_code": "extensions.gist_text_ops",
        "price_kind": "extensions.gist_text_ops",
    },
)

Index(
    "idx_energy_tariffs_lookup",
    approved_energy_tariffs.c.organization_id,
    approved_energy_tariffs.c.factory_id,
    approved_energy_tariffs.c.billing_scope,
    approved_energy_tariffs.c.tariff_mode,
    approved_energy_tariffs.c.effective_range,
    postgresql_using="gist",
    postgresql_ops={
        "organization_id": "extensions.gist_uuid_ops",
        "factory_id": "extensions.gist_uuid_ops",
        "billing_scope": "extensions.gist_text_ops",
        "tariff_mode": "extensions.gist_text_ops",
    },
)

Index(
    "idx_indicative_outcomes_dashboard",
    indicative_financial_outcomes.c.organization_id,
    indicative_financial_outcomes.c.factory_id,
    indicative_financial_outcomes.c.platform_module,
    indicative_financial_outcomes.c.as_of.desc(),
    indicative_financial_outcomes.c.outcome_id.desc(),
    postgresql_include=[
        "indicative_amount",
        "currency_code",
        "is_realized_savings",
        "is_synthetic_reference",
        "prediction_id",
    ],
)

Index(
    "idx_observed_outcomes_dashboard",
    observed_financial_outcomes.c.organization_id,
    observed_financial_outcomes.c.factory_id,
    observed_financial_outcomes.c.platform_module,
    observed_financial_outcomes.c.created_at.desc(),
    observed_financial_outcomes.c.observed_outcome_id.desc(),
    postgresql_include=[
        "approved_accounting_cost",
        "currency_code",
        "measurement_revision_id",
        "supersedes_outcome_id",
    ],
)

Index(
    "idx_monitoring_matches_org_pred",
    monitoring_matches_and_corrections.c.organization_id,
    monitoring_matches_and_corrections.c.factory_id,
    monitoring_matches_and_corrections.c.prediction_id,
    monitoring_matches_and_corrections.c.matched_at.desc(),
)

Index(
    "idx_opt_requests_history",
    optimization_requests.c.organization_id,
    optimization_requests.c.factory_id,
    optimization_requests.c.created_at.desc(),
    optimization_requests.c.opt_request_id.desc(),
    postgresql_include=["operation_type", "sector_code", "process_code", "task_id", "status"],
)

Index(
    "idx_opt_scenarios_request",
    optimization_scenarios.c.organization_id,
    optimization_scenarios.c.factory_id,
    optimization_scenarios.c.opt_request_id,
)

Index(
    "idx_opt_results_request",
    optimization_results_and_attestations.c.organization_id,
    optimization_results_and_attestations.c.factory_id,
    optimization_results_and_attestations.c.opt_request_id,
    optimization_results_and_attestations.c.created_at.desc(),
    postgresql_include=[
        "solver_status",
        "objective_value",
        "is_approved_operational_decision",
        "attestation_digest_sha256",
    ],
)

Index(
    "idx_integrated_workflows_history",
    integrated_workflows.c.organization_id,
    integrated_workflows.c.factory_id,
    integrated_workflows.c.created_at.desc(),
    integrated_workflows.c.workflow_id.desc(),
    postgresql_include=[
        "workflow_kind",
        "sector_code",
        "process_code",
        "status",
        "is_replayed",
        "prediction_id",
        "opt_result_id",
    ],
)

Index(
    "idx_idempotency_reservations_expiry",
    workflow_idempotency_reservations.c.lease_expires_at,
    postgresql_where=text("reservation_state = 'reserved'"),
)

Index(
    "idx_durable_jobs_claim_queue",
    durable_jobs.c.priority.asc(),
    durable_jobs.c.available_at.asc(),
    durable_jobs.c.job_id.asc(),
    postgresql_where=text(
        "status IN ('queued', 'failed_retryable') AND cancel_requested_at IS NULL"
    ),
)

Index(
    "idx_durable_jobs_org_queued",
    durable_jobs.c.organization_id,
    durable_jobs.c.priority.asc(),
    durable_jobs.c.available_at.asc(),
    durable_jobs.c.job_id.asc(),
    postgresql_where=text(
        "status IN ('queued', 'failed_retryable') AND cancel_requested_at IS NULL"
    ),
)

Index(
    "idx_durable_jobs_lease_expiry",
    durable_jobs.c.lease_expires_at.asc(),
    postgresql_where=text("status IN ('leased', 'running')"),
)

Index(
    "idx_durable_job_attempts_org_job",
    durable_job_attempts.c.organization_id,
    durable_job_attempts.c.job_id,
    durable_job_attempts.c.attempt_number.desc(),
)

Index(
    "idx_durable_job_attempts_org_factory_job",
    durable_job_attempts.c.organization_id,
    durable_job_attempts.c.factory_id,
    durable_job_attempts.c.job_id,
    durable_job_attempts.c.attempt_id.desc(),
)

Index(
    "uq_job_finalizations_one_committed",
    job_finalizations.c.organization_id,
    job_finalizations.c.job_id,
    unique=True,
    postgresql_where=text("state = 'committed'"),
)


lineage_manifests_v1 = Table(
    "lineage_manifests_v1",
    metadata,
    Column("organization_id", UUID(as_uuid=True), primary_key=True),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("fencing_token", BigInteger, primary_key=True, autoincrement=False),
    Column("xact_id", XID8(), nullable=False),
    Column("manifest_sha256", Text, nullable=False),
    Column("row_count", Integer, nullable=False),
    CheckConstraint("manifest_sha256 ~ '^[0-9a-f]{64}$'", name="hash"),
    CheckConstraint("row_count BETWEEN 1 AND 256", name="bound"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        name="fk_lineage_manifests_v1_binding",
        ondelete="RESTRICT",
    ),
    Index("ix_lineage_manifests_v1_binding", "organization_id", "factory_id", "job_id"),
    schema="operations",
)

scientific_publications_v2 = Table(
    "scientific_publications_v2",
    metadata,
    Column("organization_id", UUID(as_uuid=True), primary_key=True),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("fencing_token", BigInteger, primary_key=True, autoincrement=False),
    Column("xact_id", XID8(), nullable=False),
    Column("manifest_sha256", Text, nullable=False),
    CheckConstraint("fencing_token > 0", name="fence"),
    CheckConstraint("manifest_sha256 ~ '^[0-9a-f]{64}$'", name="manifest_sha"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "job_id",
        "fencing_token",
        name="uq_scientific_publications_v2_scope",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        name="fk_scientific_publications_v2_binding",
    ),
    schema="operations",
)

scientific_members_v2 = Table(
    "scientific_members_v2",
    metadata,
    Column("organization_id", UUID(as_uuid=True), primary_key=True),
    Column("factory_id", UUID(as_uuid=True), primary_key=True),
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("fencing_token", BigInteger, primary_key=True, autoincrement=False),
    Column("kind", Text(collation="C"), primary_key=True),
    Column("member_key_sha256", Text(collation="C"), primary_key=True),
    Column("content_sha256", Text, nullable=False),
    Column("verified", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("member_key_sha256 ~ '^[0-9a-f]{64}$'", name="key_sha"),
    CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id", "fencing_token"],
        [
            "operations.scientific_publications_v2.organization_id",
            "operations.scientific_publications_v2.factory_id",
            "operations.scientific_publications_v2.job_id",
            "operations.scientific_publications_v2.fencing_token",
        ],
        name="fk_scientific_members_v2_publication",
    ),
    schema="operations",
)


scientific_worker_attempts = Table(
    "scientific_worker_attempts",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True),
    Column("fencing_token", BigInteger, primary_key=True),
    Column("worker_principal", Text, nullable=False),
    Column("worker_id", Text, nullable=False),
    Column("credential_sha256", LargeBinary, nullable=False),
    Column("execution_xid", XID8(), nullable=True),
    Column("publication_xid", XID8(), nullable=True),
    UniqueConstraint(
        "organization_id", "factory_id", "job_id", "fencing_token", name="uq_worker_attempt_scope"
    ),
    ForeignKeyConstraint(
        ["organization_id", "job_id", "factory_id"],
        [
            "operations.durable_jobs.organization_id",
            "operations.durable_jobs.job_id",
            "operations.durable_jobs.factory_id",
        ],
        name="fk_worker_attempt_job",
    ),
    schema="operations",
)

scientific_worker_artifacts = Table(
    "scientific_worker_artifacts",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True),
    Column("fencing_token", BigInteger, primary_key=True),
    Column("output_kind", Text, primary_key=True),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    UniqueConstraint("artifact_id", name="uq_worker_artifact_blob"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id", "fencing_token"],
        [
            "operations.scientific_worker_attempts.organization_id",
            "operations.scientific_worker_attempts.factory_id",
            "operations.scientific_worker_attempts.job_id",
            "operations.scientific_worker_attempts.fencing_token",
        ],
        name="fk_worker_artifact_attempt",
    ),
    ForeignKeyConstraint(
        ["organization_id", "artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        name="fk_worker_artifact_blob",
    ),
    schema="industrial",
)


durable_jobs.append_constraint(
    CheckConstraint(
        "payload_jsonb->>'worker_authority' IS DISTINCT FROM 'lease_scoped_v1' "
        "OR job_type IN ('ml_train','ml_predict','batch_predict','financial_valuation',"
        "'or_solve','integrated_cei','dataset_validation')",
        name="worker_authority_job_kind",
    )
)
