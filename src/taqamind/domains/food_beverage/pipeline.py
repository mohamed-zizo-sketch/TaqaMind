"""Food Waste orchestration over the authoritative Shared Core workflow."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

from taqamind.core.contracts import (
    DatasetContract,
    DatasetPurpose,
    DomainContract,
    IndustrialTaskContract,
    TargetConfirmation,
)
from taqamind.core.csv_request import build_csv_request
from taqamind.core.interfaces import (
    AcceptancePolicy,
    CandidateConfiguration,
    CandidateRole,
    DatasetArtifact,
    EvaluationDecision,
    FinalEvaluationResult,
    ModelFamily,
    ModelParameter,
    ModelRegistryEntry,
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
    PipelineContext,
    PredictionBatchResult,
    ProfilingResult,
    RecordScope,
    SplitConfiguration,
    SplitManifest,
    SplitStrategy,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
    TrainingRunResult,
)
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
)
from taqamind.core.interfaces.model_registry import (
    build_promotion_comparison_from_evaluation,
)
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.lineage import MembershipBuildSummary
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import DomainRegistry
from taqamind.core.workflow import (
    DatasetPreparationBlocked,
    MappingApproval,
    TrainingCommand,
    _identity,
)
from taqamind.domains.food_beverage.config import DOMAIN_ID, FoodBeverageStorageConfig
from taqamind.domains.food_beverage.domain import register_food_beverage
from taqamind.domains.food_beverage.processes.bakery import TASK_ID as BAKERY_WASTE_TASK
from taqamind.domains.food_beverage.processes.beverage import TASK_ID as BEVERAGE_WASTE_TASK
from taqamind.domains.food_beverage.processes.dairy import TASK_ID as DAIRY_WASTE_TASK


def _waste_task(domain: DomainContract, process_id: str) -> IndustrialTaskContract:
    tasks = {
        "bakery": BAKERY_WASTE_TASK,
        "dairy": DAIRY_WASTE_TASK,
        "beverage": BEVERAGE_WASTE_TASK,
    }
    return domain.get_task(process_id, tasks[process_id])


@dataclass(frozen=True, slots=True)
class PreparedDatasetBundle:
    context: PipelineContext
    contract: DatasetContract
    engineered_artifact: DatasetArtifact
    profiling: ProfilingResult
    lineage: MembershipBuildSummary | None
    raw_artifact: DatasetArtifact
    mapping: MappingApproval


@dataclass(frozen=True, slots=True)
class TrainingWorkflowResult:
    prepared: PreparedDatasetBundle
    split_manifest: SplitManifest
    training_run: TrainingRunResult
    evaluation: FinalEvaluationResult
    registry_entry: ModelRegistryEntry
    reused_existing: bool = False


def default_training_configuration(seed: int = 42) -> TrainingConfiguration:
    """Preserve the fixed accepted Food Waste search, independent of observed targets."""
    return TrainingConfiguration(
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
                parameters=(ModelParameter(name="strategy", value="median"),),
            ),
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="alpha", value=1.0),),
            ),
            CandidateConfiguration(
                family=ModelFamily.RANDOM_FOREST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=60),
                    ModelParameter(name="max_depth", value=6),
                ),
            ),
            CandidateConfiguration(
                family=ModelFamily.HIST_GRADIENT_BOOSTING,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="max_iter", value=60),
                    ModelParameter(name="max_depth", value=5),
                    ModelParameter(name="learning_rate", value=0.08),
                ),
            ),
        ),
        random_seed=seed,
        justification=(
            "Controlled Food & Beverage regression baseline vs. linear and tree challengers."
        ),
    )


class FoodBeveragePipeline:
    """Compose the Core authority using the accepted Food Waste contracts and units."""

    def __init__(
        self,
        storage_config: FoodBeverageStorageConfig | None = None,
        domain_registry: DomainRegistry | None = None,
    ) -> None:
        self.storage_config = storage_config or FoodBeverageStorageConfig()
        self.domain_registry = domain_registry if domain_registry is not None else DomainRegistry()
        self._domain = register_food_beverage(self.domain_registry)
        base = CorePlatformServices.create_local(self.storage_config.root_dir)
        self._services = replace(
            base,
            mapper=DeterministicColumnMapper(
                base.dataset_storage,
                resource_policy=base.internal_csv_policy,
                food_measurements=True,
            ),
        )
        self.dataset_storage = base.dataset_storage
        self.dataset_registry = base.dataset_registry
        self.model_storage = base.model_storage
        self.model_registry = base.model_registry
        self.training_registry = base.training_registry
        self.split_registry = base.split_registry
        self.lineage_registry = base.lineage_registry
        self.trainer = base.trainer

    def get_contract(
        self,
        process_id: str,
        target_confirmation: TargetConfirmation | None = None,
    ) -> DatasetContract:
        domain = self._domain
        if target_confirmation is not None:
            domain = register_food_beverage(
                DomainRegistry(), confirmations={process_id: target_confirmation}
            )
        return _waste_task(domain, process_id).dataset_contract

    def _scope(self, factory_id: UUID, process_id: str) -> ModelScope:
        return ModelScope(
            factory_id=factory_id,
            domain=DOMAIN_ID,
            process=process_id,
            task_id=_waste_task(self._domain, process_id).task_id,
        )

    def _raw_request(
        self,
        *,
        csv_path: Path,
        factory_id: UUID,
        contract: DatasetContract,
        purpose: DatasetPurpose,
        explicit_source_units: dict[str, str] | None,
        model_version_id: UUID | None = None,
    ) -> tuple[PipelineContext, DatasetArtifact, MappingApproval]:
        return build_csv_request(
            self._services,
            csv_path=csv_path,
            factory_id=factory_id,
            task=_waste_task(self._domain, contract.process),
            contract=contract,
            purpose=purpose,
            approved_by="food_beverage_pipeline",
            explicit_source_units=explicit_source_units,
            model_version_id=model_version_id,
        )

    def prepare_dataset(
        self,
        *,
        csv_path: Path,
        factory_id: UUID,
        process_id: str,
        purpose: DatasetPurpose,
        target_confirmation: TargetConfirmation | None = None,
        explicit_source_units: dict[str, str] | None = None,
        model_version_id: UUID | None = None,
        confirm_updates_by: str | None = None,
    ) -> PreparedDatasetBundle:
        contract = self.get_contract(process_id, target_confirmation)
        context, raw, mapping = self._raw_request(
            csv_path=csv_path,
            factory_id=factory_id,
            contract=contract,
            purpose=purpose,
            explicit_source_units=explicit_source_units,
            model_version_id=model_version_id,
        )
        try:
            engineered, _ = self._services.workflow().prepare_dataset(
                context=context, raw_artifact=raw, contract=contract, mapping=mapping
            )
        except DatasetPreparationBlocked as exc:
            issues = exc.result.report.issues if exc.result.report is not None else ()
            message = "; ".join(issue.message for issue in issues)
            if not message and exc.result.error is not None:
                message = exc.result.error.message
            raise ValueError(f"{exc} {message}") from exc
        ingested = self.dataset_registry.get(
            factory_id=factory_id, dataset_revision_id=_identity(context, "ingested")
        )
        lineage = None
        if purpose == DatasetPurpose.TRAINING:
            scope = RecordScope(
                factory_id=factory_id,
                domain=DOMAIN_ID,
                process=process_id,
                dataset_id=contract.dataset_id,
                identity_namespace="production_record",
            )
            lineage = self._services.membership_builder.build_and_register(
                scope=scope,
                artifact=engineered,
                context=context,
                contract=contract,
                confirm_updates_by=confirm_updates_by,
            )
        profiling = self._services.profiler.profile(
            context=context, artifact=ingested, contract=contract
        )
        return PreparedDatasetBundle(
            context, contract, engineered, profiling, lineage, raw, mapping
        )

    def train_model(
        self,
        *,
        csv_path: Path,
        factory_id: UUID,
        process_id: str,
        target_confirmation: TargetConfirmation | None = None,
        explicit_source_units: dict[str, str] | None = None,
        split_config: SplitConfiguration | None = None,
        training_config: TrainingConfiguration | None = None,
        acceptance_policy: AcceptancePolicy | None = None,
        intent: TrainingMode = TrainingMode.INITIAL,
        auto_activate_if_accepted: bool = True,
    ) -> TrainingWorkflowResult:
        prepared = self.prepare_dataset(
            csv_path=csv_path,
            factory_id=factory_id,
            process_id=process_id,
            purpose=DatasetPurpose.TRAINING,
            target_confirmation=target_confirmation,
            explicit_source_units=explicit_source_units,
        )
        return self.train_prepared(
            prepared,
            split_config=split_config,
            training_config=training_config,
            acceptance_policy=acceptance_policy,
            intent=intent,
            auto_activate_if_accepted=auto_activate_if_accepted,
        )

    def train_prepared(
        self,
        prepared: PreparedDatasetBundle,
        *,
        split_config: SplitConfiguration | None = None,
        training_config: TrainingConfiguration | None = None,
        acceptance_policy: AcceptancePolicy | None = None,
        intent: TrainingMode = TrainingMode.INITIAL,
        auto_activate_if_accepted: bool = True,
    ) -> TrainingWorkflowResult:
        parent = prepared.context
        if parent.purpose != DatasetPurpose.TRAINING:
            raise ValueError("Food Waste training requires a TRAINING preview.")
        if prepared.contract != self.get_contract(
            parent.process, prepared.contract.target.confirmation
        ):
            raise ValueError("Training preview does not match the accepted Food Waste contract.")
        if not prepared.contract.target.is_confirmed:
            raise ValueError(
                "Food Waste target is not confirmed and is not eligible for production splitting."
            )
        namespace = uuid5(parent.execution_id, "training")
        context = parent.model_copy(update={"execution_id": namespace})
        scope = self._scope(context.factory_id, context.process)
        snapshot = self.model_registry.get_active_snapshot(scope=scope)
        if intent == TrainingMode.RETRAINING and snapshot.entry is None:
            raise ValueError("Retraining requires an ACTIVE Food Waste model.")
        predecessor = (
            snapshot.entry.version.model_version_id
            if intent == TrainingMode.RETRAINING and snapshot.entry is not None
            else None
        )
        cfg = training_config
        if cfg is None:
            default = default_training_configuration()
            cfg = default.model_copy(
                update={
                    "configuration_id": uuid5(namespace, "configuration"),
                    "candidates": tuple(
                        c.model_copy(update={"candidate_id": uuid5(namespace, f"candidate:{i}")})
                        for i, c in enumerate(default.candidates)
                    ),
                }
            )
        policy = acceptance_policy or AcceptancePolicy(
            policy_id=uuid5(namespace, "acceptance"),
            minimum_improvement_pct=1.0,
            justification="Model must beat baseline MAE by at least 1% on protected test data.",
            created_at=parent.created_at,
        )
        split = split_config or SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=42,
            justification="Temporal holdout for pre-production industrial batch forecasting.",
        )
        command = TrainingCommand(
            intent=TrainingIntent(
                context=context,
                mode=intent,
                requested_by="food_beverage_pipeline",
                reason="Food Waste candidate training",
                previous_model_version_id=predecessor,
            ),
            raw_artifact=prepared.raw_artifact,
            contract=prepared.contract,
            mapping=prepared.mapping,
            split=split,
            configuration=cfg,
            policy=policy,
            expected_active_generation=snapshot.active_generation
            if predecessor is not None
            else None,
        )
        workflow = self._services.workflow()
        checked, _ = workflow.prepare_dataset(
            context=parent,
            raw_artifact=prepared.raw_artifact,
            contract=prepared.contract,
            mapping=prepared.mapping,
        )
        if checked != prepared.engineered_artifact:
            raise RegistryConflictError("Prepared Food Waste artifact disagrees with authority.")
        result = workflow.train(command)
        evaluated = workflow.evaluate_candidate(
            factory_id=context.factory_id,
            training_run_id=result.run.training_run_id,
            contract=prepared.contract,
        )
        entry = evaluated.entry
        if (
            auto_activate_if_accepted
            and intent == TrainingMode.INITIAL
            and evaluated.evaluation.decision == EvaluationDecision.ACCEPTED
            and self.model_registry.get_active(scope=scope) is None
        ):
            entry = workflow.transition(
                ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.FIRST_ACTIVATION,
                    target_model_version_id=entry.version.model_version_id,
                    requested_by="food_beverage_pipeline",
                    reason="Accepted initial Waste candidate",
                )
            )
        return TrainingWorkflowResult(
            prepared,
            evaluated.evaluation.split_manifest,
            result.run,
            evaluated.evaluation,
            entry,
            result.disposition != "trained",
        )

    def promote_model(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        challenger_result: TrainingWorkflowResult,
        active_model_mae: float | None = None,
        minimum_improvement_pct: float = 1.0,
        requested_by: str = "food_beverage_pipeline",
        reason: str = "Challenger outperformed active model on protected test data.",
    ) -> ModelRegistryEntry:
        if active_model_mae is not None:
            raise ValueError("Caller-supplied active_model_mae cannot authorize promotion.")
        scope = self._scope(factory_id, process_id)
        candidate = challenger_result.registry_entry.version
        scope.validate_identity(candidate.identity)
        active = self.model_registry.get_active(scope=scope)
        if active is None:
            raise ValueError("No ACTIVE Food Waste model exists.")
        evaluation = self._services.evaluation_registry.get_authoritative_evaluation(
            factory_id=factory_id, evaluation_id=challenger_result.evaluation.evaluation_id
        )
        comparison = build_promotion_comparison_from_evaluation(
            scope=scope,
            active_model_version_id=active.version.model_version_id,
            challenger_model_version_id=candidate.model_version_id,
            evaluation=evaluation,
        )
        if (
            comparison.improvement_pct is None
            or comparison.improvement_pct < minimum_improvement_pct
        ):
            raise ValueError("Challenger does not meet promotion improvement requirements.")
        return self._services.workflow().transition(
            ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=candidate.model_version_id,
                expected_active_model_version_id=active.version.model_version_id,
                requested_by=requested_by,
                reason=reason,
                comparison=comparison,
            )
        )

    def rollback_model(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        model_version_id: UUID,
        requested_by: str,
        reason: str,
    ) -> ModelRegistryEntry:
        scope = self._scope(factory_id, process_id)
        active = self.model_registry.get_active(scope=scope)
        if active is None:
            raise ValueError("No ACTIVE Food Waste model exists.")
        return self._services.workflow().transition(
            ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.ROLLBACK,
                target_model_version_id=model_version_id,
                expected_active_model_version_id=active.version.model_version_id,
                requested_by=requested_by,
                reason=reason,
            )
        )

    def predict(
        self,
        *,
        csv_path: Path,
        factory_id: UUID,
        process_id: str,
        explicit_source_units: dict[str, str] | None = None,
        target_confirmation: TargetConfirmation | None = None,
    ) -> PredictionBatchResult:
        scope = self._scope(factory_id, process_id)
        active = self.model_registry.get_active(scope=scope)
        if active is None:
            raise ValueError(
                f"No ACTIVE model exists for factory={factory_id}, process={process_id}."
            )
        run, _, _ = self.training_registry.get_authoritative_training_source(
            factory_id=factory_id,
            training_run_id=active.version.training_run_id,
        )
        if run.provenance is None:
            raise RegistryConsistencyError("Active Food Waste training provenance is unavailable.")
        leakage = self.split_registry.get_leakage_validation(
            factory_id=factory_id,
            validation_id=run.provenance.leakage_validation_id,
        )
        registered = leakage.readiness.contract
        contract = self.get_contract(
            process_id,
            target_confirmation or registered.target.confirmation,
        )
        if (
            contract != registered
            or calculate_contract_fingerprint(contract) != active.version.contract_sha256
        ):
            raise RegistryConsistencyError(
                "Active Food Waste model contract authority does not match."
            )
        ctx, raw, mapping = self._raw_request(
            csv_path=csv_path,
            factory_id=factory_id,
            contract=contract,
            purpose=DatasetPurpose.PREDICTION,
            explicit_source_units=explicit_source_units,
            model_version_id=active.version.model_version_id,
        )
        return self._services.workflow().predict(
            context=ctx,
            raw_artifact=raw,
            contract=contract,
            mapping=mapping,
            model=active.version.identity,
        )

    def get_model_info(self, *, factory_id: UUID, process_id: str) -> dict[str, Any]:
        scope = self._scope(factory_id, process_id)
        active = self.model_registry.get_active(scope=scope)
        return {
            "factory_id": str(factory_id),
            "process_id": process_id,
            "dataset_id": self.get_contract(process_id).dataset_id,
            "active_model_version_id": str(active.version.model_version_id) if active else None,
            "active_version_number": active.version.version_number if active else None,
            "registered_versions": [
                {
                    "model_version_id": str(entry.version.model_version_id),
                    "version_number": entry.version.version_number,
                    "status": entry.status.value,
                    "family": entry.version.candidate.family.value,
                }
                for entry in self.model_registry.list_versions(scope=scope)
            ],
        }
