"""Bounded synthetic input and genuine local execution for the academic demonstration."""

from __future__ import annotations

from csv import DictWriter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.backend.contracts import (
    Contract,
    Dataset,
    DatasetRevision,
    Factory,
    FinancialResult,
    IntegratedResult,
    ModelInfo,
    OptimizationResult,
    Organization,
    PredictionResult,
    ReadinessResult,
)
from taqamind.backend.scientific import execute_integrated_planning, project_prediction
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import ModelScope
from taqamind.core.readiness.readiness_checker import CoreTrainingReadinessChecker
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.domain import make_synthetic_target_confirmation
from taqamind.domains.food_beverage.pipeline import (
    FoodBeveragePipeline,
    default_training_configuration,
)
from taqamind.integration import (
    ApprovedDisposition,
    CustomerDecisionRequest,
    CustomerDecisionWorkflow,
    PredictionIssuance,
    WasteValuationRequest,
    WasteValuationWorkflow,
)
from taqamind.integration.matching import VerifiedPredictionMatcher
from taqamind.integration.measurements import ActualOutcomeAuthority
from taqamind.integration.monitoring import PerformanceMonitor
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
    ConstraintConfiguration,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationConsumerService,
    OptimizationInstance,
    SolverConfigurationDescriptor,
    build_default_six_formulation_registry,
)

MODE = "academic_demo"
PRINCIPAL = "local-academic-synthetic"
AS_OF = datetime(2026, 1, 1, tzinfo=UTC)
FACTORY_ID = UUID("94ff39a4-915e-476e-8c2e-c699db434e92")
ORG_ID = UUID("71917ae4-791d-466b-ac2e-b0334b5e0338")


class DemoSnapshot(Contract):
    organization: Organization
    factory: Factory
    dataset: Dataset
    revision: DatasetRevision
    readiness: ReadinessResult
    model: ModelInfo
    prediction: PredictionResult
    financial: FinancialResult
    optimization: OptimizationResult
    integrated: IntegratedResult


def write_bakery_csv(path: Path, *, training: bool) -> Path:
    rows = []
    offset = 0 if training else 500
    for index in range(60 if training else 4):
        quantity = 500 + index * 97 % 1400
        batch = index + offset
        row = {
            "factory_id": str(FACTORY_ID),
            "batch_id": f"synthetic-bakery-{batch}",
            "production_timestamp": (
                AS_OF - timedelta(days=365) + timedelta(hours=batch)
            ).isoformat(),
            "production_line_id": f"LINE-{index % 2}",
            "product_category": f"SKU-{index % 3}",
            "planned_batch_quantity_kg": quantity,
            "planned_raw_material_kg": quantity * 1.12,
            "planned_processing_temp_c": 186,
            "planned_processing_duration_min": 30 + index % 5,
            "planned_shift": "morning",
        }
        if training:
            row["waste_quantity_kg"] = quantity * 0.035 + index % 2
        rows.append(row)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def synthetic_prices() -> EffectivePriceBook:
    def price(
        price_id: str, scope: str, material: str, kind: PriceBasisKind, amount: str
    ) -> EffectivePriceSpec:
        return EffectivePriceSpec(
            price_id=price_id,
            factory_id=FACTORY_ID,
            accounting_scope=scope,
            material_or_scrap_code=material,
            price_kind=kind,
            unit_price=Decimal(amount),
            currency="CUR",
            denominator_unit="kg",
            effective_start=AS_OF,
            effective_end=datetime(2027, 1, 1, tzinfo=UTC),
            source_identity="academic-synthetic-prices",
            approval_ref="synthetic-demo-policy",
            policy_version="1.0",
        )

    return EffectivePriceBook(
        (
            price("demo-disposal", "estimate", "bakery-waste", PriceBasisKind.DISPOSAL_RATE, "2"),
            price("demo-material", "planning", "material", PriceBasisKind.MATERIAL_UNIT, "3"),
        )
    )


def plan_for(scope: ModelScope, version: str) -> ScopedPlan:
    instance = OptimizationInstance(
        instance_id="synthetic-academic-food-allocation",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "fixed_charge")
        ),
        parameters={
            "demands": {"D": Decimal("10")},
            "lots_available": {"L": Decimal("15")},
            "eligible_arcs": {("D", "L")},
            "unit_costs": {("D", "L"): Decimal("3")},
            "fixed_cost": {("D", "L"): Decimal("0")},
        },
        provenance=(),
    )
    return ScopedPlan(
        scope=scope,
        contract_version=version,
        reference="academic-food-allocation",
        evidence=(
            PlanningEvidence(
                origin=PlanningOrigin.OWNER_AUTHORIZED_POLICY,
                reference="synthetic-demo-policy",
                sha256=sha256(b"synthetic academic fixed-charge allocation policy").hexdigest(),
            ),
            PlanningEvidence(
                origin=PlanningOrigin.HYPOTHETICAL_PLANNING,
                reference="synthetic-supply-and-demand",
                sha256=instance.instance_digest,
            ),
        ),
        operation=SingleObjective(
            instance,
            ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
            SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        ),
        prices=(
            AllocationPrice(arc=("D", "L"), material_code="material", accounting_scope="planning"),
        ),
    )


