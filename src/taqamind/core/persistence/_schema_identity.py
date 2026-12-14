"""SQLAlchemy definitions for identity."""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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
    UUID,
)

from ._schema_base import metadata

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
