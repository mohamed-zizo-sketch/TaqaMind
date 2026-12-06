"""Create identity, multi-tenancy, RBAC, authentication, and signing-key persistence."""

from alembic import op

revision = "0002_identity_tenancy_auth"
down_revision = "0001_pg17_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE identity.capability_registry (
            capability_code TEXT CONSTRAINT pk_capability_registry PRIMARY KEY,
            operation_category TEXT NOT NULL,
            scope_level TEXT NOT NULL,
            min_factory_rank SMALLINT NOT NULL,
            description TEXT NOT NULL,
            CONSTRAINT ck_cap_reg_code CHECK (capability_code ~ '^[a-z_]+:[a-z_]+$'),
            CONSTRAINT ck_cap_reg_op CHECK (operation_category IN (
                'read', 'create', 'update', 'delete', 'execute',
                'publish', 'approve', 'administer', 'export'
            )),
            CONSTRAINT ck_cap_reg_scope CHECK (scope_level IN ('organization', 'factory')),
            CONSTRAINT ck_cap_reg_rank CHECK (min_factory_rank BETWEEN 0 AND 4)
        )
        """
    )
    op.execute(
        """
        INSERT INTO identity.capability_registry
            (capability_code, operation_category, scope_level, min_factory_rank, description)
        VALUES
            ('tenant:read', 'read', 'organization', 0,
                'Read organization metadata and active roster'),
            ('tenant:administer', 'administer', 'organization', 0,
                'Manage roles, memberships, quotas, and org configuration'),
            ('tenant:export', 'export', 'organization', 0,
                'Request tenant-wide compliance data exports'),
            ('lifecycle:approve', 'approve', 'organization', 0,
                'Approve sensitive tenant lifecycle transitions'),
            ('legal_hold:administer', 'administer', 'organization', 0,
                'Place or release legal holds'),
            ('audit:read', 'read', 'organization', 0, 'Read organization security audit trail'),
            ('audit:export', 'export', 'organization', 0,
                'Verify audit chains and record WORM checkpoints'),
            ('factory:create', 'create', 'organization', 0,
                'Provision a new factory inside the organization'),
            ('factory:read', 'read', 'factory', 1, 'Read factory metadata and enabled processes'),
            ('factory:update', 'update', 'factory', 4,
                'Update factory display configuration or status'),
            ('factory:administer', 'administer', 'factory', 4,
                'Enable/disable processes and grant factory access'),
            ('artifact:read', 'read', 'factory', 1,
                'Read admitted artifact metadata and verification digests'),
            ('artifact:create', 'create', 'factory', 2,
                'Initiate artifact upload admission for a factory'),
            ('artifact:delete', 'delete', 'factory', 4,
                'Mark unreferenced clean factory artifacts deletion-eligible'),
            ('dataset:read', 'read', 'factory', 1,
                'Read industrial upload records, datasets, revisions, readiness'),
            ('dataset:create', 'create', 'factory', 2,
                'Upload data, register dataset revisions, and record readiness'),
            ('dataset:update', 'update', 'factory', 3,
                'Update dataset lifecycle status events and mapping approvals'),
            ('measurement:read', 'read', 'factory', 1, 'Read factory observed measurements'),
            ('measurement:create', 'create', 'factory', 2,
                'Ingest verified factory observed measurements'),
            ('ml:read', 'read', 'factory', 1,
                'Read splits, training runs, model registry, and predictions'),
            ('ml:execute', 'execute', 'factory', 3,
                'Submit ML training runs and prediction workflows'),
            ('ml:approve', 'approve', 'factory', 4,
                'Promote, rollback, or retire active production models'),
            ('analytics:read', 'read', 'factory', 1,
                'Read approved prices, tariffs, indicative/observed panels'),
            ('analytics:create', 'create', 'factory', 3,
                'Record monitoring reconciliation and draft mappings'),
            ('analytics:approve', 'approve', 'factory', 4,
                'Approve material prices, tariffs, and metric assumptions'),
            ('optimization:read', 'read', 'factory', 1,
                'Read optimization requests, scenarios, and results'),
            ('optimization:execute', 'execute', 'factory', 3,
                'Submit OR optimization scenarios and solver runs'),
            ('optimization:approve', 'approve', 'factory', 4,
                'Record human operational approval/rejection of OR decisions'),
            ('integration:read', 'read', 'factory', 1,
                'Read CEI integrated workflows and evidence'),
            ('integration:execute', 'execute', 'factory', 2,
                'Submit integrated ML+BA+OR workflows'),
            ('job:read', 'read', 'factory', 1, 'Read factory durable jobs and attempt history'),
            ('job:execute', 'execute', 'factory', 2, 'Submit factory async durable jobs'),
            ('job:update', 'update', 'factory', 3,
                'Request cancellation of queued or active durable jobs'),
            ('publication:publish', 'publish', 'factory', 3,
                'Authoritative engine publication binding capability')
        ON CONFLICT (capability_code) DO NOTHING
        """
    )

    op.execute(
        """
        CREATE TABLE identity.organizations (
            organization_id UUID CONSTRAINT pk_organizations PRIMARY KEY DEFAULT gen_random_uuid(),
            slug TEXT NOT NULL CONSTRAINT uq_organizations_slug UNIQUE,
            display_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            isolation_tier TEXT NOT NULL DEFAULT 'shared_schema',
            kms_key_alias TEXT NOT NULL,
            legal_hold_active BOOLEAN NOT NULL DEFAULT false,
            offboarding_state TEXT NOT NULL DEFAULT 'none',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_orgs_slug CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
            CONSTRAINT ck_orgs_display CHECK (char_length(btrim(display_name)) > 0),
            CONSTRAINT ck_orgs_status CHECK (status IN ('provisioning', 'active', 'suspended',
                'offboarding', 'archived')),
            CONSTRAINT ck_orgs_tier CHECK (isolation_tier IN ('shared_schema', 'dedicated_db')),
            CONSTRAINT ck_orgs_offboard CHECK (offboarding_state IN ('none', 'requested',
                'export_ready', 'purge_eligible', 'purged'))
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.factories (
            factory_id UUID CONSTRAINT pk_factories PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT fk_factories_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            sector_code TEXT NOT NULL,
            factory_code TEXT NOT NULL,
            display_name TEXT NOT NULL,
            timezone TEXT NOT NULL DEFAULT 'UTC',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_fac_sector CHECK (sector_code IN ('textile', 'iron_manufacturing',
                'food_beverage')),
            CONSTRAINT ck_fac_code CHECK (factory_code ~ '^[a-zA-Z0-9][a-zA-Z0-9_-]{1,62}$'),
            CONSTRAINT ck_fac_display CHECK (char_length(btrim(display_name)) > 0),
            CONSTRAINT ck_fac_status CHECK (status IN ('active', 'inactive', 'archived')),
            CONSTRAINT uq_factories_org_factory UNIQUE (organization_id, factory_id),
            CONSTRAINT uq_factories_org_fac_sec UNIQUE (organization_id, factory_id, sector_code),
            CONSTRAINT uq_factories_org_code UNIQUE (organization_id, factory_code)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_factories_org_status_covering
        ON identity.factories (organization_id, status, factory_id)
        INCLUDE (sector_code, factory_code, display_name, timezone, created_at)
        """
    )

    op.execute(
        """
        CREATE TABLE identity.scientific_catalog_processes (
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            contract_version TEXT NOT NULL,
            display_name TEXT NOT NULL,
            contract_sha256 TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT pk_scientific_catalog_processes PRIMARY KEY (sector_code, process_code),
            CONSTRAINT ck_scp_sector CHECK (sector_code IN ('textile', 'iron_manufacturing',
                'food_beverage')),
            CONSTRAINT ck_scp_sha CHECK (contract_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.scientific_catalog_tasks (
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            platform_module TEXT NOT NULL,
            task_type TEXT NOT NULL,
            contract_version TEXT NOT NULL,
            contract_sha256 TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT pk_scientific_catalog_tasks PRIMARY KEY (sector_code, process_code, task_id),
            CONSTRAINT fk_sci_tasks_process FOREIGN KEY (sector_code, process_code)
                REFERENCES identity.scientific_catalog_processes(sector_code, process_code) ON
                    DELETE RESTRICT,
            CONSTRAINT ck_sct_module CHECK (platform_module IN ('waste_management',
                'energy_efficiency', 'waste', 'energy')),
            CONSTRAINT ck_sct_type CHECK (task_type IN ('regression', 'classification')),
            CONSTRAINT ck_sct_sha CHECK (contract_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.factory_enabled_processes (
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'enabled',
            enabled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT pk_factory_enabled_processes PRIMARY KEY (organization_id, factory_id,
                sector_code, process_code),
            CONSTRAINT fk_fac_enabled_proc_factory FOREIGN KEY (organization_id, factory_id,
                sector_code)
                REFERENCES identity.factories(organization_id, factory_id, sector_code) ON DELETE
                    RESTRICT,
            CONSTRAINT fk_fac_enabled_proc_catalog FOREIGN KEY (sector_code, process_code)
                REFERENCES identity.scientific_catalog_processes(sector_code, process_code) ON
                    DELETE RESTRICT,
            CONSTRAINT ck_fep_status CHECK (status IN ('enabled', 'disabled'))
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.system_role_templates (
            system_role_code TEXT CONSTRAINT pk_system_role_templates PRIMARY KEY,
            display_name TEXT NOT NULL,
            is_admin_role BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_srt_code CHECK (system_role_code ~ '^[a-z][a-z0-9_]{1,63}$')
        )
        """
    )
    op.execute(
        """
        CREATE TABLE identity.system_role_template_permissions (
            system_role_code TEXT NOT NULL CONSTRAINT
                fk_system_role_template_permissions_system_role_code_system_role_templates
                REFERENCES identity.system_role_templates(system_role_code) ON DELETE RESTRICT,
            permission_code TEXT NOT NULL CONSTRAINT
                fk_system_role_template_permissions_permission_code_capability_registry
                REFERENCES identity.capability_registry(capability_code) ON DELETE RESTRICT,
            CONSTRAINT pk_sys_role_tpl_perms PRIMARY KEY (system_role_code, permission_code),
            CONSTRAINT ck_srtp_code CHECK (permission_code ~ '^[a-z_]+:[a-z_]+$')
        )
        """
    )

    op.execute(
        """
        INSERT INTO identity.system_role_templates (system_role_code, display_name, is_admin_role)
            VALUES
            ('org_admin', 'Organization Administrator', true),
            ('plant_manager', 'Plant Manager', false),
            ('plant_engineer', 'Plant Process Engineer', false),
            ('plant_operator', 'Plant Line Operator', false),
            ('plant_viewer', 'Plant Read-Only Viewer', false)
        ON CONFLICT (system_role_code) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO identity.system_role_template_permissions (system_role_code, permission_code)
        SELECT 'org_admin', capability_code FROM identity.capability_registry
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO identity.system_role_template_permissions (system_role_code, permission_code)
            VALUES
            ('plant_manager', 'tenant:read'),
            ('plant_manager', 'factory:read'), ('plant_manager', 'factory:update'),
                ('plant_manager', 'factory:administer'),
            ('plant_manager', 'artifact:read'), ('plant_manager', 'artifact:create'),
                ('plant_manager', 'artifact:delete'),
            ('plant_manager', 'dataset:read'), ('plant_manager', 'dataset:create'),
                ('plant_manager', 'dataset:update'),
            ('plant_manager', 'measurement:read'), ('plant_manager', 'measurement:create'),
            ('plant_manager', 'ml:read'), ('plant_manager', 'ml:execute'), ('plant_manager',
                'ml:approve'),
            ('plant_manager', 'analytics:read'), ('plant_manager', 'analytics:create'),
                ('plant_manager', 'analytics:approve'),
            ('plant_manager', 'optimization:read'), ('plant_manager', 'optimization:execute'),
                ('plant_manager', 'optimization:approve'),
            ('plant_manager', 'integration:read'), ('plant_manager', 'integration:execute'),
            ('plant_manager', 'job:read'), ('plant_manager', 'job:execute'), ('plant_manager',
                'job:update'),
            ('plant_manager', 'publication:publish'),
            ('plant_engineer', 'tenant:read'),
            ('plant_engineer', 'factory:read'), ('plant_engineer', 'artifact:read'),
                ('plant_engineer', 'artifact:create'),
            ('plant_engineer', 'dataset:read'), ('plant_engineer', 'dataset:create'),
                ('plant_engineer', 'dataset:update'),
            ('plant_engineer', 'measurement:read'), ('plant_engineer', 'measurement:create'),
            ('plant_engineer', 'ml:read'), ('plant_engineer', 'ml:execute'),
            ('plant_engineer', 'analytics:read'), ('plant_engineer', 'analytics:create'),
            ('plant_engineer', 'optimization:read'), ('plant_engineer', 'optimization:execute'),
            ('plant_engineer', 'integration:read'), ('plant_engineer', 'integration:execute'),
            ('plant_engineer', 'job:read'), ('plant_engineer', 'job:execute'), ('plant_engineer',
                'job:update'),
            ('plant_engineer', 'publication:publish'),
            ('plant_operator', 'tenant:read'),
            ('plant_operator', 'factory:read'), ('plant_operator', 'artifact:read'),
                ('plant_operator', 'artifact:create'),
            ('plant_operator', 'dataset:read'), ('plant_operator', 'dataset:create'),
            ('plant_operator', 'measurement:read'), ('plant_operator', 'measurement:create'),
            ('plant_operator', 'ml:read'), ('plant_operator', 'analytics:read'), ('plant_operator',
                'optimization:read'),
            ('plant_operator', 'integration:read'), ('plant_operator', 'integration:execute'),
            ('plant_operator', 'job:read'), ('plant_operator', 'job:execute'),
            ('plant_viewer', 'tenant:read'), ('plant_viewer', 'factory:read'), ('plant_viewer',
                'artifact:read'),
            ('plant_viewer', 'dataset:read'), ('plant_viewer', 'measurement:read'),
            ('plant_viewer', 'ml:read'), ('plant_viewer', 'analytics:read'), ('plant_viewer',
                'optimization:read'),
            ('plant_viewer', 'integration:read'), ('plant_viewer', 'job:read')
        ON CONFLICT DO NOTHING
        """
    )

    op.execute(
        """
        CREATE TABLE identity.users (
            user_id UUID CONSTRAINT pk_users PRIMARY KEY DEFAULT gen_random_uuid(),
            email_normalized TEXT NOT NULL CONSTRAINT uq_users_email_normalized UNIQUE,
            display_name TEXT NOT NULL,
            account_status TEXT NOT NULL DEFAULT 'active',
            mfa_enforced BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            deleted_at TIMESTAMPTZ NULL,
            CONSTRAINT ck_users_email CHECK (
                email_normalized = lower(btrim(email_normalized)) AND position('@' IN
                    email_normalized) > 1
            ),
            CONSTRAINT ck_users_display CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 128),
            CONSTRAINT ck_users_status CHECK (account_status IN ('pending', 'active', 'locked',
                'disabled', 'deleted'))
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.user_credentials (
            user_id UUID CONSTRAINT pk_user_credentials PRIMARY KEY
                CONSTRAINT fk_user_credentials_user_id_users REFERENCES identity.users(user_id) ON
                    DELETE RESTRICT,
            password_hash TEXT NOT NULL,
            password_algo_version SMALLINT NOT NULL DEFAULT 1,
            mfa_secret_ciphertext BYTEA NULL,
            kms_key_id TEXT NULL,
            failed_login_count SMALLINT NOT NULL DEFAULT 0,
            locked_until TIMESTAMPTZ NULL,
            password_rotated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ucred_argon2id CHECK (password_hash LIKE '$argon2id$%'),
            CONSTRAINT ck_ucred_algo CHECK (password_algo_version > 0),
            CONSTRAINT ck_ucred_failed CHECK (failed_login_count >= 0)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.roles (
            role_id UUID CONSTRAINT pk_roles PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT fk_roles_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            role_code TEXT NOT NULL,
            display_name TEXT NOT NULL,
            is_protected_system_role BOOLEAN NOT NULL DEFAULT false,
            source_template_code TEXT NULL CONSTRAINT
                fk_roles_source_template_code_system_role_templates
                REFERENCES identity.system_role_templates(system_role_code) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_roles_code CHECK (role_code ~ '^[a-z][a-z0-9_]{1,63}$'),
            CONSTRAINT ck_roles_system CHECK (
                (is_protected_system_role = true AND source_template_code IS NOT NULL)
                OR (is_protected_system_role = false)
            ),
            CONSTRAINT uq_roles_org_role UNIQUE (organization_id, role_id),
            CONSTRAINT uq_roles_org_code UNIQUE (organization_id, role_code)
        )
        """
    )
    op.execute("CREATE INDEX idx_roles_template ON identity.roles (source_template_code)")

    op.execute(
        """
        CREATE TABLE identity.role_permissions (
            organization_id UUID NOT NULL,
            role_id UUID NOT NULL,
            permission_code TEXT NOT NULL CONSTRAINT
                fk_role_permissions_permission_code_capability_registry
                REFERENCES identity.capability_registry(capability_code) ON DELETE RESTRICT,
            CONSTRAINT pk_role_permissions PRIMARY KEY (organization_id, role_id, permission_code),
            CONSTRAINT fk_role_permissions_role FOREIGN KEY (organization_id, role_id)
                REFERENCES identity.roles(organization_id, role_id) ON DELETE CASCADE,
            CONSTRAINT ck_rp_code CHECK (permission_code ~ '^[a-z_]+:[a-z_]+$')
        )
        """
    )

    op.execute(
        """
        CREATE TABLE identity.organization_memberships (
            membership_id UUID CONSTRAINT pk_organization_memberships PRIMARY KEY DEFAULT
                gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT
                fk_organization_memberships_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            user_id UUID NOT NULL CONSTRAINT fk_organization_memberships_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            role_id UUID NOT NULL,
            membership_status TEXT NOT NULL DEFAULT 'active',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            revoked_at TIMESTAMPTZ NULL,
            CONSTRAINT ck_om_status CHECK (membership_status IN ('invited', 'active', 'suspended',
                'revoked')),
            CONSTRAINT uq_org_memberships_org_user UNIQUE (organization_id, user_id),
            CONSTRAINT uq_org_memberships_org_mem UNIQUE (organization_id, membership_id),
            CONSTRAINT fk_org_memberships_role FOREIGN KEY (organization_id, role_id)
                REFERENCES identity.roles(organization_id, role_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_org_memberships_user_active
        ON identity.organization_memberships (user_id, organization_id)
        INCLUDE (membership_id, role_id, membership_status)
        WHERE membership_status = 'active' AND revoked_at IS NULL
        """
    )
    op.execute(
        """
        CREATE INDEX idx_org_memberships_org_role
        ON identity.organization_memberships (organization_id, role_id)
        WHERE membership_status = 'active' AND revoked_at IS NULL
        """
    )

    op.execute(
        """
        CREATE TABLE identity.factory_access_grants (
            organization_id UUID NOT NULL,
            membership_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            access_level TEXT NOT NULL,
            granted_by_user_id UUID NOT NULL CONSTRAINT
                fk_factory_access_grants_granted_by_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            revoked_at TIMESTAMPTZ NULL,
            CONSTRAINT pk_factory_access_grants PRIMARY KEY (organization_id, membership_id,
                factory_id),
            CONSTRAINT fk_fac_grants_membership FOREIGN KEY (organization_id, membership_id)
                REFERENCES identity.organization_memberships(organization_id, membership_id) ON
                    DELETE RESTRICT,
            CONSTRAINT fk_fac_grants_factory FOREIGN KEY (organization_id, factory_id)
                REFERENCES identity.factories(organization_id, factory_id) ON DELETE RESTRICT,
            CONSTRAINT ck_fag_level CHECK (access_level IN ('viewer', 'operator', 'engineer',
                'admin'))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_factory_grants_active_lookup
        ON identity.factory_access_grants (organization_id, membership_id, factory_id)
        INCLUDE (access_level)
        WHERE revoked_at IS NULL
        """
    )
    op.execute(
        """
        CREATE INDEX idx_factory_grants_factory
        ON identity.factory_access_grants (organization_id, factory_id, membership_id)
        INCLUDE (access_level)
        WHERE revoked_at IS NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_factory_grants_granted_by ON identity.factory_access_grants "
        "(granted_by_user_id)"
    )

    op.execute(
        """
        CREATE TABLE identity.auth_sessions (
            session_id UUID CONSTRAINT pk_auth_sessions PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL CONSTRAINT fk_auth_sessions_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            active_organization_id UUID NOT NULL CONSTRAINT
                fk_auth_sessions_active_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            session_token_hash BYTEA NOT NULL CONSTRAINT uq_auth_sessions_session_token_hash UNIQUE,
            ip_hash BYTEA NULL,
            user_agent_hash BYTEA NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ NULL,
            CONSTRAINT fk_auth_sessions_membership FOREIGN KEY (active_organization_id, user_id)
                REFERENCES identity.organization_memberships(organization_id, user_id) ON DELETE
                    RESTRICT,
            CONSTRAINT ck_as_tok_len CHECK (octet_length(session_token_hash) = 32),
            CONSTRAINT ck_as_ip_len CHECK (ip_hash IS NULL OR octet_length(ip_hash) = 32),
            CONSTRAINT ck_as_ua_len CHECK (user_agent_hash IS NULL OR octet_length(user_agent_hash)
                = 32)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_auth_sessions_user_active
        ON identity.auth_sessions (user_id, expires_at DESC)
        WHERE revoked_at IS NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_auth_sessions_org_user ON identity.auth_sessions "
        "(active_organization_id, user_id)"
    )

    op.execute(
        """
        CREATE TABLE identity.auth_tokens (
            token_id UUID CONSTRAINT pk_auth_tokens PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL CONSTRAINT fk_auth_tokens_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            organization_id UUID NULL CONSTRAINT fk_auth_tokens_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            token_purpose TEXT NOT NULL,
            token_hash BYTEA NOT NULL CONSTRAINT uq_auth_tokens_token_hash UNIQUE,
            token_family_id UUID NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            consumed_at TIMESTAMPTZ NULL,
            revoked_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_at_purpose CHECK (
                token_purpose IN ('refresh', 'api_key', 'password_reset', 'invite', 'email_verify')
            ),
            CONSTRAINT ck_at_tok_len CHECK (octet_length(token_hash) = 32)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_auth_tokens_user_purpose
        ON identity.auth_tokens (user_id, token_purpose, expires_at DESC)
        WHERE revoked_at IS NULL AND consumed_at IS NULL
        """
    )
    op.execute("CREATE INDEX idx_auth_tokens_org ON identity.auth_tokens (organization_id)")

    # Schema & Broker Privileges (NO runtime access to context_signing_keys or credentials)
    op.execute("GRANT USAGE ON SCHEMA extensions TO taqamind_identity_broker, taqamind_monitor")
    op.execute(
        "GRANT USAGE ON SCHEMA identity TO taqamind_identity_broker, taqamind_api, "
        "taqamind_auth, taqamind_worker, taqamind_maintenance"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON identity.context_signing_keys TO taqamind_identity_broker"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON identity.organizations, identity.users TO "
        "taqamind_identity_broker"
    )
    op.execute(
        """
        GRANT SELECT ON
            identity.capability_registry,
            identity.factories,
            identity.system_role_templates,
            identity.system_role_template_permissions,
            identity.auth_sessions
        TO taqamind_identity_broker
        """
    )
    op.execute("GRANT UPDATE (last_seen_at) ON identity.auth_sessions TO taqamind_identity_broker")
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            identity.roles,
            identity.role_permissions,
            identity.organization_memberships,
            identity.factory_access_grants
        TO taqamind_identity_broker
        """
    )

    # Broker 1 Functions owned by taqamind_identity_broker (0 SECURITY DEFINER owned by
    # taqamind_owner)
    op.execute("GRANT USAGE, CREATE ON SCHEMA identity TO taqamind_identity_broker")
    op.execute("SET LOCAL ROLE taqamind_identity_broker")

    op.execute(
        """
        CREATE FUNCTION identity.factory_access_rank(p_level TEXT) RETURNS SMALLINT
        LANGUAGE sql IMMUTABLE SET search_path = ''
        AS $$
            SELECT CASE p_level
                WHEN 'viewer' THEN 1::smallint
                WHEN 'operator' THEN 2::smallint
                WHEN 'engineer' THEN 3::smallint
                WHEN 'admin' THEN 4::smallint
                ELSE 0::smallint
            END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.initialize_context_signing_key() RETURNS SMALLINT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_kid SMALLINT;
        BEGIN
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.ctx_key_rotation', 0)
            );
            SELECT k.key_id INTO v_kid
            FROM identity.context_signing_keys AS k
            WHERE k.is_active = TRUE
            ORDER BY k.key_id DESC
            LIMIT 1;
            IF FOUND THEN
                RETURN v_kid;
            END IF;
            SELECT (COALESCE(MAX(k.key_id), 0) + 1)::smallint INTO v_kid
            FROM identity.context_signing_keys AS k;
            INSERT INTO identity.context_signing_keys (key_id, hmac_secret, is_active, rotated_at)
            VALUES (v_kid, extensions.gen_random_bytes(32), TRUE, pg_catalog.clock_timestamp());
            RETURN v_kid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.rotate_context_signing_key(
            p_deactivate_previous BOOLEAN DEFAULT FALSE
        ) RETURNS SMALLINT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_new_kid SMALLINT;
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
        BEGIN
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.ctx_key_rotation', 0)
            );
            SELECT (COALESCE(MAX(k.key_id), 0) + 1)::smallint INTO v_new_kid
            FROM identity.context_signing_keys AS k;
            INSERT INTO identity.context_signing_keys (key_id, hmac_secret, is_active, rotated_at)
            VALUES (v_new_kid, extensions.gen_random_bytes(32), TRUE, v_now);
            IF COALESCE(p_deactivate_previous, FALSE) THEN
                UPDATE identity.context_signing_keys
                SET is_active = FALSE, rotated_at = v_now
                WHERE key_id < v_new_kid AND is_active = TRUE;
            END IF;
            RETURN v_new_kid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.deactivate_context_signing_key(p_key_id SMALLINT) RETURNS BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_active_others INTEGER;
            v_rc INTEGER := 0;
        BEGIN
            IF p_key_id IS NULL THEN
                RAISE EXCEPTION 'key_id cannot be NULL' USING ERRCODE = '22004';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.ctx_key_rotation', 0)
            );
            SELECT COUNT(*) INTO v_active_others
            FROM identity.context_signing_keys AS k
            WHERE k.is_active = TRUE AND k.key_id <> p_key_id;
            IF v_active_others = 0 THEN
                RAISE EXCEPTION 'Cannot deactivate the last active signing key' USING ERRCODE =
                    '55000';
            END IF;
            UPDATE identity.context_signing_keys
            SET is_active = FALSE, rotated_at = pg_catalog.clock_timestamp()
            WHERE key_id = p_key_id AND is_active = TRUE;
            GET DIAGNOSTICS v_rc = ROW_COUNT;
            RETURN v_rc = 1;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.verified_session_claims()
        RETURNS TABLE (session_id UUID, organization_id UUID, user_id UUID, role_code TEXT)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_payload TEXT := NULLIF(pg_catalog.current_setting('app.ctx_payload', true), '');
            v_parts TEXT[];
            v_sid UUID;
            v_oid UUID;
            v_uid UUID;
            v_live RECORD;
        BEGIN
            IF NOT identity.context_mac_valid() OR v_payload IS NULL THEN
                RETURN;
            END IF;
            v_parts := pg_catalog.string_to_array(v_payload, '|');
            BEGIN
                v_sid := v_parts[2]::uuid;
                v_oid := v_parts[3]::uuid;
                v_uid := v_parts[4]::uuid;
            EXCEPTION WHEN invalid_text_representation THEN
                RETURN;
            END;

            SELECT s.session_id, s.active_organization_id, s.user_id, r.role_code
            INTO v_live
            FROM identity.auth_sessions AS s
            JOIN identity.users AS u ON u.user_id = s.user_id
            JOIN identity.organizations AS o ON o.organization_id = s.active_organization_id
            JOIN identity.organization_memberships AS m
              ON m.organization_id = s.active_organization_id AND m.user_id = s.user_id
            JOIN identity.roles AS r
              ON r.organization_id = m.organization_id AND r.role_id = m.role_id
            WHERE s.session_id = v_sid
              AND s.active_organization_id = v_oid
              AND s.user_id = v_uid
              AND s.revoked_at IS NULL
              AND s.expires_at > pg_catalog.clock_timestamp()
              AND u.account_status = 'active'
              AND u.deleted_at IS NULL
              AND o.status = 'active'
              AND m.membership_status = 'active'
              AND m.revoked_at IS NULL;

            IF NOT FOUND THEN
                RETURN;
            END IF;
            session_id := v_live.session_id;
            organization_id := v_live.active_organization_id;
            user_id := v_live.user_id;
            role_code := v_live.role_code;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.safe_current_org_id() RETURNS UUID
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$ SELECT c.organization_id FROM identity.verified_session_claims() AS c LIMIT 1; $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION identity.safe_current_user_id() RETURNS UUID
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$ SELECT c.user_id FROM identity.verified_session_claims() AS c LIMIT 1; $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION identity.safe_current_session_id() RETURNS UUID
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$ SELECT c.session_id FROM identity.verified_session_claims() AS c LIMIT 1; $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.bind_verified_session_context(p_session_token_hash BYTEA)
        RETURNS TABLE (session_id UUID, user_id UUID, active_organization_id UUID, role_code TEXT)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_rec RECORD;
            v_key RECORD;
            v_tx_ts TEXT := pg_catalog.to_char(
                pg_catalog.transaction_timestamp() AT TIME ZONE 'UTC',
                'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
            );
            v_payload TEXT;
            v_mac TEXT;
        BEGIN
            IF p_session_token_hash IS NULL THEN
                PERFORM pg_catalog.set_config('app.ctx_payload', '', true);
                PERFORM pg_catalog.set_config('app.ctx_mac', '', true);
                RETURN;
            END IF;

            SELECT s.session_id, s.user_id, s.active_organization_id, r.role_code
            INTO v_rec
            FROM identity.auth_sessions AS s
            JOIN identity.users AS u ON u.user_id = s.user_id
            JOIN identity.organizations AS o ON o.organization_id = s.active_organization_id
            JOIN identity.organization_memberships AS m
              ON m.organization_id = s.active_organization_id AND m.user_id = s.user_id
            JOIN identity.roles AS r
              ON r.organization_id = m.organization_id AND r.role_id = m.role_id
            WHERE s.session_token_hash = p_session_token_hash
              AND s.revoked_at IS NULL
              AND s.expires_at > v_now
              AND u.account_status = 'active'
              AND u.deleted_at IS NULL
              AND o.status = 'active'
              AND m.membership_status = 'active'
              AND m.revoked_at IS NULL;

            IF NOT FOUND THEN
                PERFORM pg_catalog.set_config('app.ctx_payload', '', true);
                PERFORM pg_catalog.set_config('app.ctx_mac', '', true);
                RETURN;
            END IF;

            SELECT k.key_id, k.hmac_secret INTO v_key
            FROM identity.context_signing_keys AS k
            WHERE k.is_active = TRUE
            ORDER BY k.key_id DESC
            LIMIT 1;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'No active context signing key' USING ERRCODE = '55000';
            END IF;

            v_payload := pg_catalog.format(
                'v1|%s|%s|%s|%s|%s|%s',
                v_rec.session_id,
                v_rec.active_organization_id,
                v_rec.user_id,
                pg_catalog.pg_backend_pid(),
                v_tx_ts,
                v_key.key_id
            );
            v_mac := pg_catalog.encode(
                extensions.hmac(pg_catalog.convert_to(v_payload, 'UTF8'), v_key.hmac_secret,
                    'sha256'),
                'hex'
            );
            PERFORM pg_catalog.set_config('app.ctx_payload', v_payload, true);
            PERFORM pg_catalog.set_config('app.ctx_mac', v_mac, true);

            session_id := v_rec.session_id;
            user_id := v_rec.user_id;
            active_organization_id := v_rec.active_organization_id;
            role_code := v_rec.role_code;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.touch_session_activity(p_min_interval_seconds INTEGER DEFAULT 60)
        RETURNS BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_c RECORD;
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_sid UUID;
        BEGIN
            SELECT * INTO v_c FROM identity.verified_session_claims();
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
            SELECT s.session_id INTO v_sid
            FROM identity.auth_sessions AS s
            WHERE s.session_id = v_c.session_id
              AND s.revoked_at IS NULL
              AND s.last_seen_at <= v_now - pg_catalog.make_interval(secs => GREATEST(1,
                  p_min_interval_seconds))
            FOR UPDATE SKIP LOCKED;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
            UPDATE identity.auth_sessions SET last_seen_at = v_now WHERE session_id = v_sid;
            RETURN TRUE;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.is_active_org_member(p_org_id UUID) RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
            SELECT CASE WHEN p_org_id IS NULL THEN FALSE
            ELSE EXISTS (
                SELECT 1 FROM identity.verified_session_claims() AS c WHERE c.organization_id =
                    p_org_id
            ) END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.is_active_org_admin(p_org_id UUID) RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
            SELECT CASE WHEN p_org_id IS NULL THEN FALSE
            ELSE EXISTS (
                SELECT 1 FROM identity.verified_session_claims() AS c
                WHERE c.organization_id = p_org_id AND c.role_code = 'org_admin'
            ) END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.has_org_capability(p_org_id UUID, p_capability_code TEXT) RETURNS
            BOOLEAN
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
            SELECT CASE WHEN p_org_id IS NULL OR p_capability_code IS NULL THEN FALSE
            ELSE EXISTS (
                SELECT 1
                FROM identity.verified_session_claims() AS c
                JOIN identity.capability_registry AS cap ON cap.capability_code = p_capability_code
                JOIN identity.organization_memberships AS m
                  ON m.organization_id = c.organization_id AND m.user_id = c.user_id
                 AND m.membership_status = 'active' AND m.revoked_at IS NULL
                WHERE c.organization_id = p_org_id
                  AND (
                      c.role_code = 'org_admin'
                      OR EXISTS (
                          SELECT 1 FROM identity.role_permissions AS rp
                          WHERE rp.organization_id = m.organization_id
                            AND rp.role_id = m.role_id
                            AND rp.permission_code = cap.capability_code
                      )
                  )
            ) END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.has_factory_capability(
            p_org_id UUID, p_factory_id UUID, p_capability_code TEXT
        ) RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
            SELECT CASE WHEN p_org_id IS NULL OR p_factory_id IS NULL OR p_capability_code IS NULL
                THEN FALSE
            ELSE EXISTS (
                SELECT 1
                FROM identity.verified_session_claims() AS c
                JOIN identity.capability_registry AS cap ON cap.capability_code = p_capability_code
                JOIN identity.organization_memberships AS m
                  ON m.organization_id = c.organization_id AND m.user_id = c.user_id
                 AND m.membership_status = 'active' AND m.revoked_at IS NULL
                WHERE c.organization_id = p_org_id
                  AND (
                      c.role_code = 'org_admin'
                      OR (
                          EXISTS (
                              SELECT 1 FROM identity.role_permissions AS rp
                              WHERE rp.organization_id = m.organization_id
                                AND rp.role_id = m.role_id
                                AND rp.permission_code = cap.capability_code
                          )
                          AND EXISTS (
                              SELECT 1 FROM identity.factory_access_grants AS fg
                              WHERE fg.organization_id = m.organization_id
                                AND fg.membership_id = m.membership_id
                                AND fg.factory_id = p_factory_id
                                AND fg.revoked_at IS NULL
                                AND identity.factory_access_rank(fg.access_level) >=
                                    cap.min_factory_rank
                          )
                      )
                  )
            ) END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.has_factory_access(p_org_id UUID, p_factory_id UUID) RETURNS
            BOOLEAN
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$ SELECT identity.has_factory_capability(p_org_id, p_factory_id, 'factory:read'); $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.get_org_visible_users()
        RETURNS TABLE (
            user_id UUID, email_normalized TEXT, display_name TEXT,
            account_status TEXT, role_code TEXT, membership_status TEXT
        )
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'tenant:read') THEN
                RAISE EXCEPTION 'Unauthorized tenant user roster lookup' USING ERRCODE = '42501';
            END IF;
            RETURN QUERY
            SELECT u.user_id, u.email_normalized, u.display_name, u.account_status, r.role_code,
                m.membership_status
            FROM identity.organization_memberships AS m
            JOIN identity.users AS u ON u.user_id = m.user_id
            JOIN identity.roles AS r ON r.organization_id = m.organization_id AND r.role_id =
                m.role_id
            WHERE m.organization_id = v_oid AND m.revoked_at IS NULL
            ORDER BY u.user_id;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.update_own_profile(p_display_name TEXT) RETURNS BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_rc INTEGER := 0;
        BEGIN
            IF NOT identity.is_active_org_member(v_oid) OR v_uid IS NULL THEN
                RAISE EXCEPTION 'Unauthorized profile update context' USING ERRCODE = '42501';
            END IF;
            UPDATE identity.users SET display_name = pg_catalog.btrim(p_display_name) WHERE user_id
                = v_uid;
            GET DIAGNOSTICS v_rc = ROW_COUNT;
            RETURN v_rc = 1;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.provision_org_system_roles(p_org_id UUID) RETURNS INTEGER
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_tpl RECORD;
            v_role_id UUID;
            v_cnt INTEGER := 0;
        BEGIN
            FOR v_tpl IN SELECT system_role_code, display_name FROM identity.system_role_templates
                LOOP
                INSERT INTO identity.roles (
                    organization_id, role_code, display_name, is_protected_system_role,
                        source_template_code
                ) VALUES (
                    p_org_id, v_tpl.system_role_code, v_tpl.display_name, TRUE,
                        v_tpl.system_role_code
                )
                ON CONFLICT (organization_id, role_code) DO NOTHING
                RETURNING role_id INTO v_role_id;
                IF v_role_id IS NOT NULL THEN
                    INSERT INTO identity.role_permissions (organization_id, role_id,
                        permission_code)
                    SELECT p_org_id, v_role_id, sp.permission_code
                    FROM identity.system_role_template_permissions AS sp
                    WHERE sp.system_role_code = v_tpl.system_role_code
                    ON CONFLICT DO NOTHING;
                    v_cnt := v_cnt + 1;
                END IF;
            END LOOP;
            RETURN v_cnt;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.bootstrap_organization(
            p_slug TEXT,
            p_display_name TEXT,
            p_kms_key_alias TEXT,
            p_initial_admin_user_id UUID
        ) RETURNS TABLE (organization_id UUID, org_admin_role_id UUID, admin_membership_id UUID)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID;
            v_rid UUID;
            v_mid UUID;
        BEGIN
            IF p_slug IS NULL OR p_display_name IS NULL OR p_kms_key_alias IS NULL OR
                p_initial_admin_user_id IS NULL THEN
                RAISE EXCEPTION 'Organization onboarding arguments cannot be NULL' USING ERRCODE =
                    '22004';
            END IF;
            INSERT INTO identity.organizations (slug, display_name, kms_key_alias)
            VALUES (p_slug, p_display_name, p_kms_key_alias)
            RETURNING identity.organizations.organization_id INTO v_oid;

            PERFORM identity.provision_org_system_roles(v_oid);

            SELECT r.role_id INTO STRICT v_rid
            FROM identity.roles AS r
            WHERE r.organization_id = v_oid AND r.role_code = 'org_admin';

            INSERT INTO identity.organization_memberships (
                organization_id, user_id, role_id, membership_status
            ) VALUES (v_oid, p_initial_admin_user_id, v_rid, 'active')
            RETURNING identity.organization_memberships.membership_id INTO v_mid;

            organization_id := v_oid;
            org_admin_role_id := v_rid;
            admin_membership_id := v_mid;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.create_org_custom_role(
            p_role_code TEXT, p_display_name TEXT, p_permissions TEXT[]
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_role_id UUID;
            v_perm TEXT;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'tenant:administer') THEN
                RAISE EXCEPTION 'Organization administrator privilege required' USING ERRCODE =
                    '42501';
            END IF;
            IF EXISTS (SELECT 1 FROM identity.system_role_templates WHERE system_role_code =
                p_role_code) THEN
                RAISE EXCEPTION 'Cannot shadow protected system template role code %', p_role_code
                    USING ERRCODE = '42501';
            END IF;
            INSERT INTO identity.roles (organization_id, role_code, display_name,
                is_protected_system_role)
            VALUES (v_oid, p_role_code, p_display_name, FALSE)
            RETURNING role_id INTO v_role_id;
            FOREACH v_perm IN ARRAY COALESCE(p_permissions, ARRAY[]::TEXT[]) LOOP
                INSERT INTO identity.role_permissions (organization_id, role_id, permission_code)
                VALUES (v_oid, v_role_id, v_perm);
            END LOOP;
            RETURN v_role_id;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.update_org_custom_role_permissions(
            p_role_id UUID, p_permissions TEXT[]
        ) RETURNS VOID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_prot BOOLEAN;
            v_perm TEXT;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'tenant:administer') THEN
                RAISE EXCEPTION 'Organization administrator privilege required' USING ERRCODE =
                    '42501';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.authz_epoch:' || v_oid::text, 0)
            );
            SELECT r.is_protected_system_role INTO v_prot
            FROM identity.roles AS r
            WHERE r.organization_id = v_oid AND r.role_id = p_role_id
            FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Target role not found within caller organization' USING ERRCODE =
                    '42501';
            END IF;
            IF v_prot THEN
                RAISE EXCEPTION 'Protected system role permissions are immutable' USING ERRCODE =
                    '42501';
            END IF;
            DELETE FROM identity.role_permissions WHERE organization_id = v_oid AND role_id =
                p_role_id;
            FOREACH v_perm IN ARRAY COALESCE(p_permissions, ARRAY[]::TEXT[]) LOOP
                INSERT INTO identity.role_permissions (organization_id, role_id, permission_code)
                VALUES (v_oid, p_role_id, v_perm);
            END LOOP;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.assign_org_membership(p_user_id UUID, p_role_id UUID) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_mid UUID;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'tenant:administer') THEN
                RAISE EXCEPTION 'Organization administrator privilege required' USING ERRCODE =
                    '42501';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.authz_epoch:' || v_oid::text, 0)
            );
            IF NOT EXISTS (SELECT 1 FROM identity.roles WHERE organization_id = v_oid AND role_id =
                p_role_id) THEN
                RAISE EXCEPTION 'Role % does not belong to organization %', p_role_id, v_oid USING
                    ERRCODE = '42501';
            END IF;
            INSERT INTO identity.organization_memberships (organization_id, user_id, role_id,
                membership_status)
            VALUES (v_oid, p_user_id, p_role_id, 'active')
            ON CONFLICT (organization_id, user_id)
            DO UPDATE SET role_id = EXCLUDED.role_id, membership_status = 'active', revoked_at =
                NULL
            RETURNING membership_id INTO v_mid;
            RETURN v_mid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.revoke_or_demote_org_membership(
            p_target_user_id UUID, p_new_status TEXT, p_new_role_id UUID DEFAULT NULL
        ) RETURNS VOID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_target RECORD;
            v_admin_count INTEGER;
            v_new_role_code TEXT;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'tenant:administer') THEN
                RAISE EXCEPTION 'Organization administrator privilege required' USING ERRCODE =
                    '42501';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.authz_epoch:' || v_oid::text, 0)
            );
            PERFORM 1 FROM identity.organization_memberships AS m
            WHERE m.organization_id = v_oid ORDER BY m.membership_id FOR UPDATE;

            SELECT m.membership_id, m.role_id, m.membership_status, r.role_code
            INTO v_target
            FROM identity.organization_memberships AS m
            JOIN identity.roles AS r ON r.organization_id = m.organization_id AND r.role_id =
                m.role_id
            WHERE m.organization_id = v_oid AND m.user_id = p_target_user_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Membership not found in caller organization' USING ERRCODE =
                    'P0002';
            END IF;

            IF p_new_role_id IS NOT NULL THEN
                SELECT r.role_code INTO v_new_role_code
                FROM identity.roles AS r WHERE r.organization_id = v_oid AND r.role_id =
                    p_new_role_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Replacement role outside caller organization' USING ERRCODE =
                        '42501';
                END IF;
            ELSE
                v_new_role_code := v_target.role_code;
            END IF;

            IF v_target.role_code = 'org_admin' AND v_target.membership_status = 'active'
               AND (p_new_status <> 'active' OR v_new_role_code <> 'org_admin') THEN
                SELECT COUNT(*) INTO v_admin_count
                FROM identity.organization_memberships AS m
                JOIN identity.roles AS r ON r.organization_id = m.organization_id AND r.role_id =
                    m.role_id
                JOIN identity.users AS u ON u.user_id = m.user_id
                WHERE m.organization_id = v_oid
                  AND m.membership_status = 'active'
                  AND m.revoked_at IS NULL
                  AND u.account_status = 'active'
                  AND u.deleted_at IS NULL
                  AND r.role_code = 'org_admin';
                IF v_admin_count <= 1 THEN
                    RAISE EXCEPTION 'Cannot remove or demote the last active org_admin' USING
                        ERRCODE = 'P0001';
                END IF;
            END IF;

            UPDATE identity.organization_memberships
            SET membership_status = p_new_status,
                role_id = COALESCE(p_new_role_id, role_id),
                revoked_at = CASE WHEN p_new_status = 'revoked' THEN pg_catalog.clock_timestamp()
                    ELSE NULL END
            WHERE organization_id = v_oid AND user_id = p_target_user_id;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.grant_factory_access(
            p_membership_id UUID, p_factory_id UUID, p_access_level TEXT
        ) RETURNS VOID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
        BEGIN
            IF NOT identity.has_factory_capability(v_oid, p_factory_id, 'factory:administer') THEN
                RAISE EXCEPTION 'Factory administration privilege required' USING ERRCODE = '42501';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.authz_epoch:' || v_oid::text, 0)
            );
            INSERT INTO identity.factory_access_grants (
                organization_id, membership_id, factory_id, access_level, granted_by_user_id,
                    revoked_at
            ) VALUES (v_oid, p_membership_id, p_factory_id, p_access_level, v_uid, NULL)
            ON CONFLICT (organization_id, membership_id, factory_id)
            DO UPDATE SET access_level = EXCLUDED.access_level,
                          granted_by_user_id = v_uid,
                          granted_at = pg_catalog.clock_timestamp(),
                          revoked_at = NULL;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION identity.revoke_factory_access(p_membership_id UUID, p_factory_id UUID)
            RETURNS BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_rc INTEGER;
        BEGIN
            IF NOT identity.has_factory_capability(v_oid, p_factory_id, 'factory:administer') THEN
                RAISE EXCEPTION 'Factory administration privilege required' USING ERRCODE = '42501';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended('taqamind.authz_epoch:' || v_oid::text, 0)
            );
            UPDATE identity.factory_access_grants
            SET revoked_at = pg_catalog.clock_timestamp()
            WHERE organization_id = v_oid AND membership_id = p_membership_id
              AND factory_id = p_factory_id AND revoked_at IS NULL;
            GET DIAGNOSTICS v_rc = ROW_COUNT;
            RETURN v_rc > 0;
        END;
        $$
        """
    )

    for fn in (
        "factory_access_rank(TEXT)",
        "initialize_context_signing_key()",
        "rotate_context_signing_key(BOOLEAN)",
        "deactivate_context_signing_key(SMALLINT)",
        "verified_session_claims()",
        "safe_current_org_id()",
        "safe_current_user_id()",
        "safe_current_session_id()",
        "bind_verified_session_context(BYTEA)",
        "touch_session_activity(INTEGER)",
        "is_active_org_member(UUID)",
        "is_active_org_admin(UUID)",
        "has_org_capability(UUID, TEXT)",
        "has_factory_capability(UUID, UUID, TEXT)",
        "has_factory_access(UUID, UUID)",
        "get_org_visible_users()",
        "update_own_profile(TEXT)",
        "provision_org_system_roles(UUID)",
        "bootstrap_organization(TEXT, TEXT, TEXT, UUID)",
        "create_org_custom_role(TEXT, TEXT, TEXT[])",
        "update_org_custom_role_permissions(UUID, TEXT[])",
        "assign_org_membership(UUID, UUID)",
        "revoke_or_demote_org_membership(UUID, TEXT, UUID)",
        "grant_factory_access(UUID, UUID, TEXT)",
        "revoke_factory_access(UUID, UUID)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION identity.{fn} FROM PUBLIC")

    # Function EXECUTE grants (executed while still taqamind_identity_broker owner)
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.factory_access_rank(TEXT) TO taqamind_owner, "
        "taqamind_identity_broker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.initialize_context_signing_key() TO "
        "taqamind_migrator, taqamind_maintenance"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.rotate_context_signing_key(BOOLEAN) TO "
        "taqamind_migrator, taqamind_maintenance"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.deactivate_context_signing_key(SMALLINT) TO "
        "taqamind_migrator, taqamind_maintenance"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.safe_current_org_id() TO taqamind_owner, "
        "taqamind_api, taqamind_worker, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.safe_current_user_id() TO taqamind_owner, "
        "taqamind_api, taqamind_worker, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.safe_current_session_id() TO taqamind_owner, "
        "taqamind_api, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.bind_verified_session_context(BYTEA) TO taqamind_api, "
        "taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.touch_session_activity(INTEGER) TO taqamind_api, "
        "taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.is_active_org_member(UUID) TO taqamind_owner, "
        "taqamind_api, taqamind_worker, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.is_active_org_admin(UUID) TO taqamind_owner, "
        "taqamind_api, taqamind_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.has_org_capability(UUID, TEXT) TO taqamind_owner, "
        "taqamind_api, taqamind_worker, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.has_factory_capability(UUID, UUID, TEXT) TO "
        "taqamind_owner, taqamind_api, taqamind_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.has_factory_access(UUID, UUID) TO taqamind_owner, "
        "taqamind_api, taqamind_worker"
    )
    op.execute("GRANT EXECUTE ON FUNCTION identity.get_org_visible_users() TO taqamind_api")
    op.execute("GRANT EXECUTE ON FUNCTION identity.update_own_profile(TEXT) TO taqamind_api")
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.provision_org_system_roles(UUID) TO "
        "taqamind_migrator, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.bootstrap_organization(TEXT, TEXT, TEXT, UUID) TO "
        "taqamind_migrator, taqamind_auth"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.create_org_custom_role(TEXT, TEXT, TEXT[]) TO "
        "taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.update_org_custom_role_permissions(UUID, TEXT[]) TO "
        "taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.assign_org_membership(UUID, UUID) TO taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.revoke_or_demote_org_membership(UUID, TEXT, UUID) TO "
        "taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.grant_factory_access(UUID, UUID, TEXT) TO taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.revoke_factory_access(UUID, UUID) TO taqamind_api"
    )

    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA identity FROM taqamind_identity_broker")

    # RLS Policies on identity tables
    op.execute(
        "CREATE POLICY ctx_keys_id_broker_insert ON identity.context_signing_keys "
        "FOR INSERT TO taqamind_identity_broker WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY ctx_keys_id_broker_update ON identity.context_signing_keys "
        "FOR UPDATE TO taqamind_identity_broker USING (true) WITH CHECK (true)"
    )

    for tbl in (
        "identity.organizations",
        "identity.roles",
        "identity.role_permissions",
        "identity.organization_memberships",
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY org_cmd_select ON {tbl} FOR SELECT TO taqamind_api "
            f"USING (organization_id = (SELECT identity.safe_current_org_id()) "
            f"AND (SELECT identity.has_org_capability(organization_id, 'tenant:read')))"
        )

    op.execute("ALTER TABLE identity.factories ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.factories FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY fac_cmd_select ON identity.factories FOR SELECT TO taqamind_api, "
        "taqamind_worker "
        "USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, 'factory:read')))"
    )
    op.execute(
        "CREATE POLICY fac_cmd_insert_org ON identity.factories FOR INSERT TO taqamind_api "
        "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'factory:create')))"
    )
    op.execute(
        "CREATE POLICY fac_cmd_update ON identity.factories FOR UPDATE TO taqamind_api "
        "USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, "
        "'factory:update'))) "
        "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, "
        "'factory:update')))"
    )

    op.execute("ALTER TABLE identity.factory_enabled_processes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.factory_enabled_processes FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY fep_cmd_select ON identity.factory_enabled_processes "
        "FOR SELECT TO taqamind_api, taqamind_worker "
        "USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, 'factory:read')))"
    )
    op.execute(
        "CREATE POLICY fep_cmd_insert ON identity.factory_enabled_processes "
        "FOR INSERT TO taqamind_api "
        "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, "
        "'factory:administer')))"
    )

    op.execute("ALTER TABLE identity.factory_access_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.factory_access_grants FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY fag_cmd_select ON identity.factory_access_grants "
        "FOR SELECT TO taqamind_api, taqamind_worker "
        "USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, 'factory:read')))"
    )

    op.execute("ALTER TABLE identity.users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.users FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY users_auth_all ON identity.users FOR ALL TO taqamind_auth "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY users_id_broker_all ON identity.users FOR ALL TO taqamind_identity_broker "
        "USING (true) WITH CHECK (true)"
    )

    op.execute("ALTER TABLE identity.user_credentials ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.user_credentials FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY ucred_auth_all ON identity.user_credentials FOR ALL TO taqamind_auth "
        "USING (true) WITH CHECK (true)"
    )

    op.execute("ALTER TABLE identity.auth_sessions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.auth_sessions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY auth_sessions_broker_all ON identity.auth_sessions "
        "FOR ALL TO taqamind_identity_broker, taqamind_auth USING (true) WITH CHECK (true)"
    )

    op.execute("ALTER TABLE identity.auth_tokens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.auth_tokens FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY auth_tokens_auth_all ON identity.auth_tokens FOR ALL TO taqamind_auth "
        "USING (true) WITH CHECK (true)"
    )

    op.execute(
        "CREATE POLICY id_broker_orgs ON identity.organizations FOR ALL TO "
        "taqamind_identity_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY id_broker_roles ON identity.roles FOR ALL TO taqamind_identity_broker "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY id_broker_rperms ON identity.role_permissions FOR ALL TO "
        "taqamind_identity_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY id_broker_mems ON identity.organization_memberships FOR ALL TO "
        "taqamind_identity_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY id_broker_fgrants ON identity.factory_access_grants FOR ALL TO "
        "taqamind_identity_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY id_broker_facts ON identity.factories FOR SELECT TO "
        "taqamind_identity_broker USING (true)"
    )

    op.execute(
        "CREATE POLICY auth_role_mems_select ON identity.organization_memberships FOR SELECT TO "
        "taqamind_auth USING (true)"
    )
    op.execute(
        "CREATE POLICY auth_role_roles_select ON identity.roles FOR SELECT TO taqamind_auth USING "
        "(true)"
    )
    op.execute(
        "CREATE POLICY auth_role_orgs_select ON identity.organizations FOR SELECT TO "
        "taqamind_auth USING (true)"
    )
    op.execute(
        "CREATE POLICY auth_role_role_perms_select ON identity.role_permissions FOR SELECT TO "
        "taqamind_auth USING (true)"
    )

    # Login Role Table Grants
    op.execute(
        """
        GRANT SELECT ON
            identity.capability_registry,
            identity.organizations,
            identity.factories,
            identity.factory_enabled_processes,
            identity.scientific_catalog_processes,
            identity.scientific_catalog_tasks,
            identity.system_role_templates,
            identity.system_role_template_permissions,
            identity.roles,
            identity.role_permissions,
            identity.organization_memberships,
            identity.factory_access_grants
        TO taqamind_api
        """
    )
    op.execute("GRANT INSERT, UPDATE (display_name, status) ON identity.factories TO taqamind_api")
    op.execute("GRANT INSERT ON identity.factory_enabled_processes TO taqamind_api")

    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON identity.users, identity.user_credentials, "
        "identity.auth_sessions, identity.auth_tokens TO taqamind_auth"
    )
    op.execute(
        "GRANT SELECT ON identity.organizations, identity.organization_memberships, "
        "identity.roles, identity.role_permissions TO taqamind_auth"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS ctx_keys_id_broker_insert ON identity.context_signing_keys")
    op.execute("DROP POLICY IF EXISTS ctx_keys_id_broker_update ON identity.context_signing_keys")
    op.execute(
        "REVOKE INSERT, UPDATE ON identity.context_signing_keys FROM taqamind_identity_broker"
    )

    for tbl in (
        "auth_tokens",
        "auth_sessions",
        "factory_access_grants",
        "organization_memberships",
        "role_permissions",
        "roles",
        "user_credentials",
        "users",
        "system_role_template_permissions",
        "system_role_templates",
        "factory_enabled_processes",
        "scientific_catalog_tasks",
        "scientific_catalog_processes",
        "factories",
        "organizations",
        "capability_registry",
    ):
        op.execute(f"DROP TABLE identity.{tbl} RESTRICT")

    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    for fn in (
        "revoke_factory_access(UUID, UUID)",
        "grant_factory_access(UUID, UUID, TEXT)",
        "revoke_or_demote_org_membership(UUID, TEXT, UUID)",
        "assign_org_membership(UUID, UUID)",
        "update_org_custom_role_permissions(UUID, TEXT[])",
        "create_org_custom_role(TEXT, TEXT, TEXT[])",
        "bootstrap_organization(TEXT, TEXT, TEXT, UUID)",
        "provision_org_system_roles(UUID)",
        "update_own_profile(TEXT)",
        "get_org_visible_users()",
        "has_factory_access(UUID, UUID)",
        "has_factory_capability(UUID, UUID, TEXT)",
        "has_org_capability(UUID, TEXT)",
        "is_active_org_admin(UUID)",
        "is_active_org_member(UUID)",
        "touch_session_activity(INTEGER)",
        "bind_verified_session_context(BYTEA)",
        "safe_current_session_id()",
        "safe_current_user_id()",
        "safe_current_org_id()",
        "verified_session_claims()",
        "deactivate_context_signing_key(SMALLINT)",
        "rotate_context_signing_key(BOOLEAN)",
        "initialize_context_signing_key()",
        "factory_access_rank(TEXT)",
    ):
        op.execute(f"DROP FUNCTION identity.{fn} RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_owner")