def execute_demo(root: Path) -> DemoSnapshot:
    confirmation = make_synthetic_target_confirmation()
    pipeline = FoodBeveragePipeline(storage_config=FoodBeverageStorageConfig(root_dir=root / "s"))
    options = dict(factory_id=FACTORY_ID, process_id="bakery", target_confirmation=confirmation)
    training = write_bakery_csv(root / "train.csv", training=True)
    forecast = write_bakery_csv(root / "prediction.csv", training=False)
    prepared = pipeline.prepare_dataset(
        csv_path=training, purpose=DatasetPurpose.TRAINING, **options
    )
    readiness = CoreTrainingReadinessChecker(pipeline.dataset_storage, pipeline.lineage_registry)
    assessment = readiness.assess(
        context=prepared.context, artifact=prepared.engineered_artifact, contract=prepared.contract
    )
    if not assessment.eligible_for_split:
        raise ValueError(f"Synthetic training data readiness: {assessment.status.value}")
    config = default_training_configuration()
    training_result = pipeline.train_prepared(
        prepared, training_config=config.model_copy(update={"candidates": config.candidates[:2]})
    )
    batch = pipeline.predict(csv_path=forecast, **options)
    if batch.successful_count != len(batch.predictions):
        raise ValueError("The demo data did not produce a complete prediction batch")

    scope = ModelScope.from_identity(batch.model)
    version = batch.model.contract_version
    domain = pipeline.domain_registry.get_domain(scope.domain, version)
    task = domain.get_task(scope.process, scope.task_id)
    issue = PredictionIssuance.capture(
        IssuedPrediction(batch, "authorized_waste"),
        issuer_id="academic-food-ml",
        issued_at=batch.timing.finished_at + timedelta(microseconds=1),
        synthetic_reference=True,
    )

    def resolve_issuance(candidate, key):
        return issue if (candidate, key) == (scope, batch.prediction_id) else None

    def resolve_task(candidate):
        if candidate != scope:
            raise LookupError("Synthetic task is unavailable")
        return task

    book = synthetic_prices()
    valuation = WasteValuationWorkflow(
        authorize=lambda principal, reference: principal == PRINCIPAL and reference.scope == scope,
        resolve_issuance=resolve_issuance,
        resolve_task=resolve_task,
        models=pipeline.model_registry,
        observations=pipeline.lineage_registry,
        prices_for=lambda _: book,
        resolve_disposition=lambda _: ApprovedDisposition(
            policy_ref="synthetic-disposition", eligible_fraction="0.4"
        ),
    )

    def monitoring_unavailable(_):
        raise LookupError("The synthetic demo has no observed evidence")

    monitoring = PerformanceMonitor(
        authorize=lambda *_: False,
        resolve_population=monitoring_unavailable,
        resolve_support=monitoring_unavailable,
        actuals=ActualOutcomeAuthority(
            authorize=lambda *_: False, resolve_task=resolve_task, approve=lambda _: None
        ),
        matcher=VerifiedPredictionMatcher(
            resolve_issuance=resolve_issuance,
            resolve_task=resolve_task,
            models=pipeline.model_registry,
            observations=pipeline.lineage_registry,
        ),
    )
    decision = CustomerDecisionWorkflow(
        authorize=lambda principal, ref: principal == PRINCIPAL and ref.valuation.scope == scope,
        valuation=valuation,
        monitoring=monitoring,
    )
    plan = plan_for(scope, version)
    registry = build_default_six_formulation_registry()
    planning = OptimizationPlanningWorkflow(
        consumer=OptimizationConsumerService(registry, authorized_factories=[str(FACTORY_ID)]),
        registry=registry,
        authorize=lambda principal, candidate: principal == PRINCIPAL and candidate == scope,
        resolve_plan=lambda request: plan if request.plan_ref == plan.reference else None,
        prices_for=lambda _: book,
        customer_decision=decision,
        max_entries=1,
    )
    request = PlanningRequest(
        scope=scope,
        contract_version=version,
        request_id=uuid4(),
        plan_ref=plan.reference,
        as_of=AS_OF,
        customer_decision=CustomerDecisionRequest(
            valuation=WasteValuationRequest(
                request_id=uuid4(),
                scope=scope,
                prediction_id=batch.prediction_id,
                contract_version=version,
                accounting_scope="estimate",
                material_code="bakery-waste",
                price_kind=PriceBasisKind.DISPOSAL_RATE,
                as_of=AS_OF,
                disposition_policy_ref="synthetic-disposition",
            )
        ),
    )
    financial, optimization, integrated = execute_integrated_planning(
        PRINCIPAL, planning, request, mode=MODE
    )
    prediction = project_prediction(
        batch, training_result.registry_entry.version, qualification="synthetic_only", mode=MODE
    )
    raw = prepared.raw_artifact.metadata
    assessed = prepared.engineered_artifact.metadata
    dataset = Dataset(
        dataset_id=raw.root_revision_id,
        latest_revision_id=raw.revision_id,
        task_id=scope.task_id,
        filename=training.name,
        mode=MODE,
    )
    return DemoSnapshot(
        organization=Organization(
            organization_id=ORG_ID, name="Synthetic bakery organization", mode=MODE
        ),
        factory=Factory(
            factory_id=FACTORY_ID,
            organization_id=ORG_ID,
            name="Synthetic bakery",
            sector=scope.domain,
            mode=MODE,
        ),
        dataset=dataset,
        revision=DatasetRevision(
            revision_id=raw.revision_id,
            dataset_id=dataset.dataset_id,
            content_sha256=raw.source_file_sha256,
            created_at=raw.created_at,
            mode=MODE,
        ),
        readiness=ReadinessResult(
            revision_id=raw.revision_id,
            assessed_revision_id=assessed.revision_id,
            engine_status=assessment.status.value,
            mode=MODE,
        ),
        model=ModelInfo(
            model_id=prediction.model_id,
            task_id=scope.task_id,
            contract_fingerprint=prediction.contract_fingerprint,
            feature_specification_fingerprint=prediction.feature_specification_fingerprint,
            qualification="synthetic_only",
            mode=MODE,
        ),
        prediction=prediction,
        financial=financial,
        optimization=optimization,
        integrated=integrated,
    )
