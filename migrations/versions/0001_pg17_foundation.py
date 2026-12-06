"""Create protected domain namespaces and the transaction-context verification primitive."""

from alembic import op

revision = "0001_pg17_foundation"
down_revision = None
branch_labels = None
depends_on = None

# Revision contents are immutable, including this explicit namespace inventory.
SCHEMAS = (
    "identity",
    "industrial",
    "ml",
    "analytics",
    "optimization",
    "integration",
    "operations",
    "audit",
)


def upgrade() -> None:
    # An unexpected pre-existing namespace requires investigation. Never adopt it silently.
    for schema in SCHEMAS:
        op.execute(f"CREATE SCHEMA {schema} AUTHORIZATION taqamind_owner")
        op.execute(f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC")

    op.execute("ALTER TABLE migrations.alembic_version ALTER version_num TYPE varchar(64)")
    op.execute("""
        CREATE TABLE identity.context_signing_keys (
            key_id smallint CONSTRAINT pk_context_signing_keys PRIMARY KEY,
            hmac_secret bytea NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            rotated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_context_signing_keys_positive_id CHECK (key_id > 0),
            CONSTRAINT ck_context_signing_keys_key_size CHECK (octet_length(hmac_secret) = 32)
        )
    """)
    op.execute("REVOKE ALL ON identity.context_signing_keys FROM PUBLIC")
    op.execute("ALTER TABLE identity.context_signing_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY ctx_keys_id_broker_select ON identity.context_signing_keys
        FOR SELECT TO taqamind_identity_broker USING (true)
    """)
    op.execute("GRANT SELECT ON identity.context_signing_keys TO taqamind_identity_broker")
    # Scoped CREATE lasts only for function construction in this transaction.
    op.execute("GRANT USAGE, CREATE ON SCHEMA identity TO taqamind_identity_broker")
    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    op.execute("""
        CREATE FUNCTION identity.context_mac_valid() RETURNS boolean
        LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = ''
        AS $verify$
        DECLARE
            payload text := nullif(pg_catalog.current_setting('app.ctx_payload', true), '');
            mac text := nullif(pg_catalog.current_setting('app.ctx_mac', true), '');
            parts text[];
            key_number smallint;
        BEGIN
            IF payload IS NULL OR mac IS NULL OR pg_catalog.octet_length(payload) > 255
               OR pg_catalog.octet_length(mac) <> 64 OR mac !~ '^[0-9a-f]{64}$' THEN
                RETURN false;
            END IF;
            parts := pg_catalog.string_to_array(payload, '|');
            IF pg_catalog.cardinality(parts) <> 7 OR parts[1] <> 'v1'
               OR parts[5] <> pg_catalog.pg_backend_pid()::text
               OR parts[6] <> pg_catalog.to_char(
                    pg_catalog.transaction_timestamp() AT TIME ZONE 'UTC',
                    'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') THEN
                RETURN false;
            END IF;
            -- The accepted binder uses the canonical PostgreSQL UUID representation.
            IF parts[2] <> (parts[2]::uuid)::text OR parts[3] <> (parts[3]::uuid)::text
               OR parts[4] <> (parts[4]::uuid)::text THEN
                RETURN false;
            END IF;
            key_number := parts[7]::smallint;
            IF key_number::text <> parts[7] OR key_number <= 0 THEN
                RETURN false;
            END IF;
            RETURN EXISTS (
                SELECT 1 FROM identity.context_signing_keys AS k
                WHERE k.key_id = key_number AND k.is_active
                  AND pg_catalog.encode(extensions.hmac(pg_catalog.convert_to(payload, 'UTF8'),
                                         k.hmac_secret, 'sha256'), 'hex') = mac
            );
        EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN
            RETURN false;
        END;
        $verify$
    """)
    op.execute("REVOKE ALL ON FUNCTION identity.context_mac_valid() FROM PUBLIC")
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA identity FROM taqamind_identity_broker")


def downgrade() -> None:
    # The owner is subject to FORCE RLS. Lock out writes, inspect all rows under
    # the owner, and rely on transactional DDL to restore FORCE on any refusal.
    op.execute("LOCK TABLE identity.context_signing_keys IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $guard$ BEGIN
            IF EXISTS (SELECT 1 FROM identity.context_signing_keys) THEN
                RAISE EXCEPTION 'Downgrade refused: signing keys exist' USING ERRCODE = '55000';
            END IF;
        END $guard$
    """)
    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    op.execute("DROP FUNCTION identity.context_mac_valid() RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("DROP TABLE identity.context_signing_keys RESTRICT")
    for schema in reversed(SCHEMAS):
        op.execute(f"DROP SCHEMA {schema} RESTRICT")
