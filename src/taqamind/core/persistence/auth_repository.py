"""Authentication persistence and signing-key lifecycle repositories."""

from __future__ import annotations

from datetime import datetime
from functools import cached_property
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.config import DatabaseRole
from taqamind.core.persistence.database import Database
from taqamind.core.persistence.models import (
    AuthSessionRecord,
    AuthTokenRecord,
    IssuedAuthToken,
    IssuedSession,
    UserAccountRecord,
)
from taqamind.core.persistence.security import (
    Argon2PasswordHasher,
    SessionTokenService,
    raise_mapped_db_error,
)


class AuthPersistenceRepository:
    """Authentication & credential persistence executed under the dedicated taqamind_auth role."""

    def __init__(self, hasher: Argon2PasswordHasher | None = None) -> None:
        self._hasher = hasher or Argon2PasswordHasher()

    @cached_property
    def _dummy_password_hash(self) -> str:
        # Use the same configured KDF for account-independent negative verification.
        return self._hasher.hash_password(SessionTokenService.generate_token())

    def authenticate_and_create_session(
        self,
        database: Database,
        *,
        email: str,
        raw_password: str,
        organization_id: UUID,
        expires_at: datetime,
    ) -> IssuedSession | None:
        """Execute the password-only sign-in flow with short database transactions.

        MFA-enforced accounts fail closed until the application supplies an authorized
        step-up flow. Return the same absence for an invalid account or password.
        """
        if database.config.role is not DatabaseRole.AUTH:
            raise ValueError("Interactive login requires the configured authentication role.")
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise ValueError("Session expiry must be timezone-aware.")
        if not isinstance(raw_password, str) or not raw_password or len(raw_password) > 1024:
            return None
        # Warm the dummy KDF outside any checkout, independent of account existence.
        dummy_hash = self._dummy_password_hash
        try:
            with database.read_transaction() as conn:
                credential = (
                    conn.execute(
                        text(
                            """SELECT u.user_id, c.password_hash
                           FROM identity.users u
                           JOIN identity.user_credentials c USING (user_id)
                           WHERE u.email_normalized = :email"""
                        ),
                        {"email": email.strip().lower()},
                    )
                    .mappings()
                    .one_or_none()
                )

            # The read transaction and its pool checkout have both ended.
            observed = credential["password_hash"] if credential is not None else dummy_hash
            valid = self._hasher.verify_password(observed, raw_password)
            user_id = credential["user_id"] if credential is not None else None
            if credential is None or not valid:
                with database.transaction() as conn:
                    conn.execute(
                        text(
                            """UPDATE identity.user_credentials c
                               SET failed_login_count = c.failed_login_count + 1,
                                   updated_at = pg_catalog.clock_timestamp()
                               FROM identity.users u
                               WHERE c.user_id = :uid AND u.user_id = c.user_id
                                 AND u.account_status = 'active' AND u.deleted_at IS NULL
                                 AND c.password_hash = :observed
                                 AND c.failed_login_count < 2147483647"""
                        ),
                        {"uid": user_id, "observed": observed},
                    )
                return None

            raw_token = SessionTokenService.generate_token()
            with database.transaction() as conn:
                # A separate READ COMMITTED statement takes a new snapshot after waiting.
                conn.execute(
                    text(
                        """SELECT pg_catalog.pg_advisory_xact_lock_shared(
                               pg_catalog.hashtextextended(
                                   'taqamind.authz_epoch:' || CAST(:organization AS text), 0
                               )
                           )"""
                    ),
                    {"organization": organization_id},
                )
                row = (
                    conn.execute(
                        text(
                            """WITH current_credential AS MATERIALIZED (
                               SELECT c.user_id, c.failed_login_count
                               FROM identity.user_credentials c
                               JOIN identity.users u USING (user_id)
                               JOIN identity.organization_memberships m USING (user_id)
                               JOIN identity.organizations o USING (organization_id)
                               WHERE c.user_id = :uid AND c.password_hash = :observed
                                 AND u.account_status = 'active' AND u.deleted_at IS NULL
                                 AND NOT u.mfa_enforced AND o.status = 'active'
                                 AND m.organization_id = :org AND m.membership_status = 'active'
                                 AND m.revoked_at IS NULL
                                 AND :expiry > pg_catalog.clock_timestamp()
                               FOR UPDATE OF c FOR SHARE OF u
                           ), reset AS (
                               UPDATE identity.user_credentials c
                               SET failed_login_count = 0, updated_at = pg_catalog.clock_timestamp()
                               FROM current_credential cc
                               WHERE c.user_id = cc.user_id AND cc.failed_login_count <> 0
                           )
                           INSERT INTO identity.auth_sessions(
                               user_id, active_organization_id, session_token_hash, expires_at
                           )
                           SELECT user_id, :org, :token_hash, :expiry
                           FROM current_credential
                           WHERE :expiry > pg_catalog.clock_timestamp()
                           RETURNING session_id, user_id, active_organization_id,
                                     created_at, last_seen_at, expires_at, revoked_at"""
                        ),
                        {
                            "uid": user_id,
                            "observed": observed,
                            "org": organization_id,
                            "token_hash": SessionTokenService.hash_token(raw_token),
                            "expiry": expires_at,
                        },
                    )
                    .mappings()
                    .one_or_none()
                )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "authenticate_and_create_session")
        if row is None:
            return None
        return IssuedSession(
            session=AuthSessionRecord.model_validate(dict(row)), raw_token=raw_token
        )

    def create_user_with_password(
        self,
        conn: Connection,
        *,
        email: str,
        display_name: str,
        raw_password: str,
        account_status: str = "active",
        mfa_enforced: bool = False,
    ) -> UserAccountRecord:
        """Create global user identity and Argon2id password credential atomically."""
        normalized_email = email.strip().lower()
        password_hash = self._hasher.hash_password(raw_password)
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO identity.users (
                            email_normalized, display_name, account_status, mfa_enforced
                        ) VALUES (:email, :display_name, :status, :mfa)
                        RETURNING user_id, email_normalized, display_name,
                                  account_status, mfa_enforced, created_at, deleted_at
                        """
                    ),
                    {
                        "email": normalized_email,
                        "display_name": display_name.strip(),
                        "status": account_status,
                        "mfa": mfa_enforced,
                    },
                )
                .mappings()
                .one()
            )
            conn.execute(
                text(
                    """
                    INSERT INTO identity.user_credentials (
                        user_id, password_hash, password_algo_version
                    ) VALUES (:uid, :pw_hash, 1)
                    """
                ),
                {"uid": row["user_id"], "pw_hash": password_hash},
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_user_with_password")
        return UserAccountRecord.model_validate(dict(row))

    def verify_user_password(
        self,
        conn: Connection,
        *,
        email: str,
        raw_password: str,
    ) -> UserAccountRecord | None:
        """Verify Argon2id password and maintain failed login counter without returning hash."""
        normalized_email = email.strip().lower()
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT u.user_id, u.email_normalized, u.display_name,
                               u.account_status, u.mfa_enforced, u.created_at, u.deleted_at,
                               c.password_hash
                        FROM identity.users AS u
                        JOIN identity.user_credentials AS c ON c.user_id = u.user_id
                        WHERE u.email_normalized = :email
                        """
                    ),
                    {"email": normalized_email},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "verify_user_password")
        if row is None or row["account_status"] != "active" or row["deleted_at"] is not None:
            return None
        if not self._hasher.verify_password(row["password_hash"], raw_password):
            conn.execute(
                text(
                    """
                    UPDATE identity.user_credentials
                    SET failed_login_count = failed_login_count + 1, updated_at = now()
                    WHERE user_id = :uid
                    """
                ),
                {"uid": row["user_id"]},
            )
            return None
        conn.execute(
            text(
                """
                UPDATE identity.user_credentials
                SET failed_login_count = 0, updated_at = now()
                WHERE user_id = :uid AND failed_login_count <> 0
                """
            ),
            {"uid": row["user_id"]},
        )
        return UserAccountRecord(
            user_id=row["user_id"],
            email_normalized=row["email_normalized"],
            display_name=row["display_name"],
            account_status=row["account_status"],
            mfa_enforced=row["mfa_enforced"],
            created_at=row["created_at"],
            deleted_at=row["deleted_at"],
        )

    def create_session(
        self,
        conn: Connection,
        *,
        user_id: UUID,
        organization_id: UUID,
        expires_at: datetime,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> IssuedSession:
        """Mint a high-entropy token and store only its 32-byte SHA-256 digest."""
        raw_token = SessionTokenService.generate_token()
        token_hash = SessionTokenService.hash_token(raw_token)
        ip_hash = SessionTokenService.hash_optional_metadata(ip_address)
        ua_hash = SessionTokenService.hash_optional_metadata(user_agent)
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO identity.auth_sessions (
                            user_id, active_organization_id, session_token_hash,
                            ip_hash, user_agent_hash, expires_at
                        ) VALUES (:uid, :oid, :thash, :ip_hash, :ua_hash, :expires_at)
                        RETURNING session_id, user_id, active_organization_id,
                                  created_at, last_seen_at, expires_at, revoked_at
                        """
                    ),
                    {
                        "uid": user_id,
                        "oid": organization_id,
                        "thash": token_hash,
                        "ip_hash": ip_hash,
                        "ua_hash": ua_hash,
                        "expires_at": expires_at,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_session")
        return IssuedSession(
            session=AuthSessionRecord.model_validate(dict(row)), raw_token=raw_token
        )

    def revoke_session(self, conn: Connection, *, session_id: UUID) -> bool:
        """Revoke an active session immediately."""
        try:
            row = conn.execute(
                text(
                    """
                    UPDATE identity.auth_sessions
                    SET revoked_at = clock_timestamp()
                    WHERE session_id = :sid AND revoked_at IS NULL
                    RETURNING session_id
                    """
                ),
                {"sid": session_id},
            ).one_or_none()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "revoke_session")
        return row is not None

    def revoke_user_sessions(
        self,
        conn: Connection,
        *,
        user_id: UUID,
        organization_id: UUID | None = None,
    ) -> int:
        """Revoke all active sessions for a user (optionally scoped to one org)."""
        try:
            res = conn.execute(
                text(
                    """
                    UPDATE identity.auth_sessions
                    SET revoked_at = clock_timestamp()
                    WHERE user_id = :uid
                      AND revoked_at IS NULL
                      AND (
                          CAST(:oid AS uuid) IS NULL
                          OR active_organization_id = CAST(:oid AS uuid)
                      )
                    """
                ),
                {"uid": user_id, "oid": organization_id},
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "revoke_user_sessions")
        return int(res.rowcount or 0)

    def bootstrap_organization(
        self,
        conn: Connection,
        *,
        slug: str,
        display_name: str,
        kms_key_alias: str,
        initial_admin_user_id: UUID,
    ) -> tuple[UUID, UUID, UUID]:
        """Onboard an organization with protected system roles and initial org_admin."""
        try:
            row = conn.execute(
                text(
                    """
                    SELECT organization_id, org_admin_role_id, admin_membership_id
                    FROM identity.bootstrap_organization(:slug, :name, :kms, :admin_uid)
                    """
                ),
                {
                    "slug": slug,
                    "name": display_name,
                    "kms": kms_key_alias,
                    "admin_uid": initial_admin_user_id,
                },
            ).one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "bootstrap_organization")
        return (row[0], row[1], row[2])

    def issue_auth_token(
        self,
        conn: Connection,
        *,
        user_id: UUID,
        token_purpose: str,
        expires_at: datetime,
        organization_id: UUID | None = None,
        token_family_id: UUID | None = None,
    ) -> IssuedAuthToken:
        """Issue an opaque SHA-256-hashed token (refresh, api_key, reset, invite, verify)."""
        raw_token = SessionTokenService.generate_token()
        token_hash = SessionTokenService.hash_token(raw_token)
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO identity.auth_tokens (
                            user_id, organization_id, token_purpose, token_hash,
                            token_family_id, expires_at
                        ) VALUES (:uid, :oid, :purpose, :thash, :fid, :exp)
                        RETURNING token_id, user_id, organization_id, token_purpose,
                                  token_family_id, expires_at, consumed_at, revoked_at, created_at
                        """
                    ),
                    {
                        "uid": user_id,
                        "oid": organization_id,
                        "purpose": token_purpose,
                        "thash": token_hash,
                        "fid": token_family_id,
                        "exp": expires_at,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "issue_auth_token")
        return IssuedAuthToken(token=AuthTokenRecord.model_validate(dict(row)), raw_token=raw_token)

    def consume_auth_token(
        self,
        conn: Connection,
        *,
        raw_token: str,
        expected_purpose: str,
    ) -> AuthTokenRecord | None:
        """Atomically consume a single-use token if unrevoked, unconsumed, and unexpired."""
        token_hash = SessionTokenService.hash_token(raw_token)
        try:
            row = (
                conn.execute(
                    text(
                        """
                        UPDATE identity.auth_tokens
                        SET consumed_at = clock_timestamp()
                        WHERE token_hash = :thash
                          AND token_purpose = :purpose
                          AND revoked_at IS NULL
                          AND consumed_at IS NULL
                          AND expires_at > clock_timestamp()
                        RETURNING token_id, user_id, organization_id, token_purpose,
                                  token_family_id, expires_at, consumed_at, revoked_at, created_at
                        """
                    ),
                    {"thash": token_hash, "purpose": expected_purpose},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "consume_auth_token")
        return None if row is None else AuthTokenRecord.model_validate(dict(row))


class SigningKeyLifecycleManager:
    """Privileged context signing-key lifecycle manager (migrator/maintenance only)."""

    @staticmethod
    def initialize_key(conn: Connection) -> int:
        try:
            key_id = conn.execute(
                text("SELECT identity.initialize_context_signing_key()")
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "initialize_context_signing_key")
        return int(key_id)

    @staticmethod
    def rotate_key(conn: Connection, *, deactivate_previous: bool = False) -> int:
        try:
            key_id = conn.execute(
                text("SELECT identity.rotate_context_signing_key(:deact)"),
                {"deact": deactivate_previous},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "rotate_context_signing_key")
        return int(key_id)

    @staticmethod
    def deactivate_key(conn: Connection, *, key_id: int) -> bool:
        try:
            changed = conn.execute(
                text("SELECT identity.deactivate_context_signing_key(CAST(:kid AS smallint))"),
                {"kid": key_id},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "deactivate_context_signing_key")
        return bool(changed)
