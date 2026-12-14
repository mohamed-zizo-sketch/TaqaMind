"""Exact-scope reads of canonical published PostgreSQL scientific evidence."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.catalog import task_catalog
from taqamind.backend.contracts import (
    FinancialResult,
    IntegratedResult,
    ModelInfo,
    Money,
    OptimizationResult,
    PredictionResult,
    PredictionRow,
)
from taqamind.backend.services import BackendError, Call, Operation


def read_scientific_result(
    conn: Connection, organization: UUID, factory: UUID, call: Call
) -> object:
    scope = {"oid": organization, "fid": factory, "rid": call.resource_id}
    if call.operation is Operation.MODEL:
        row = _require(
            conn,
            """
          SELECT m.model_version_id, m.task_id, m.contract_sha256, m.preparation_semantic_sha256,
                 CASE WHEN EXISTS (SELECT 1 FROM ml.active_model_pointers a
                    WHERE (a.organization_id,a.factory_id,a.active_model_version_id) =
                        (m.organization_id,m.factory_id,m.model_version_id))
                    THEN 'active' ELSE m.status END AS status, r.is_synthetic_reference
          FROM ml.model_versions m JOIN industrial.dataset_revisions r
            ON (r.organization_id,r.factory_id,r.revision_id) =
               (m.organization_id,m.factory_id,m.training_dataset_revision_id)
          WHERE m.organization_id=:oid AND m.factory_id=:fid AND m.model_version_id=:rid
        """,
            scope,
        )
        return ModelInfo(
            model_id=row["model_version_id"],
            task_id=row["task_id"],
            contract_fingerprint=row["contract_sha256"],
            feature_specification_fingerprint=None,
            preparation_semantic_fingerprint=row["preparation_semantic_sha256"],
            qualification=_qualification(row["is_synthetic_reference"]),
            model_status=row["status"],
            mode="production",
        )
    if call.operation is Operation.PREDICTION:
        return _prediction(conn, scope, call)
    if call.operation is Operation.FINANCIAL:
        rows = (
            conn.execute(
                text("""
          SELECT outcome_id, prediction_id, indicative_amount, currency_code,
                 is_synthetic_reference, is_realized_savings
          FROM analytics.indicative_financial_outcomes
          WHERE organization_id=:oid AND factory_id=:fid AND (outcome_id=:rid OR prediction_id=:rid)
          ORDER BY (outcome_id=:rid) DESC, outcome_id LIMIT 2
        """),
                scope,
            )
            .mappings()
            .all()
        )
        if not rows:
            raise BackendError(404)
        if len(rows) != 1 and rows[0]["outcome_id"] != call.resource_id:
            raise BackendError(409)
        row = rows[0]
        if row["is_realized_savings"]:
            raise BackendError(503)
        return FinancialResult(
            prediction_id=row["prediction_id"],
            status="published",
            origin="indicative",
            qualification=_qualification(row["is_synthetic_reference"]),
            indicative_amount=Money(amount=row["indicative_amount"], currency=row["currency_code"]),
            mode="production",
        )
    if call.operation is Operation.OPTIMIZATION:
        row = _require(
            conn,
            """
          SELECT opt_result_id, solver_status, objective_value, operation_digest_sha256,
                 attestation_digest_sha256, is_approved_operational_decision
          FROM optimization.optimization_results_and_attestations
          WHERE organization_id=:oid AND factory_id=:fid AND opt_result_id=:rid
        """,
            scope,
        )
        return OptimizationResult(
            result_id=row["opt_result_id"],
            formulation_id=None,
            result_digest=None,
            operation_digest=row["operation_digest_sha256"],
            attestation_digest=row["attestation_digest_sha256"],
            solver_status=row["solver_status"],
            objective_value=row["objective_value"],
            native_termination=(),
            decision_standing=row["solver_status"],
            objective=None,
            approval_required=not row["is_approved_operational_decision"],
            mode="production",
        )
    row = _require(
        conn,
        """
        SELECT w.workflow_id,w.prediction_id,w.opt_result_id,w.status,e.evidence_sha256
        FROM integration.integrated_workflows w
        JOIN integration.integrated_decision_evidence e
          USING (organization_id,factory_id,workflow_id)
        WHERE w.organization_id=:oid AND w.factory_id=:fid
          AND (w.workflow_id=:rid OR e.evidence_id=:rid)
          AND w.prediction_id IS NOT NULL AND w.opt_result_id IS NOT NULL
        """,
        scope,
    )
    return IntegratedResult(
        result_id=row["workflow_id"],
        prediction_id=row["prediction_id"],
        optimization_result_id=row["opt_result_id"],
        evidence_digest=row["evidence_sha256"],
        customer_evidence_digest=None,
        status=row["status"],
        approval_required=True,
        mode="production",
    )


def _qualification(synthetic: bool) -> str:
    return "synthetic_only" if synthetic else "qualification_not_projected"


def _require(conn: Connection, query: str, parameters: dict):
    row = conn.execute(text(query), parameters).mappings().one_or_none()
    if row is None:
        raise BackendError(404)
    return row


def _prediction(conn: Connection, scope: dict, call: Call) -> PredictionResult:
    parent = _require(
        conn,
        """
      SELECT p.prediction_id, p.model_version_id, p.request_revision_id, p.sector_code,
             p.process_code, p.task_id, p.is_synthetic_reference, m.contract_sha256
      FROM ml.prediction_executions p JOIN ml.model_versions m
        ON (m.organization_id,m.factory_id,m.model_version_id) =
           (p.organization_id,p.factory_id,p.model_version_id)
      WHERE p.organization_id=:oid AND p.factory_id=:fid AND p.prediction_id=:rid
    """,
        scope,
    )
    unit = next(
        (
            task.target_unit
            for task in task_catalog()
            if (task.sector, task.process, task.task_id)
            == (parent["sector_code"], parent["process_code"], parent["task_id"])
        ),
        None,
    )
    if unit is None:
        raise BackendError(503)
    try:
        after = -1 if call.cursor is None else int(call.cursor)
        if not -1 <= after <= 2_147_483_647:
            raise ValueError
    except ValueError:
        raise BackendError(422) from None
    rows = (
        conn.execute(
            text("""
      SELECT observation_id,row_position,predicted_value,prediction_status,
             record_id IS NULL AS new_observation
      FROM ml.prediction_rows_and_drift
      WHERE organization_id=:oid AND prediction_id=:rid AND row_position>:after
      ORDER BY row_position LIMIT :limit
    """),
            {**scope, "after": after, "limit": call.limit + 1},
        )
        .mappings()
        .all()
    )
    return PredictionResult(
        prediction_id=parent["prediction_id"],
        model_id=parent["model_version_id"],
        revision_id=parent["request_revision_id"],
        contract_fingerprint=parent["contract_sha256"],
        feature_specification_fingerprint=None,
        qualification=_qualification(parent["is_synthetic_reference"]),
        batch_status="published",
        mode="production",
        rows=tuple(
            PredictionRow(
                observation_id=row["observation_id"],
                new_observation=row["new_observation"],
                row_position=row["row_position"],
                value=row["predicted_value"],
                unit=unit,
                status=row["prediction_status"],
            )
            for row in rows[: call.limit]
        ),
        next_cursor=str(rows[call.limit - 1]["row_position"]) if len(rows) > call.limit else None,
    )
