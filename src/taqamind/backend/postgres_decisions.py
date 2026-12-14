"""Explicit, scoped human decisions through the frozen PostgreSQL authorities."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import hashlib
import hmac
import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.catalog import get_task_contract
from taqamind.backend.contracts import MappingDecision, OperationalReview
from taqamind.backend.services import BackendError, Call
from taqamind.core.mapping.unit_conversion import UnitConverter
from taqamind.core.persistence.exceptions import DatabaseIntegrityError
from taqamind.core.persistence.industrial_repository import IndustrialDataRepository
from taqamind.core.persistence.integration_repository import IntegrationRepository
from taqamind.core.persistence.optimization_repository import OptimizationRepository
from taqamind.core.workflow import MappingApproval


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def approve_mapping(conn: Connection, organization: UUID, factory: UUID, user: UUID, call: Call):
    assert call.mapping_decision is not None and call.resource_id is not None
    decision = call.mapping_decision
    row = (
        conn.execute(
            text("""
        SELECT r.is_synthetic_reference,r.feature_identities_jsonb,
               d.sector_code,d.process_code,d.task_id,d.purpose
        FROM industrial.dataset_revisions r JOIN industrial.datasets d
          USING (organization_id,factory_id,dataset_id)
        WHERE r.organization_id=:oid AND r.factory_id=:fid AND r.revision_id=:rid
    """),
            {"oid": organization, "fid": factory, "rid": call.resource_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise BackendError(404)
    contract = get_task_contract(row["sector_code"], row["process_code"], row["task_id"])
    source = {name for name in row["feature_identities_jsonb"] if isinstance(name, str)}
    approved_columns = set(decision.confirmed_source_columns) | decision.column_overrides.keys()
    if not (approved_columns | decision.source_units.keys()) <= source:
        raise BackendError(422)
    try:
        allowed = {
            item.name: item
            for item in contract.all_columns
            if row["purpose"] != "prediction"
            or (
                item.name != contract.target.feature.name
                and contract.is_available_at_prediction(item)
            )
        }
        if not set(decision.column_overrides.values()) <= allowed.keys():
            raise ValueError("Unknown or disallowed canonical column")
        if not row["is_synthetic_reference"]:
            confirmed = decision.confirmed_source_columns
            if (
                len(confirmed) != len(source) or set(confirmed) != source
                or approved_columns != source
            ):
                raise ValueError("Review every source column exactly once")
            # Overrides describe a destination, never substitute for explicit consent.
            targets = [decision.column_overrides.get(name, name) for name in source]
            if len(set(targets)) != len(targets) or not set(targets) <= allowed.keys():
                raise ValueError("Choose a distinct task column per input")
            if bp.lab() and row["process_code"] == "bakery" and row["task_id"] == bp.TASK_ID:
                required = {name for name, item in allowed.items() if item.required}
                if not required.issubset(targets):
                    raise ValueError("Required fields must be mapped before approval")
            for name in source:
                target = allowed[decision.column_overrides.get(name, name)]
                if target.unit and not decision.source_units.get(name):
                    raise ValueError("Explicit source units are required")
        mapping = MappingApproval(
            approved_by=str(user),
            confirmed_source_columns=decision.confirmed_source_columns,
            source_units=decision.source_units,
            column_overrides=decision.column_overrides,
        )
        if mapping.source_units:
            converter = UnitConverter(
                textile_measurements=row["sector_code"] == "textile",
                iron_measurements=row["sector_code"] == "iron_manufacturing",
                food_measurements=row["sector_code"] == "food_beverage",
            )
            for name, value in mapping.source_units.items():
                target = allowed[mapping.column_overrides.get(name, name)]
                if target.unit is None:
                    raise ValueError("This column has no canonical unit")
                converter.resolve(source_unit=value, canonical_unit=target.unit)
    except (ValueError, KeyError):
        raise BackendError(422) from None
    spec = mapping.model_dump(mode="json")
    if decision.target_confirmation is not None:
        if (not bp.lab() or row["is_synthetic_reference"] or row["purpose"]!="training"
            or row["process_code"]!="bakery" or row["task_id"]!=bp.TASK_ID
            or "waste_quantity_kg" not in {mapping.column_overrides.get(n,n) for n in source}):
            raise BackendError(422)
        spec["target_confirmation"]=decision.target_confirmation
    digest = _digest(spec)
    try:
        with conn.begin_nested():
            stored = IndustrialDataRepository.record_mapping_approval(
                conn,
                organization_id=organization,
                factory_id=factory,
                revision_id=call.resource_id,
                mapping_spec=spec,
                unit_conversions=mapping.source_units,
                spec_sha256=digest,
                approved_by_user_id=user,
            )
            return MappingDecision(
                approval_id=stored.approval_id,
                revision_id=stored.revision_id,
                spec_sha256=digest,
                approved_at=stored.approved_at,
            )
    except DatabaseIntegrityError as exc:
        if exc.sqlstate != "23505":
            raise
    existing = conn.execute(
        text("""
        SELECT approval_id,approved_at FROM industrial.mapping_and_unit_approvals
        WHERE organization_id=:oid AND factory_id=:fid AND revision_id=:rid
          AND spec_sha256=:digest AND approved_by_user_id=:uid AND approval_status='approved'
    """),
        {
            "oid": organization,
            "fid": factory,
            "rid": call.resource_id,
            "digest": digest,
            "uid": user,
        },
    ).one_or_none()
    if existing is None:
        raise BackendError(409)
    return MappingDecision(
        approval_id=existing.approval_id,
        revision_id=call.resource_id,
        spec_sha256=digest,
        approved_at=existing.approved_at,
    )


def review_integrated_result(
    conn: Connection, organization: UUID, factory: UUID, user: UUID, call: Call, key: bytes
) -> OperationalReview:
    assert call.review is not None and call.resource_id is not None
    request = call.review
    workflow = IntegrationRepository.get_integrated_workflow(
        conn, organization_id=organization, factory_id=factory, workflow_id=call.resource_id
    )
    evidence = IntegrationRepository.get_integrated_decision_evidence(
        conn, organization_id=organization, factory_id=factory, workflow_id=call.resource_id
    )
    if workflow is None or evidence is None or workflow.opt_result_id is None:
        raise BackendError(404)
    if workflow.requested_by_user_id == user:
        raise BackendError(403)
    if (
        request.evidence_sha256 != evidence.evidence_sha256
        or not evidence.non_execution_attestation
    ):
        raise BackendError(409)
    receipt = hmac.digest(
        key,
        b"taqamind:review:v1\0"
        + _digest(
            {
                "organization": str(organization),
                "factory": str(factory),
                "reviewer": str(user),
                "workflow": str(workflow.workflow_id),
                "result": str(workflow.opt_result_id),
                "request": request.model_dump(mode="json"),
                "idempotency_key": call.idempotency_key,
            }
        ).encode(),
        "sha256",
    ).hex()
    try:
        with conn.begin_nested():
            identifier = OptimizationRepository.record_human_operational_approval(
                conn,
                factory_id=factory,
                opt_result_id=workflow.opt_result_id,
                decision_status=request.decision,
                approval_rationale=request.rationale,
                approval_signature_sha256=receipt,
            )
    except DatabaseIntegrityError as exc:
        if exc.sqlstate != "23505":
            raise
        row = conn.execute(
            text("""
            SELECT human_approval_id FROM optimization.human_operational_approvals
            WHERE organization_id=:oid AND factory_id=:fid AND opt_result_id=:rid
              AND approved_by_user_id=:uid AND approval_signature_sha256=:sig
        """),
            {
                "oid": organization,
                "fid": factory,
                "rid": workflow.opt_result_id,
                "uid": user,
                "sig": receipt,
            },
        ).one_or_none()
        if row is None:
            raise BackendError(409) from None
        identifier = row.human_approval_id
    return OperationalReview(
        review_id=identifier,
        workflow_id=workflow.workflow_id,
        opt_result_id=workflow.opt_result_id,
        decision=request.decision,
        evidence_sha256=request.evidence_sha256,
    )
