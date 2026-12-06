"""Append-only hash-chained security audit and legal hold persistence."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import AuditChainVerification, AuditEventReceipt
from taqamind.core.persistence.security import raise_mapped_db_error

_FORBIDDEN_METADATA_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "raw_password",
        "token",
        "raw_token",
        "session_token",
        "session_token_hash",
        "secret",
        "hmac_secret",
        "hmac",
        "signing_key",
        "api_key",
        "private_key",
        "ctx_mac",
        "mfa_secret",
        "authorization",
    }
)


def redact_audit_metadata(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Recursively redact sensitive keys before writing metadata_redacted_jsonb."""
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError("Audit metadata must be a dictionary.")

    def _scrub(value: Any) -> Any:
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for key, inner in value.items():
                k_lower = str(key).strip().lower()
                if k_lower in _FORBIDDEN_METADATA_KEYS or any(
                    tok in k_lower for tok in ("password", "secret", "token", "hmac")
                ):
                    cleaned[str(key)] = "[REDACTED]"
                else:
                    cleaned[str(key)] = _scrub(inner)
            return cleaned
        if isinstance(value, list):
            return [_scrub(item) for item in value]
        return value

    return _scrub(payload)


class AuditRepository:
    """Role-separated hash-chained security audit writer, verifier, and hold repository."""

    @staticmethod
    def append_event(
        conn: Connection,
        *,
        chain_scope: str,
        actor_role: str,
        event_category: str,
        action_code: str,
        outcome: str,
        organization_id: UUID | None = None,
        actor_user_id: UUID | None = None,
        target_schema: str | None = None,
        target_table: str | None = None,
        target_id: str | None = None,
        request_id: UUID | None = None,
        ip_hash: bytes | None = None,
        metadata: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> AuditEventReceipt:
        redacted = redact_audit_metadata(metadata)
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT audit_event_id, chain_seq, event_sha256, occurred_at
                        FROM audit.append_security_audit_event(
                            :scope, :oid, :uid, :arole, :cat, :acode,
                            :tsch, :ttbl, :tid, :outcome, :req_id, :ip_hash,
                            CAST(:meta AS jsonb), :occ_at
                        )
                        """
                    ),
                    {
                        "scope": chain_scope,
                        "oid": organization_id,
                        "uid": actor_user_id,
                        "arole": actor_role,
                        "cat": event_category,
                        "acode": action_code,
                        "tsch": target_schema,
                        "ttbl": target_table,
                        "tid": target_id,
                        "outcome": outcome,
                        "req_id": request_id,
                        "ip_hash": ip_hash,
                        "meta": json.dumps(redacted, sort_keys=True),
                        "occ_at": occurred_at,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "append_security_audit_event")
        return AuditEventReceipt.model_validate(dict(row))

    @staticmethod
    def verify_chain(conn: Connection, *, chain_scope: str) -> AuditChainVerification:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT verified, event_count, first_broken_seq, chain_tip_sha256
                        FROM audit.verify_audit_chain(:scope)
                        """
                    ),
                    {"scope": chain_scope},
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "verify_audit_chain")
        return AuditChainVerification.model_validate(dict(row))

    @staticmethod
    def record_export_checkpoint(
        conn: Connection,
        *,
        partition_name: str,
        chain_scope: str,
        external_worm_uri: str,
    ) -> int:
        try:
            return int(
                conn.execute(
                    text("SELECT audit.record_audit_export_checkpoint(:part, :scope, :uri)"),
                    {"part": partition_name, "scope": chain_scope, "uri": external_worm_uri},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "record_audit_export_checkpoint")

    @staticmethod
    def list_org_audit_events(
        conn: Connection,
        *,
        organization_id: UUID,
        after_occurred_at: datetime | None = None,
        after_audit_event_id: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if limit <= 0 or limit > 100:
            raise ValueError("Audit page limit must be between 1 and 100.")
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT audit_event_id, occurred_at, chain_scope, chain_seq,
                               actor_user_id, actor_role, event_category, action_code,
                               target_schema, target_table, target_id, outcome,
                               metadata_redacted_jsonb, event_sha256
                        FROM audit.security_audit_events
                        WHERE organization_id = :oid
                          AND (
                              CAST(:cur_ts AS timestamptz) IS NULL
                              OR (occurred_at, audit_event_id)
                                 < (CAST(:cur_ts AS timestamptz), CAST(:cur_eid AS bigint))
                          )
                        ORDER BY occurred_at DESC, audit_event_id DESC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "cur_ts": after_occurred_at,
                        "cur_eid": after_audit_event_id,
                        "lim": limit,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_org_audit_events")
        return [dict(r) for r in rows]

    @staticmethod
    def place_legal_hold(
        conn: Connection, *, scope_type: str, scope_id: str, reason_code: str
    ) -> UUID:
        try:
            return conn.execute(
                text("SELECT audit.place_legal_hold(:stype, :sid, :reason)"),
                {"stype": scope_type, "sid": scope_id, "reason": reason_code},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "place_legal_hold")

    @staticmethod
    def release_legal_hold(conn: Connection, *, legal_hold_id: UUID) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT audit.release_legal_hold(:lhid)"),
                    {"lhid": legal_hold_id},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "release_legal_hold")
