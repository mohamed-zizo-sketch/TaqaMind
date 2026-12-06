"""Session context binding, tenancy/RBAC, and scientific catalog reconciliation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.exceptions import DatabaseAuthorizationError
from taqamind.core.persistence.models import (
    FactoryRecord,
    OrganizationRosterMember,
    SessionContextClaims,
)
from taqamind.core.persistence.security import SessionTokenService, raise_mapped_db_error
from taqamind.domains.food_beverage.domain import build_food_beverage_domain
from taqamind.domains.iron_manufacturing.domain import build_iron_manufacturing_domain
from taqamind.domains.textile.domain import build_textile_domain_contract


def _clamp_limit(limit: int) -> int:
    if limit <= 0 or limit > 100:
        raise ValueError("Pagination limit must be between 1 and 100.")
    return limit


def _canonical_sha256(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class ScientificProcessSpec:
    sector_code: str
    process_code: str
    contract_version: str
    display_name: str
    contract_sha256: str


@dataclass(frozen=True, slots=True)
class ScientificTaskSpec:
    sector_code: str
    process_code: str
    task_id: str
    platform_module: str
    task_type: str
    contract_version: str
    contract_sha256: str


class SessionContextBinder:
    """Bind HMAC-verified session context for the current transaction (READ ONLY safe)."""

    @staticmethod
    def bind_verified_session(conn: Connection, *, raw_session_token: str) -> SessionContextClaims:
        token_hash = SessionTokenService.hash_token(raw_session_token)
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT session_id, user_id, active_organization_id, role_code
                        FROM identity.bind_verified_session_context(:thash)
                        """
                    ),
                    {"thash": token_hash},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "bind_verified_session_context")
        if row is None:
            raise DatabaseAuthorizationError(
                "Invalid, expired, or revoked session context.", sqlstate="42501"
            )
        return SessionContextClaims.model_validate(dict(row))

    @staticmethod
    def touch_session_activity(conn: Connection, *, min_interval_seconds: int = 60) -> bool:
        try:
            touched = conn.execute(
                text("SELECT identity.touch_session_activity(:secs)"),
                {"secs": max(1, min_interval_seconds)},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "touch_session_activity")
        return bool(touched)


