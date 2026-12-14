"""Bounded HTTP projections over approved, RLS-protected PostgreSQL relations."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.backend import bakery_profile as bp
from taqamind.backend.contracts import (
    Dataset,
    DatasetRevision,
    Factory,
    Organization,
    Page,
    ReadinessResult,
)
from taqamind.backend.services import BackendError, Call, Operation
from taqamind.core.persistence.industrial_repository import IndustrialDataRepository
from taqamind.core.persistence.models import validate_page_limit
from taqamind.core.persistence.security import raise_mapped_db_error
from taqamind.core.persistence.tenancy_repository import TenancyRepository


def uuid_cursor(cursor: str | None) -> UUID | None:
    if cursor is None:
        return None
    try:
        return UUID(cursor)
    except ValueError:
        raise BackendError(422) from None


def _dataset_cursor(cursor: str | None) -> tuple[datetime | None, UUID | None]:
    if cursor is None:
        return None, None
    time, _, identifier = cursor.partition("|")
    try:
        timestamp = datetime.fromisoformat(time)
        if timestamp.utcoffset() is None:
            raise ValueError
        return timestamp, UUID(identifier)
    except ValueError:
        raise BackendError(422) from None


def read_dataset(conn: Connection, organization: UUID, factory: UUID, call: Call) -> object:
    if call.operation is Operation.READINESS:
        assert call.resource_id is not None
        row = IndustrialDataRepository.get_latest_readiness(
            conn, organization_id=organization, factory_id=factory, revision_id=call.resource_id
        )
        if row is None:
            raise BackendError(404)
        state = {
            "ready": "ready",
            "ready_with_warnings": "limited",
            "blocked": "blocked",
        }.get(row.readiness_status)
        if state is None:
            raise BackendError(503)
        return ReadinessResult(
            revision_id=row.revision_id,
            assessed_revision_id=row.revision_id,
            engine_status=state,
            mode="production",
        )
    if call.operation is Operation.LIST_REVISIONS:
        return _read_revisions(conn, organization, factory, call)

    timestamp, cursor_id = _dataset_cursor(call.cursor)
    rows = (
        conn.execute(
            text("""
        WITH page AS MATERIALIZED (
            SELECT dataset_id, organization_id, factory_id, task_id, process_code,
                   created_at, purpose
            FROM industrial.datasets
            WHERE organization_id = :oid AND factory_id = :fid
              AND (CAST(:id AS uuid) IS NULL OR dataset_id = CAST(:id AS uuid))
              AND (CAST(:after_time AS timestamptz) IS NULL OR (created_at, dataset_id) <
                   (CAST(:after_time AS timestamptz), CAST(:after_id AS uuid)))
            ORDER BY created_at DESC, dataset_id DESC LIMIT :limit
        )
        SELECT page.purpose, page.dataset_id, page.process_code, page.task_id, page.created_at,
               r.revision_id,
               u.sanitized_filename, r.feature_identities_jsonb, r.is_synthetic_reference
        FROM page
        LEFT JOIN LATERAL (
            SELECT revision_id, upload_id, feature_identities_jsonb, is_synthetic_reference
            FROM industrial.dataset_revisions
            WHERE organization_id = page.organization_id AND factory_id = page.factory_id
              AND dataset_id = page.dataset_id
            ORDER BY revision_number DESC LIMIT 1
        ) r ON TRUE
        LEFT JOIN industrial.upload_records u ON u.organization_id = page.organization_id
            AND u.factory_id = page.factory_id AND u.upload_id = r.upload_id
        ORDER BY page.created_at DESC, page.dataset_id DESC
        """),
            {
                "oid": organization,
                "fid": factory,
                "id": call.resource_id,
                "after_time": timestamp,
                "after_id": cursor_id,
                "limit": 1 if call.resource_id else call.limit + 1,
            },
        )
        .mappings()
        .all()
    )
    from .bakery_preview import reopened
    from .factory_mapping_memory import recall

    items = tuple(
        reopened(
            Dataset(
                dataset_id=row["dataset_id"],
                latest_revision_id=row["revision_id"],
                process_code=row["process_code"],
                filename=row["sanitized_filename"],
                source_columns=tuple(
                    c
                    for c in row["feature_identities_jsonb"]
                    if isinstance(c, str) and 0 < len(c) <= 160
                ),
                synthetic_reference=row["is_synthetic_reference"],
                task_id=row["task_id"],
                mode="production",
            ),
            row["purpose"],
        )
        for row in rows[: call.limit]
        if row["revision_id"] and row["sanitized_filename"]
    )
    items = recall(conn, organization, factory, items)
    if call.operation is Operation.DATASET:
        if not items:
            raise BackendError(404)
        return items[0]
    cursor = None
    if len(rows) > call.limit:
        last = rows[call.limit - 1]
        cursor = f"{last['created_at'].isoformat()}|{last['dataset_id']}"
    return Page[Dataset](items=items, next_cursor=cursor)


def _read_revisions(
    conn: Connection, organization: UUID, factory: UUID, call: Call
) -> Page[DatasetRevision]:
    before = None
    if call.cursor is not None:
        try:
            before = int(call.cursor)
            if not 1 <= before <= 2_147_483_647:
                raise ValueError
        except ValueError:
            raise BackendError(422) from None
    rows = (
        conn.execute(
            text("""
        SELECT revision_id, dataset_id, revision_number, canonical_content_sha256, created_at
        FROM industrial.dataset_revisions
        WHERE organization_id = :oid AND factory_id = :fid AND dataset_id = :id
          AND (CAST(:before AS integer) IS NULL OR revision_number < CAST(:before AS integer))
        ORDER BY revision_number DESC LIMIT :limit
        """),
            {
                "oid": organization,
                "fid": factory,
                "id": call.resource_id,
                "before": before,
                "limit": call.limit + 1,
            },
        )
        .mappings()
        .all()
    )
    if not rows and before is None:
        raise BackendError(404)
    return Page[DatasetRevision](
        items=tuple(
            DatasetRevision(
                revision_id=row["revision_id"],
                dataset_id=row["dataset_id"],
                content_sha256=row["canonical_content_sha256"],
                created_at=row["created_at"],
                mode="production",
            )
            for row in rows[: call.limit]
        ),
        next_cursor=str(rows[call.limit - 1]["revision_number"])
        if len(rows) > call.limit
        else None,
    )


def list_organizations(conn: Connection, organization: UUID, call: Call) -> Page[Organization]:
    if call.cursor is not None:
        raise BackendError(422)
    row = (
        conn.execute(
            text("""SELECT organization_id, display_name FROM identity.organizations
                WHERE organization_id = :id"""),
            {"id": organization},
        )
        .mappings()
        .one_or_none()
    )
    items = (
        ()
        if row is None
        else (
            Organization(
                organization_id=organization,
                name=row["display_name"],
                mode="production",
            ),
        )
    )
    return Page[Organization](items=items, next_cursor=None)


# Select the bounded RLS-visible page before evaluating preparation privileges.
# Both decisions now use the same statement snapshot, even during revocation.
_LAB_FACTORIES = text("""
    WITH visible AS MATERIALIZED (
        SELECT factory_id, organization_id, display_name, sector_code
        FROM identity.factories
        WHERE organization_id = :organization AND status = 'active'
          AND (CAST(:after AS uuid) IS NULL OR factory_id > CAST(:after AS uuid))
        ORDER BY factory_id
        LIMIT :limit
    )
    SELECT factory_id, organization_id, display_name, sector_code,
           identity.has_factory_capability(organization_id, factory_id, 'dataset:create')
           AND identity.has_factory_capability(organization_id, factory_id, 'dataset:update')
           AS can_prepare
    FROM visible ORDER BY factory_id
""")


def list_factories(conn: Connection, organization: UUID, call: Call) -> Page[Factory]:
    after = uuid_cursor(call.cursor)
    lab = bp.lab()
    if lab:
        try:
            rows = conn.execute(
                _LAB_FACTORIES,
                {"organization": organization, "after": after, "limit": validate_page_limit(call.limit)},
            ).all()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_factories")
    else:
        rows = TenancyRepository.list_factories(
            conn, organization_id=organization, after_factory_id=after, limit=call.limit
        )
    items = tuple(
        Factory(
            can_prepare=lab and row.can_prepare is True,
            factory_id=row.factory_id,
            organization_id=organization,
            name=row.display_name,
            sector=row.sector_code,
            mode="production",
        )
        for row in rows
    )
    next_cursor = str(items[-1].factory_id) if len(items) == call.limit else None
    return Page[Factory](items=items, next_cursor=next_cursor)
