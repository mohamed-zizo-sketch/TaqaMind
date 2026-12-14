"""Scoped external job identifiers and PostgreSQL-backed job controls."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import base64
import binascii
import hmac
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.contracts import JobResultLink, JobStatus
from taqamind.backend.services import BackendError, Call, Operation
from taqamind.core.persistence.operations_repository import OperationsRepository
from taqamind.core.persistence.scientific_worker_repository import (
    ScientificWorkerRepository,
    scientific_worker_payload,
)
from taqamind.domains.food_beverage.processes.bakery import TASK_ID


class JobReference:
    """Version 1 opaque UUIDs with bounded, deployment-managed key rotation."""

    def __init__(self, key: bytes, *, previous_keys: tuple[bytes, ...] = ()) -> None:
        keys = (key, *previous_keys)
        if len(keys) > 8 or len(set(keys)) != len(keys) or any(len(item) < 32 for item in keys):
            raise ValueError("Use one to eight distinct job reference keys of at least 32 bytes")
        self._keys = keys

    @classmethod
    def from_keyring_file(cls, path: str, *, request_key: bytes) -> JobReference:
        """Load an immutable deployment snapshot without putting secret values in errors."""
        try:
            with Path(path).open("rb") as stream:
                raw = stream.read(8193)
            if len(raw) > 8192:
                raise ValueError

            def unique_fields(pairs):
                fields = dict(pairs)
                if len(fields) != len(pairs):
                    raise ValueError
                return fields

            config = json.loads(raw, object_pairs_hook=unique_fields)
            if set(config) != {"active", "keys", "accept_legacy_request_key"}:
                raise ValueError
            active, keys = config["active"], config["keys"]
            legacy = config["accept_legacy_request_key"]
            if (
                not isinstance(active, str)
                or not isinstance(keys, dict)
                or not 1 <= len(keys) <= 8
                or not all(0 < len(version) <= 32 for version in keys)
                or type(legacy) is not bool
            ):
                raise ValueError
            decoded = {
                version: base64.b64decode(encoded, validate=True)
                for version, encoded in keys.items()
            }
            if "legacy_request" in decoded or request_key in decoded.values():
                raise ValueError
            if active == "legacy_request" and legacy:
                return cls(request_key, previous_keys=tuple(decoded.values()))
            key = decoded.pop(active)
            previous = (*decoded.values(), request_key) if legacy else tuple(decoded.values())
            return cls(key, previous_keys=previous)
        except (OSError, TypeError, ValueError, KeyError, binascii.Error):
            raise ValueError("Invalid job reference keyring configuration") from None

    def encode(self, job_id: int, organization: UUID, factory: UUID) -> UUID:
        if type(job_id) is not int or not 1 <= job_id <= 2**63 - 1:
            raise ValueError("Expected a positive PostgreSQL BIGINT job identifier")
        scope = organization.bytes + factory.bytes
        key = self._keys[0]
        pad = self._mac(key, b"job-mask", scope)[:8]
        masked = bytes(
            left ^ right for left, right in zip(job_id.to_bytes(8, "big"), pad, strict=True)
        )
        tag = self._mac(key, b"job-tag", scope + masked)[:8]
        return UUID(bytes=masked + tag)

    def decode(self, external: UUID, organization: UUID, factory: UUID) -> int:
        masked, tag = external.bytes[:8], external.bytes[8:]
        scope = organization.bytes + factory.bytes
        matches = [
            key
            for key in self._keys
            if hmac.compare_digest(self._mac(key, b"job-tag", scope + masked)[:8], tag)
        ]
        if len(matches) != 1:
            raise BackendError(404)
        pad = self._mac(matches[0], b"job-mask", scope)[:8]
        value = int.from_bytes(
            bytes(left ^ right for left, right in zip(masked, pad, strict=True)), "big"
        )
        if not 1 <= value <= 2**63 - 1:
            raise BackendError(404)
        return value

    @staticmethod
    def _mac(key: bytes, domain: bytes, data: bytes) -> bytes:
        return hmac.digest(key, b"taqamind:" + domain + b":v1\0" + data, "sha256")


def read_or_cancel(
    conn: Connection, organization: UUID, factory: UUID, call: Call, references: JobReference
) -> JobStatus:
    if call.resource_id is None:
        raise BackendError(404)
    job_id = references.decode(call.resource_id, organization, factory)
    if call.operation is Operation.CANCEL_JOB:
        # The authenticated broker verifies cancellation capability and canonical state.
        OperationsRepository.request_cancel_durable_job(conn, job_id=job_id)
    job = OperationsRepository.get_durable_job(conn, organization_id=organization, job_id=job_id)
    if job is None or job.factory_id != factory:
        raise BackendError(404)
    return project_status(conn, organization, factory, call.resource_id, job)


def project_status(conn: Connection, organization: UUID, factory: UUID, reference: UUID, job):
    results = ()
    if job.status == "succeeded":
        results = tuple(
            JobResultLink.model_validate(item.model_dump())
            for item in ScientificWorkerRepository.committed_results(
                conn, organization_id=organization, factory_id=factory, job_id=job.job_id
            )
        )
    return JobStatus(
        job_id=reference,
        state=job.status,
        result_id=results[0].result_id if len(results) == 1 else None,
        results=results,
        updated_at=job.updated_at,
    )


def submit_readiness(
    conn: Connection, organization: UUID, factory: UUID, call: Call, references: JobReference
) -> JobStatus:
    command = call.job
    if command is None or command.kind != "dataset_readiness" or command.task_id != TASK_ID:
        raise BackendError(503)
    if command.mapping_approval_id is None or call.idempotency_key is None:
        raise BackendError(422)
    row = (
        conn.execute(
            text("""
            SELECT d.sector_code,d.process_code,d.task_id,d.purpose,
                   r.is_synthetic_reference,r.parent_revision_id,
                   m.approval_id,m.approved_at,m.approved_by_user_id,m.mapping_spec_jsonb
            FROM industrial.dataset_revisions r
            JOIN industrial.datasets d USING (organization_id,factory_id,dataset_id)
            LEFT JOIN industrial.mapping_and_unit_approvals m
              ON (m.organization_id,m.factory_id,m.revision_id)
                 = (r.organization_id,r.factory_id,r.revision_id)
             AND m.approval_id=:mapping AND m.approval_status='approved'
            WHERE r.organization_id=:org AND r.factory_id=:factory AND r.revision_id=:revision
        """),
            {
                "org": organization,
                "factory": factory,
                "revision": command.dataset_revision_id,
                "mapping": command.mapping_approval_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["approval_id"] is None:
        raise BackendError(404)
    if (
        (row["sector_code"], row["process_code"], row["task_id"], row["purpose"])
        != ("food_beverage", "bakery", command.task_id, "training")
        or row["parent_revision_id"] is not None
        or row["is_synthetic_reference"] == bp.lab()
    ):
        raise BackendError(422)
    extra={}
    if bp.lab():
        if row["mapping_spec_jsonb"].get("target_confirmation")!=bp.MARKER or row["mapping_spec_jsonb"].get("approved_by")!=str(row["approved_by_user_id"]):
            raise BackendError(422)
        extra["target_confirmed_at"]=row["approved_at"].isoformat()
    receipt = OperationsRepository.submit_durable_job(
        conn,
        factory_id=factory,
        job_type="dataset_validation",
        idempotency_key=call.idempotency_key,
        dataset_revision_id=command.dataset_revision_id,
        payload=scientific_worker_payload({"mapping_approval_id": str(row["approval_id"]),**extra}),
        deadline_seconds=300,
    )
    return submitted_status(conn, organization, factory, references, receipt.job_id)


def submit_optimization(
    conn: Connection, organization: UUID, factory: UUID, call: Call, references: JobReference
) -> JobStatus:
    command = call.job
    if command is None or command.kind != "optimization" or command.task_id != TASK_ID:
        raise BackendError(503)
    if command.scenario_id is None or call.idempotency_key is None:
        raise BackendError(422)
    request_id = conn.execute(
        text("""
            SELECT q.opt_request_id FROM optimization.optimization_scenarios s
            JOIN optimization.optimization_requests q
              USING (organization_id,factory_id,opt_request_id)
            WHERE s.organization_id=:org AND s.factory_id=:factory AND s.scenario_id=:scenario
              AND q.sector_code='food_beverage' AND q.process_code='bakery'
              AND q.task_id=:task AND q.operation_type IN ('allocation','scheduling')
        """),
        {
            "org": organization,
            "factory": factory,
            "scenario": command.scenario_id,
            "task": command.task_id,
        },
    ).scalar_one_or_none()
    if request_id is None:
        raise BackendError(404)
    receipt = OperationsRepository.submit_durable_job(
        conn,
        factory_id=factory,
        job_type="or_solve",
        idempotency_key=call.idempotency_key,
        opt_request_id=request_id,
        scenario_id=command.scenario_id,
        payload=scientific_worker_payload({}),
        deadline_seconds=300,
    )
    return submitted_status(conn, organization, factory, references, receipt.job_id)


def submitted_status(
    conn: Connection, organization: UUID, factory: UUID, references: JobReference, job_id: int
) -> JobStatus:
    job = OperationsRepository.get_durable_job(conn, organization_id=organization, job_id=job_id)
    if job is None:
        raise BackendError(503)
    reference = references.encode(job_id, organization, factory)
    return project_status(conn, organization, factory, reference, job)