class TenancyRepository:
    """Organization, factory, role, capability, and membership persistence."""

    @staticmethod
    def create_factory(
        conn: Connection,
        *,
        organization_id: UUID,
        sector_code: str,
        factory_code: str,
        display_name: str,
        timezone: str = "UTC",
    ) -> FactoryRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO identity.factories (
                            organization_id, sector_code, factory_code, display_name, timezone
                        ) VALUES (:oid, :sector, :fcode, :name, :tz)
                        RETURNING factory_id, organization_id, sector_code, factory_code,
                                  display_name, timezone, status, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "sector": sector_code,
                        "fcode": factory_code,
                        "name": display_name.strip(),
                        "tz": timezone,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_factory")
        return FactoryRecord.model_validate(dict(row))

    @staticmethod
    def list_factories(
        conn: Connection,
        *,
        organization_id: UUID,
        status: str | None = "active",
        after_factory_id: UUID | None = None,
        limit: int = 50,
    ) -> list[FactoryRecord]:
        page_limit = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT factory_id, organization_id, sector_code, factory_code,
                               display_name, timezone, status, created_at
                        FROM identity.factories
                        WHERE organization_id = :oid
                          AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
                          AND (
                              CAST(:cursor_id AS uuid) IS NULL
                              OR factory_id > CAST(:cursor_id AS uuid)
                          )
                        ORDER BY factory_id ASC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "status": status,
                        "cursor_id": after_factory_id,
                        "lim": page_limit,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_factories")
        return [FactoryRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def enable_factory_process(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
    ) -> None:
        try:
            conn.execute(
                text(
                    """
                    INSERT INTO identity.factory_enabled_processes (
                        organization_id, factory_id, sector_code, process_code, status
                    ) VALUES (:oid, :fid, :sector, :proc, 'enabled')
                    """
                ),
                {
                    "oid": organization_id,
                    "fid": factory_id,
                    "sector": sector_code,
                    "proc": process_code,
                },
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "enable_factory_process")

    @staticmethod
    def get_role_id(conn: Connection, *, organization_id: UUID, role_code: str) -> UUID | None:
        try:
            return conn.execute(
                text(
                    """
                    SELECT role_id FROM identity.roles
                    WHERE organization_id = :oid AND role_code = :code
                    """
                ),
                {"oid": organization_id, "code": role_code},
            ).scalar_one_or_none()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_role_id")

    @staticmethod
    def create_custom_role(
        conn: Connection,
        *,
        role_code: str,
        display_name: str,
        permissions: list[str],
    ) -> UUID:
        try:
            return conn.execute(
                text("SELECT identity.create_org_custom_role(:code, :name, :perms)"),
                {"code": role_code, "name": display_name, "perms": permissions},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_org_custom_role")

    @staticmethod
    def update_custom_role_permissions(
        conn: Connection, *, role_id: UUID, permissions: list[str]
    ) -> None:
        try:
            conn.execute(
                text("SELECT identity.update_org_custom_role_permissions(:rid, :perms)"),
                {"rid": role_id, "perms": permissions},
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "update_org_custom_role_permissions")

    @staticmethod
    def assign_membership(conn: Connection, *, user_id: UUID, role_id: UUID) -> UUID:
        try:
            return conn.execute(
                text("SELECT identity.assign_org_membership(:uid, :rid)"),
                {"uid": user_id, "rid": role_id},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "assign_org_membership")

    @staticmethod
    def revoke_or_demote_membership(
        conn: Connection,
        *,
        target_user_id: UUID,
        new_status: str,
        new_role_id: UUID | None = None,
    ) -> None:
        try:
            conn.execute(
                text("SELECT identity.revoke_or_demote_org_membership(:uid, :status, :rid)"),
                {"uid": target_user_id, "status": new_status, "rid": new_role_id},
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "revoke_or_demote_org_membership")

    @staticmethod
    def grant_factory_access(
        conn: Connection, *, membership_id: UUID, factory_id: UUID, access_level: str
    ) -> None:
        try:
            conn.execute(
                text("SELECT identity.grant_factory_access(:mid, :fid, :level)"),
                {"mid": membership_id, "fid": factory_id, "level": access_level},
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "grant_factory_access")

    @staticmethod
    def revoke_factory_access(conn: Connection, *, membership_id: UUID, factory_id: UUID) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT identity.revoke_factory_access(:mid, :fid)"),
                    {"mid": membership_id, "fid": factory_id},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "revoke_factory_access")

    @staticmethod
    def get_visible_users(conn: Connection) -> list[OrganizationRosterMember]:
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT user_id, email_normalized, display_name,
                               account_status, role_code, membership_status
                        FROM identity.get_org_visible_users()
                        """
                    )
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_org_visible_users")
        return [OrganizationRosterMember.model_validate(dict(r)) for r in rows]

    @staticmethod
    def update_own_display_name(conn: Connection, *, display_name: str) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT identity.update_own_profile(:name)"),
                    {"name": display_name},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "update_own_profile")

    @staticmethod
    def has_org_capability(
        conn: Connection, *, organization_id: UUID, capability_code: str
    ) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT identity.has_org_capability(:oid, :cap)"),
                    {"oid": organization_id, "cap": capability_code},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "has_org_capability")

    @staticmethod
    def has_factory_capability(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        capability_code: str,
    ) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT identity.has_factory_capability(:oid, :fid, :cap)"),
                    {"oid": organization_id, "fid": factory_id, "cap": capability_code},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "has_factory_capability")


class ScientificCatalogReconciler:
    """Reconcile stable sector/process/task identities directly from domain contracts."""

    @staticmethod
    def collect_authoritative_catalog() -> tuple[
        list[ScientificProcessSpec], list[ScientificTaskSpec]
    ]:
        processes: list[ScientificProcessSpec] = []
        tasks: list[ScientificTaskSpec] = []
        contracts = (
            build_textile_domain_contract(),
            build_iron_manufacturing_domain(),
            build_food_beverage_domain(),
        )
        for domain in contracts:
            for proc in domain.processes:
                proc_sha = _canonical_sha256(
                    {
                        "domain_id": domain.domain_id,
                        "process_id": proc.process_id,
                        "version": proc.version,
                        "display_name": proc.display_name,
                        "tasks": sorted(t.task_id for t in proc.tasks),
                    }
                )
                processes.append(
                    ScientificProcessSpec(
                        sector_code=domain.domain_id,
                        process_code=proc.process_id,
                        contract_version=proc.version,
                        display_name=proc.display_name,
                        contract_sha256=proc_sha,
                    )
                )
                for task in proc.tasks:
                    mod = str(getattr(task, "module", "waste_management"))
                    task_sha = _canonical_sha256(
                        {
                            "domain_id": domain.domain_id,
                            "process_id": proc.process_id,
                            "task_id": task.task_id,
                            "task_type": task.task_type.value,
                            "module": mod,
                            "version": task.version,
                        }
                    )
                    tasks.append(
                        ScientificTaskSpec(
                            sector_code=domain.domain_id,
                            process_code=proc.process_id,
                            task_id=task.task_id,
                            platform_module=mod,
                            task_type=task.task_type.value,
                            contract_version=task.version,
                            contract_sha256=task_sha,
                        )
                    )
        return processes, tasks

    @classmethod
    def sync_to_database(cls, conn: Connection) -> tuple[int, int]:
        """Upsert process & task identities using privileged migrator/owner connection."""
        processes, tasks = cls.collect_authoritative_catalog()
        try:
            for p in processes:
                conn.execute(
                    text(
                        """
                        INSERT INTO identity.scientific_catalog_processes (
                            sector_code, process_code, contract_version,
                            display_name, contract_sha256
                        ) VALUES (:sec, :proc, :ver, :name, :sha)
                        ON CONFLICT (sector_code, process_code) DO UPDATE
                        SET contract_version = EXCLUDED.contract_version,
                            display_name = EXCLUDED.display_name,
                            contract_sha256 = EXCLUDED.contract_sha256
                        """
                    ),
                    {
                        "sec": p.sector_code,
                        "proc": p.process_code,
                        "ver": p.contract_version,
                        "name": p.display_name,
                        "sha": p.contract_sha256,
                    },
                )
            for t in tasks:
                conn.execute(
                    text(
                        """
                        INSERT INTO identity.scientific_catalog_tasks (
                            sector_code, process_code, task_id, platform_module,
                            task_type, contract_version, contract_sha256
                        ) VALUES (:sec, :proc, :tid, :mod, :ttype, :ver, :sha)
                        ON CONFLICT (sector_code, process_code, task_id) DO UPDATE
                        SET platform_module = EXCLUDED.platform_module,
                            task_type = EXCLUDED.task_type,
                            contract_version = EXCLUDED.contract_version,
                            contract_sha256 = EXCLUDED.contract_sha256
                        """
                    ),
                    {
                        "sec": t.sector_code,
                        "proc": t.process_code,
                        "tid": t.task_id,
                        "mod": t.platform_module,
                        "ttype": t.task_type,
                        "ver": t.contract_version,
                        "sha": t.contract_sha256,
                    },
                )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "sync_scientific_catalog")
        return len(processes), len(tasks)
