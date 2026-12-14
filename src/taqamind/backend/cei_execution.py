"""Qualified Bakery CEI using explicitly authorized local synthetic inputs."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.backend.contracts import Contract, Digest
from taqamind.backend.financial_execution import (
    ScopedProducerProof,
    SyntheticEconomicAuthority,
    ValuationOutput,
    prediction_issuance,
    workflow_for,
)
from taqamind.backend.model_evidence import ModelEvidence
from taqamind.backend.optimization_execution import OptimizationInput, OptimizationOutput
from taqamind.backend.prediction_execution import (
    PredictionInput,
    PredictionOutput,
    decode_observations,
    run_prediction,
)
from taqamind.core.interfaces.prediction import PredictionBatchResult
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.domains.food_beverage.domain import build_food_beverage_domain
from taqamind.integration import CustomerDecisionRequest, CustomerDecisionWorkflow, Outcome
from taqamind.integration.contracts import WasteValuationRequest
from taqamind.integration.matching import (
    ExpectedEvent,
    ForecastLink,
    MonitoringPopulation,
    MonitoringWindow,
    PhysicalEvent,
    VerifiedPredictionMatcher,
)
from taqamind.integration.measurements import (
    ActualMeasurement,
    ActualOutcomeAuthority,
    AdmissionStatus,
    EvidenceMode,
    MeasurementApproval,
    MonitoringTarget,
)
from taqamind.integration.monitoring import MonitoringSupportPolicy, PerformanceMonitor
from taqamind.integration.planning import (
    AllocationPrice,
    OptimizationPlanningWorkflow,
    PlanningEvidence,
    PlanningOrigin,
    PlanningRequest,
    ScopedPlan,
    SingleObjective,
)
from taqamind.optimization import (
    NativeTerminationStatus,
    OptimizationConsumerService,
    OptimizationExecutionRequest,
    OptimizationInstance,
    build_default_six_formulation_registry,
    canonical_json_bytes,
    canonical_sha256,
)


class SyntheticPlanningAuthority(Contract):
    factory_id: UUID
    source_prediction_id: UUID
    scenario_id: UUID
    baseline_kg: tuple[Decimal, ...] = Field(min_length=4, max_length=4)
    measurement_authority: str = Field(min_length=1, max_length=160)
    material_price: EffectivePriceSpec

    @model_validator(mode="after")
    def validate_fixture(self) -> SyntheticPlanningAuthority:
        p = self.material_price
        if (
            p.factory_id != self.factory_id
            or p.price_kind != PriceBasisKind.MATERIAL_UNIT
            or p.denominator_unit != "kg"
            or p.material_or_scrap_code != "material"
            or p.accounting_scope != "plan"
            or any(not value.is_finite() or value < 0 for value in self.baseline_kg)
        ):
            raise ValueError("Invalid Bakery synthetic planning authority")
        return self


class CEIInput(Contract):
    reference: UUID
    request_id: UUID
    workflow_id: UUID
    committed_prediction_id: UUID
    prediction: PredictionInput
    optimization: OptimizationInput
    economics: SyntheticEconomicAuthority
    planning: SyntheticPlanningAuthority


class CEIOutput(Contract):
    reference: UUID
    workflow_id: UUID
    prediction: PredictionOutput
    valuation: ValuationOutput
    optimization: OptimizationOutput
    projection_sha256: Digest
    dependency_sha256: Digest


def synthetic_monitor(principal, scope, task, issuance, issue, proof, fixture):
    contract = task.dataset_contract
    target = MonitoringTarget(
        scope=scope,
        task_version=task.version,
        contract_version=contract.version,
        contract_sha256=calculate_contract_fingerprint(contract),
        target_id=contract.target.target_id,
        target_version=contract.target.version,
        grain=contract.target.definition.granularity,
        boundary="Authorized local synthetic Bakery weighings",
        unit="kg",
        evidence_mode=EvidenceMode.SYNTHETIC_REFERENCE,
    )
    event_at = issue.issued_at + timedelta(hours=2)
    as_of = event_at + timedelta(minutes=2)
    expected = {}
    events = []
    for row, quantity in zip(issue.rows, fixture.baseline_kg, strict=True):
        event = PhysicalEvent(
            event_id=uuid4(),
            event_at=event_at,
            cutoff_at=event_at - timedelta(hours=1),
            published_at=event_at,
            prospective=True,
            authority_ref=fixture.measurement_authority,
            forecasts=(
                ForecastLink(
                    prediction_id=issue.prediction_id,
                    row_position=row.row_position,
                    observation_id=row.observation_id,
                    record_id=row.record_id,
                ),
            ),
        )
        observation = ActualMeasurement(
            target=target,
            event_id=event.event_id,
            measurement_id=uuid4(),
            revision_id=uuid4(),
            quantity=quantity,
            origin="measured",
            quality="valid",
            unit="kg",
            source_ref=f"{fixture.measurement_authority} row {row.row_position}",
            instrument_ref="Local synthetic scale fixture",
            observed_at=event_at,
            available_at=event_at + timedelta(minutes=1),
        )
        expected[observation.content_sha256] = observation
        events.append(event)
    actuals = ActualOutcomeAuthority(
        authorize=lambda actor, _: actor == principal,
        resolve_task=lambda _: task,
        clock=lambda: as_of,
        approve=lambda value: (
            MeasurementApproval(
                measurement_sha256=value.content_sha256,
                evidence_mode=EvidenceMode.SYNTHETIC_REFERENCE,
                authority_ref=fixture.measurement_authority,
            )
            if value.content_sha256 in expected
            else None
        ),
    )
    for observation in expected.values():
        admission = actuals.admit(principal, observation)
        if admission.status != AdmissionStatus.ADMITTED:
            raise ValueError(f"Synthetic measurement admission failed: {admission.reason}")
    support = MonitoringSupportPolicy(
        policy_ref="Local synthetic Bakery monitoring",
        minimum_samples=1,
        minimum_coverage="1",
        late_grace_seconds=600,
    )
    window = MonitoringWindow(
        target=target,
        model_version_id=issue.model.model_version_id,
        start=event_at - timedelta(minutes=1),
        end=event_at + timedelta(hours=1),
        as_of=as_of,
        owner_policy_ref=support.policy_ref,
        forecast_selection="unique_eligible_per_event_v1",
        measurement_selection="latest_visible_linear_revision_v1",
    )
    monitor = PerformanceMonitor(
        authorize=lambda actor, _: actor == principal,
        actuals=actuals,
        resolve_support=lambda _: support,
        matcher=VerifiedPredictionMatcher(
            resolve_issuance=lambda candidate, key: (
                issuance if (candidate, key) == (scope, issue.prediction_id) else None
            ),
            resolve_task=lambda _: task,
            models=proof,
            observations=proof,
        ),
        resolve_population=lambda request: MonitoringPopulation(
            window_sha256=request.sha256,
            population_ref=fixture.measurement_authority,
            events=tuple(events),
            expected_events=tuple(
                ExpectedEvent(event_id=event.event_id, forecast_rows=1) for event in events
            ),
        ),
    )
    return window, monitor, tuple(expected.values())


def main() -> None:
    directory = Path.cwd()
    path = directory / "input.json"
    request = CEIInput.model_validate_json(path.read_bytes())
    path.write_text(request.prediction.model_dump_json(), encoding="utf-8")
    run_prediction(directory)
    prediction = PredictionOutput.model_validate_json((directory / "outcome.json").read_bytes())
    payload = (directory / "evidence.json").read_bytes()
    (directory / "prediction-output.json").write_bytes(payload)
    batch = PredictionBatchResult.model_validate_json(payload)
    evidence = ModelEvidence.decode(request.prediction.model_evidence)
    observations = decode_observations(request.prediction.observation_proof)
    principal, scope, receipt, valuation = workflow_for(
        batch, evidence, observations, request.economics
    )
    if (
        receipt.receipt_sha256 != prediction.receipt_sha256
        or scope.factory_id != request.planning.factory_id
        or scope.factory_id != request.optimization.factory_id
    ):
        raise ValueError("The admitted scientific authorities do not share the factory")
    task = build_food_beverage_domain().get_task(scope.process, scope.task_id)
    window, monitor, measurements = synthetic_monitor(
        principal,
        scope,
        task,
        prediction_issuance(batch),
        receipt,
        ScopedProducerProof(evidence, observations),
        request.planning,
    )
    reference = request.optimization
    approved_bytes = (directory / "scenario.json").read_bytes()
    problem = OptimizationInstance.from_canonical_json(approved_bytes.decode())
    approved = OptimizationExecutionRequest.from_canonical_json(
        (directory / "request.json").read_text(encoding="utf-8")
    )
    policy = reference.policy
    solver = approved.solver_config
    if (
        reference.scenario_id != request.planning.scenario_id
        or not policy.is_active
        or policy.solver_engine != "highs"
        or solver.solver_family != "SciPy_HiGHS"
        or problem.formulation_id != "FB-OR01"
        or approved.objective_spec.objective_id != "OBJ-FOOD-ALLOC-COST"
        or canonical_sha256(solver.model_dump(mode="json")) != policy.policy_sha256
        or solver.requested_time_limit_s > policy.max_time_seconds
        or Decimal(str(solver.requested_mip_rel_gap)) != policy.mip_gap_tolerance
        or solver.requested_seed != policy.deterministic_seed
        or approved.factory_id != str(scope.factory_id)
        or approved.instance_digest != reference.problem_sha256
        or problem.instance_digest != reference.problem_sha256
    ):
        raise ValueError("The scoped Bakery planning inputs or solver policy differ")
    plan = ScopedPlan(
        scope=scope,
        contract_version=evidence.contract.version,
        reference=str(reference.scenario_id),
        evidence=(
            PlanningEvidence(
                origin=PlanningOrigin.OWNER_AUTHORIZED_POLICY,
                reference=str(policy.solver_policy_id),
                sha256=policy.policy_sha256,
            ),
            PlanningEvidence(
                origin=PlanningOrigin.HYPOTHETICAL_PLANNING,
                reference=str(reference.scenario_id),
                sha256=hashlib.sha256(approved_bytes).hexdigest(),
            ),
        ),
        operation=SingleObjective(problem, approved.objective_spec, solver),
        prices=(
            AllocationPrice(arc=("D", "L"), material_code="material", accounting_scope="plan"),
        ),
    )
    price = request.economics.price
    registry = build_default_six_formulation_registry()
    planning = OptimizationPlanningWorkflow(
        consumer=OptimizationConsumerService(
            registry, authorized_factories=[str(scope.factory_id)]
        ),
        registry=registry,
        authorize=lambda actor, candidate: actor == principal and candidate == scope,
        resolve_plan=lambda command: plan if command.plan_ref == plan.reference else None,
        prices_for=lambda _: EffectivePriceBook((request.planning.material_price,)),
        customer_decision=CustomerDecisionWorkflow(
            authorize=lambda actor, command: (
                actor == principal and command.valuation.scope == scope
            ),
            valuation=valuation,
            monitoring=monitor,
        ),
    )
    result = planning.execute(
        principal,
        PlanningRequest(
            scope=scope,
            contract_version=plan.contract_version,
            request_id=request.request_id,
            as_of=request.economics.as_of,
            plan_ref=plan.reference,
            customer_decision=CustomerDecisionRequest(
                valuation=WasteValuationRequest(
                    request_id=request.request_id,
                    scope=scope,
                    prediction_id=batch.prediction_id,
                    contract_version=plan.contract_version,
                    accounting_scope=price.accounting_scope,
                    material_code=price.material_or_scrap_code,
                    price_kind=price.price_kind,
                    as_of=request.economics.as_of,
                    disposition_policy_ref=request.economics.disposition.policy_ref,
                ),
                monitoring_window=window,
            ),
        ),
    )
    decision, candidate = result.customer, result.candidate
    if (
        result.stage.status != Outcome.COMPLETED
        or not result.human_approval_required
        or decision is None
        or decision.status != Outcome.COMPLETED
        or decision.monitoring is None
        or not decision.monitoring.coverage.population_complete
        or decision.valuation is None
        or decision.valuation.dependencies is None
        or decision.valuation.indicative_estimate is None
        or decision.valuation.indicative_estimate.amount is None
        or decision.realized_savings is not None
        or decision.approved_accounting_cost is not None
        or candidate is None
        or candidate.operation_attestation is None
        or candidate.is_approved_operational_decision
        or candidate.native_termination_statuses != (NativeTerminationStatus.NATIVE_OPTIMAL,)
    ):
        raise ValueError("No complete qualified Bakery CEI result")
    value = decision.valuation.indicative_estimate.amount
    finance = ValuationOutput(
        reference=request.reference,
        database_prediction_id=request.committed_prediction_id,
        database_price_id=request.economics.database_price_id,
        price_sha256=request.economics.price_sha256,
        currency=value.currency,
        amount=value.amount.quantize(Decimal("0.000001")),
        accounting_scope=price.accounting_scope,
        as_of=request.economics.as_of,
    )
    econ = canonical_json_bytes(
        {
            "synthetic_reference": True,
            "realized_savings": False,
            "valuation": finance.model_dump(mode="json"),
            "approved_price": price.model_dump(mode="json"),
            "approved_disposition": request.economics.disposition.model_dump(mode="json"),
            "issuance_receipt_sha256": receipt.receipt_sha256,
            "dependency_sha256": decision.valuation.dependencies.sha256,
        }
    )
    attestation = candidate.operation_attestation
    projection = decision.monitoring.result_sha256
    (directory / "valuation-output.json").write_bytes(econ)
    (directory / "optimization-output.json").write_text(
        attestation.model_dump_json(), encoding="utf-8"
    )
    (directory / "decision-output.json").write_bytes(
        canonical_json_bytes(
            {
                "synthetic_reference": True,
                "non_execution_attestation": True,
                "decision_evidence_sha256": decision.evidence_sha256,
                "planning_dependency_sha256": result.dependency_sha256,
                "monitoring_result_sha256": projection,
                "baseline": [item.model_dump(mode="json") for item in measurements],
                "measurement_receipts": [
                    item.receipt_sha256 for item in decision.monitoring.matched_actuals
                ],
                "alternative": candidate.payload,
                "native_attestation_sha256": attestation.attestation_digest,
                "material_price": request.planning.material_price.model_dump(mode="json"),
                "economics_sha256": hashlib.sha256(econ).hexdigest(),
                "issuance_receipt_sha256": receipt.receipt_sha256,
                "scientific_model_id": str(batch.model.model_version_id),
                "database_model_id": str(request.prediction.model_id),
                "scientific_prediction_id": str(batch.prediction_id),
                "database_prediction_id": str(request.committed_prediction_id),
                "prior_prediction_id": str(request.planning.source_prediction_id),
            }
        )
    )
    summary = CEIOutput(
        reference=request.reference,
        workflow_id=request.workflow_id,
        prediction=prediction,
        valuation=finance,
        optimization=OptimizationOutput(
            reference=request.reference,
            scenario_id=reference.scenario_id,
            solver_status="optimal",
            objective_value=Decimal(str(candidate.payload["recomputed_objective"])),
            operation_digest=attestation.operation_digest,
            attestation_digest=attestation.attestation_digest,
        ),
        projection_sha256=projection,
        dependency_sha256=result.dependency_sha256,
    )
    (directory / "outcome.json").write_text(summary.model_dump_json(), encoding="utf-8")
    (directory / "staged-reference.json").write_text(
        json.dumps({"reference": str(request.reference)}), encoding="utf-8"
    )
