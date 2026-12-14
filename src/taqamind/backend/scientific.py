"""Application adapters for trusted outputs of the scientific engines."""

from __future__ import annotations

from decimal import Decimal

from taqamind.backend.contracts import (
    FinancialResult,
    IntegratedResult,
    Mode,
    Money,
    OptimizationResult,
    PredictionResult,
    PredictionRow,
)
from taqamind.core.interfaces.model_registry import ModelVersion
from taqamind.core.interfaces.prediction import PredictionBatchResult
from taqamind.core.interfaces.training_registry import (
    calculate_contract_fingerprint,
    canonical_record_fingerprint,
)
from taqamind.integration import Outcome, WasteValuationResult
from taqamind.integration.planning import OptimizationPlanningWorkflow, PlanningRequest


def project_prediction(
    batch: PredictionBatchResult, model: ModelVersion, *, qualification: str, mode: Mode
) -> PredictionResult:
    unit = batch.contract.target.feature.unit
    if unit is None or len(batch.predictions) > 100:
        raise ValueError("A bounded batch and an explicit prediction unit are required")
    if (
        batch.model != model.identity
        or calculate_contract_fingerprint(batch.contract) != model.contract_sha256
    ):
        raise ValueError("The model reference does not match the prediction authority")
    rows = []
    for prediction in batch.predictions:
        rows.append(
            PredictionRow(
                observation_id=prediction.observation_id,
                row_position=prediction.row_position,
                value=prediction.predicted_value,
                unit=unit,
                status=prediction.status.value,
            )
        )
    return PredictionResult(
        prediction_id=batch.prediction_id,
        model_id=batch.model.model_version_id,
        revision_id=batch.context.dataset_revision_id,
        contract_fingerprint=model.contract_sha256,
        feature_specification_fingerprint=canonical_record_fingerprint(model.feature_specification),
        qualification=qualification,
        batch_status=batch.status.value,
        rows=tuple(rows),
        mode=mode,
    )


def project_financial(result: WasteValuationResult, *, mode: Mode) -> FinancialResult:
    if result.issuance_evidence is None or result.forecast is None:
        raise ValueError("A verified forecast is required")
    forecast = result.forecast
    estimate = result.indicative_estimate
    amount = estimate.amount if estimate else None
    return FinancialResult(
        prediction_id=result.issuance_evidence.prediction_id,
        status=result.valuation.status.value,
        origin=forecast.value_origin.value,
        qualification=forecast.qualification.value,
        indicative_amount=Money(amount=amount.amount, currency=amount.currency) if amount else None,
        mode=mode,
    )


def execute_integrated_planning(
    principal: str,
    workflow: OptimizationPlanningWorkflow,
    request: PlanningRequest,
    *,
    mode: Mode,
) -> tuple[FinancialResult, OptimizationResult, IntegratedResult]:
    """Delegate solving, verification and composition to the existing CEI authority."""
    result = workflow.execute(principal, request)
    candidate = result.candidate
    customer = result.customer
    if (
        result.stage.status != Outcome.COMPLETED
        or candidate is None
        or candidate.operation_attestation is None
        or result.dependency_sha256 is None
        or customer is None
        or customer.status != Outcome.COMPLETED
        or customer.valuation is None
    ):
        raise ValueError(f"Incomplete scientific execution: {result.stage.reason}")
    financial = project_financial(customer.valuation, mode=mode)
    objective_value = candidate.payload.get("recomputed_objective")
    unit = candidate.objective_specs[0].unit if len(candidate.objective_specs) == 1 else None
    objective = None
    if isinstance(objective_value, Decimal) and unit and len(unit) == 3 and unit.isupper():
        objective = Money(amount=objective_value, currency=unit)
    optimization = OptimizationResult(
        result_id=candidate.result_id,
        formulation_id=candidate.formulation_id,
        operation_digest=candidate.operation_attestation.operation_digest,
        result_digest=candidate.result_digest,
        native_termination=tuple(status.value for status in candidate.native_termination_statuses),
        decision_standing=candidate.decision_standing.value,
        objective=objective,
        approval_required=result.human_approval_required,
        mode=mode,
    )
    integrated = IntegratedResult(
        result_id=request.request_id,
        prediction_id=financial.prediction_id,
        optimization_result_id=optimization.result_id,
        evidence_digest=result.dependency_sha256,
        customer_evidence_digest=customer.evidence_sha256,
        status=result.stage.status.value,
        approval_required=result.human_approval_required,
        mode=mode,
    )
    return financial, optimization, integrated
