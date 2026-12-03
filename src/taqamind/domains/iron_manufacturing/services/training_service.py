"""Controlled initial training, explicit retraining, promotion, and rollback service."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from taqamind.core.contracts import (
    DatasetContract,
    DatasetPurpose,
    IndustrialTaskContract,
    ValidationReport,
)
from taqamind.core.interfaces.candidates import TrainingRunResult
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.data_access import (
    DataAccessDeniedError,
    ProtectedTestDataProvider,
)
from taqamind.core.interfaces.dataset_registry import (
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import (
    AcceptancePolicy,
    EvaluationDecision,
    FinalEvaluationResult,
)
from taqamind.core.interfaces.leakage import LeakageValidationResult
from taqamind.core.interfaces.ml import (
    DatasetSplitter,
    FinalModelEvaluator,
    LeakageValidator,
    ModelTrainer,
    TrainingReadinessChecker,
)
from taqamind.core.interfaces.model_registry import (
    ModelRegistry,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    PromotionComparison,
    validate_model_transition,
)
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.interfaces.processing import (
    ColumnMapper,
    DataCleaner,
    DataIngestion,
    DataProfiler,
    FeatureEngineer,
    SemanticValidator,
)
from taqamind.core.interfaces.processing_models import ProfilingResult
from taqamind.core.interfaces.readiness import TrainingReadinessResult
from taqamind.core.interfaces.splitting import (
    SplitConfiguration,
    SplitManifest,
    SplitStrategy,
)
from taqamind.core.interfaces.storage import DatasetArtifactStorage, ModelArtifactStorage
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    ModelParameter,
    RegressionMetric,
    TrainingBudget,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    EvaluationRegistry,
    SplitRegistry,
    TrainingIntent,
    TrainingMode,
    TrainingRegistry,
    TrainingReuseKey,
    calculate_split_fingerprint,
)
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.workflow import (
    DatasetPreparationBlocked,
    TrainingCommand,
    _identity,
)
from taqamind.domains.iron_manufacturing._core_compat import (
    calculate_authoritative_contract_sha256,
    resolve_trainer_implementation_sha256,
)
from taqamind.domains.iron_manufacturing.common.hashing import (
    calculate_implementation_sha256,
)
from taqamind.domains.iron_manufacturing.common.normalization import (
    read_bounded_csv_bytes,
)
from taqamind.domains.iron_manufacturing.config import (
    DEFAULT_RANDOM_SEED,
    ZERO_INFLATION_HURDLE_THRESHOLD,
)
from taqamind.domains.iron_manufacturing.services._shared import (
    build_mapping_approval,
    compose_iron_core,
    stage_raw_csv_artifact,
)
from taqamind.domains.iron_manufacturing.services.lineage_service import (
    LineageResolutionSummary,
    build_record_scope,
)


@dataclass(frozen=True)
class TrainingWorkflowOutcome:
    """Structured audit outcome of an initial training or explicit retraining request."""

    status: str  # "succeeded" | "rejected" | "blocked" | "reused"
    mode: TrainingMode
    execution_id: UUID
    source_file_sha256: str
    is_duplicate_source_file: bool
    profiling_result: ProfilingResult | None
    lineage_summary: LineageResolutionSummary | None
    readiness_result: TrainingReadinessResult | None
    split_manifest: SplitManifest | None
    leakage_validation: LeakageValidationResult | None
    training_run: TrainingRunResult | None
    final_evaluation: FinalEvaluationResult | None
    model_entry: ModelRegistryEntry | None
    active_model_entry: ModelRegistryEntry | None
    reused_training_run: bool
    reuse_key_fingerprint: str | None
    validation_report: ValidationReport | None
    blocked_reason: str | None
    promotion_comparison: PromotionComparison | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        eval_dict: dict[str, Any] | None = None
        if self.final_evaluation is not None:
            eval_dict = {
                "evaluation_id": str(self.final_evaluation.evaluation_id),
                "decision": self.final_evaluation.decision.value,
                "baseline_test_mae": round(self.final_evaluation.baseline_mae, 6),
                "selected_test_mae": round(self.final_evaluation.selected_mae, 6),
                "test_improvement_pct": (
                    round(self.final_evaluation.test_improvement_pct, 3)
                    if self.final_evaluation.test_improvement_pct is not None
                    else None
                ),
                "rejection_reasons": list(self.final_evaluation.rejection_reasons),
            }
        return {
            "status": self.status,
            "mode": self.mode.value,
            "execution_id": str(self.execution_id),
            "source_file_sha256": self.source_file_sha256,
            "is_duplicate_source_file": self.is_duplicate_source_file,
            "reused_training_run": self.reused_training_run,
            "reuse_key_fingerprint": self.reuse_key_fingerprint,
            "model_version_id": (
                str(self.model_entry.version.model_version_id) if self.model_entry else None
            ),
            "model_version_number": (
                self.model_entry.version.version_number if self.model_entry else None
            ),
            "model_status": self.model_entry.status.value if self.model_entry else None,
            "selected_family": (
                self.model_entry.version.candidate.family.value if self.model_entry else None
            ),
            "active_model_version_id": (
                str(self.active_model_entry.version.model_version_id)
                if self.active_model_entry
                else None
            ),
            "final_evaluation": eval_dict,
            "blocked_reason": self.blocked_reason,
        }


def build_default_training_configuration(
    *,
    contract: DatasetContract,
    zero_target_fraction: float = 0.0,
    random_seed: int = DEFAULT_RANDOM_SEED,
    include_xgboost: bool = True,
) -> TrainingConfiguration:
    """Select bounded, allowlisted candidates tailored to dataset characteristics."""
    candidates: list[CandidateConfiguration] = [
        CandidateConfiguration(
            family=ModelFamily.DUMMY_REGRESSOR,
            role=CandidateRole.BASELINE,
            parameters=(ModelParameter(name="strategy", value="median"),),
        ),
    ]

    if contract.target.derived_rate is not None:
        denom = contract.get_feature(contract.target.derived_rate.denominator)
        if denom.name in contract.predictor_names and contract.is_available_at_prediction(denom):
            candidates.append(
                CandidateConfiguration(
                    family=ModelFamily.HISTORICAL_RATE,
                    role=CandidateRole.BASELINE,
                    parameters=(),
                )
            )

    candidates.extend(
        [
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="alpha", value=2.0),),
            ),
            CandidateConfiguration(
                family=ModelFamily.ELASTIC_NET,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="alpha", value=0.05),
                    ModelParameter(name="l1_ratio", value=0.4),
                    ModelParameter(name="max_iter", value=2000),
                ),
            ),
            CandidateConfiguration(
                family=ModelFamily.RANDOM_FOREST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=80),
                    ModelParameter(name="max_depth", value=10),
                ),
            ),
            CandidateConfiguration(
                family=ModelFamily.HIST_GRADIENT_BOOSTING,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="max_iter", value=100),
                    ModelParameter(name="max_depth", value=5),
                    ModelParameter(name="learning_rate", value=0.08),
                ),
            ),
        ]
    )

    if include_xgboost:
        candidates.append(
            CandidateConfiguration(
                family=ModelFamily.XGBOOST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=90),
                    ModelParameter(name="max_depth", value=4),
                    ModelParameter(name="learning_rate", value=0.08),
                ),
            )
        )

    if zero_target_fraction >= ZERO_INFLATION_HURDLE_THRESHOLD:
        candidates.append(
            CandidateConfiguration(
                family=ModelFamily.HURDLE_REGRESSION,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="max_iter", value=200),),
            )
        )

    return TrainingConfiguration(
        primary_metric=RegressionMetric.MAE,
        secondary_metrics=(
            RegressionMetric.RMSE,
            RegressionMetric.WAPE,
            RegressionMetric.R2,
        ),
        candidates=tuple(candidates),
        budget=TrainingBudget(
            max_trials=max(12, len(candidates)),
            max_training_seconds=300,
            max_parallel_jobs=1,
            max_memory_mb=2048,
        ),
        random_seed=random_seed,
        justification=(
            "Controlled bounded candidate search comparing dummy/rate baselines against "
            "linear and tree-based regressors (plus hurdle model when zero-inflated)."
        ),
    )


def build_default_split_configuration(
    contract: DatasetContract,
    *,
    random_seed: int = DEFAULT_RANDOM_SEED,
) -> SplitConfiguration:
    """Choose default leakage-safe splitting strategy for the contract."""
    if contract.time_column and contract.grouping_columns:
        return SplitConfiguration(
            strategy=SplitStrategy.GROUP_TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=random_seed,
            justification=(
                "Combined chronological group-temporal split prevents order/supplier leakage "
                "and temporal look-ahead."
            ),
        )
    if contract.time_column:
        return SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=random_seed,
            justification="Chronological temporal split prevents future look-ahead.",
        )
    if contract.grouping_columns:
        return SplitConfiguration(
            strategy=SplitStrategy.GROUP,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=random_seed,
            justification="Group-disjoint split prevents dependent industrial batch leakage.",
        )
    return SplitConfiguration(
        strategy=SplitStrategy.RANDOM,
        train_ratio=0.70,
        validation_ratio=0.15,
        test_ratio=0.15,
        random_seed=random_seed,
        justification="Fallback random split because no time or grouping columns are declared.",
    )


class IronTrainingService:
    """Orchestrates initial training, retraining, promotion, and rollback via Shared Core."""

    def __init__(
        self,
        *,
        core: CorePlatformServices | None = None,
        dataset_storage: DatasetArtifactStorage,
        model_storage: ModelArtifactStorage,
        dataset_registry: DatasetRegistry,
        lineage_registry: RecordLineageRegistry,
        split_registry: SplitRegistry,
        training_registry: TrainingRegistry,
        evaluation_registry: EvaluationRegistry,
        model_registry: ModelRegistry,
        test_data_provider: ProtectedTestDataProvider,
        evaluator_factory: Callable[[DatasetContract], FinalModelEvaluator],
        ingestion: DataIngestion,
        profiler: DataProfiler,
        column_mapper: ColumnMapper,
        semantic_validator: SemanticValidator,
        data_cleaner: DataCleaner,
        feature_engineer: FeatureEngineer,
        readiness_checker: TrainingReadinessChecker,
        splitter: DatasetSplitter,
        leakage_validator: LeakageValidator,
        model_trainer: ModelTrainer,
        membership_builder: Any = None,
        column_overrides: dict[str, str] | None = None,
        unit_overrides: dict[str, str] | None = None,
    ) -> None:
        self._core = core
        self._dataset_storage = dataset_storage
        self._model_storage = model_storage
        self._dataset_registry = dataset_registry
        self._lineage_registry = lineage_registry
        self._split_registry = split_registry
        self._training_registry = training_registry
        self._evaluation_registry = evaluation_registry
        self._model_registry = model_registry
        self._test_data_provider = test_data_provider
        self._evaluator_factory = evaluator_factory
        self._ingestion = ingestion
        self._profiler = profiler
        self._column_mapper = column_mapper
        self._semantic_validator = semantic_validator
        self._data_cleaner = data_cleaner
        self._feature_engineer = feature_engineer
        self._readiness_checker = readiness_checker
        self._splitter = splitter
        self._leakage_validator = leakage_validator
        self._model_trainer = model_trainer
        self._membership_builder = membership_builder
        self._column_overrides = dict(column_overrides or {})
        self._unit_overrides = dict(unit_overrides or {})

    def _compose(self, process_id: str) -> CorePlatformServices:
        if self._core is None:
            raise RuntimeError(
                "Shared CorePlatformServices is required for training orchestration."
            )
        return compose_iron_core(self._core, process_id)

    def run_training(
        self,
        *,
        factory_id: UUID,
        task: IndustrialTaskContract,
        csv_path: Path | str,
        mode: TrainingMode,
        requested_by: str,
        reason: str,
        approved_by: str = "factory_engineer",
        confirm_all_proposed_mappings: bool = True,
        confirmed_source_columns: tuple[str, ...] = (),
        split_configuration: SplitConfiguration | None = None,
        training_configuration: TrainingConfiguration | None = None,
        acceptance_policy: AcceptancePolicy | None = None,
        allow_confirmed_corrections: bool = False,
        correction_reason: str | None = None,
        auto_activate_first: bool = True,
    ) -> TrainingWorkflowOutcome:
        """Execute controlled training and evaluation through Shared Core authorities."""
        _ = (allow_confirmed_corrections, correction_reason)
        contract: DatasetContract = task.dataset_contract
        scope = ModelScope(
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            task_id=task.task_id,
        )
        snapshot = self._model_registry.get_active_snapshot(scope=scope)
        current_active = snapshot.entry

        if mode == TrainingMode.INITIAL and current_active is not None:
            raise ValueError(
                "An active model already exists for this factory/process/task; "
                "explicit RETRAINING mode is required instead of overwriting active model."
            )
        if mode == TrainingMode.RETRAINING and current_active is None:
            raise ValueError(
                "Retraining requires an existing active model version; run INITIAL first."
            )

        composed = self._compose(contract.process)
        workflow = composed.workflow()
        raw_bytes = read_bounded_csv_bytes(csv_path)

        preview_ctx = PipelineContext.from_task(
            factory_id=factory_id,
            dataset_revision_id=uuid4(),
            task=task,
            purpose=DatasetPurpose.TRAINING,
        )
        raw_preview, source_sha = stage_raw_csv_artifact(
            composed.dataset_storage,
            factory_id=factory_id,
            context=preview_ctx,
            raw_bytes=raw_bytes,
        )
        reg_preview = composed.dataset_registry.register(
            factory_id=factory_id, artifact=raw_preview
        )
        is_dup_file = reg_preview.has_matching_source

        approval = build_mapping_approval(
            raw_bytes=raw_bytes,
            contract=contract,
            purpose=DatasetPurpose.TRAINING,
            approved_by=approved_by,
            confirm_all_proposed_mappings=confirm_all_proposed_mappings,
            confirmed_source_columns=confirmed_source_columns,
            column_overrides=self._column_overrides,
            unit_overrides=self._unit_overrides,
        )

        def _blocked(
            reason_msg: str,
            *,
            exec_id: UUID | None = None,
            report: ValidationReport | None = None,
            prof: ProfilingResult | None = None,
            lin: LineageResolutionSummary | None = None,
            readiness: TrainingReadinessResult | None = None,
            manifest: SplitManifest | None = None,
            leak: LeakageValidationResult | None = None,
        ) -> TrainingWorkflowOutcome:
            return TrainingWorkflowOutcome(
                status="blocked",
                mode=mode,
                execution_id=exec_id or preview_ctx.execution_id,
                source_file_sha256=source_sha,
                is_duplicate_source_file=is_dup_file,
                profiling_result=prof,
                lineage_summary=lin,
                readiness_result=readiness,
                split_manifest=manifest,
                leakage_validation=leak,
                training_run=None,
                final_evaluation=None,
                model_entry=None,
                active_model_entry=current_active,
                reused_training_run=False,
                reuse_key_fingerprint=None,
                validation_report=report,
                blocked_reason=reason_msg,
            )

        try:
            engineered_preview, preview_mem = workflow.prepare_dataset(
                context=preview_ctx,
                raw_artifact=raw_preview,
                contract=contract,
                mapping=approval,
                register_lineage=True,
            )
        except (DatasetPreparationBlocked, ValueError) as exc:
            report = exc.result.report if isinstance(exc, DatasetPreparationBlocked) else None
            msg = (
                exc.result.error.message
                if isinstance(exc, DatasetPreparationBlocked) and exc.result.error
                else str(exc)
            )
            return _blocked(msg, report=report)

        ingested_preview = composed.dataset_registry.get(
            factory_id=factory_id,
            dataset_revision_id=_identity(preview_ctx, "ingested"),
        )
        prof_res = composed.profiler.profile(
            context=preview_ctx,
            artifact=ingested_preview,
            contract=contract,
        ).profile

        rec_scope = build_record_scope(preview_ctx)
        preview_manifest = composed.lineage_registry.get_membership(
            scope=rec_scope,
            dataset_revision_id=engineered_preview.metadata.revision_id,
        )
        preview_lin = LineageResolutionSummary(
            manifest=preview_manifest,
            new_records=preview_mem.new_records if preview_mem else 0,
            exact_matches=(
                preview_manifest.unique_record_count
                - (preview_mem.new_records if preview_mem else 0)
            ),
            corrected_records=0,
            unverified_or_ambiguous=0,
            row_match_statuses=(),
            conflicts=(),
        )

        readiness = composed.readiness_checker.assess(
            context=preview_ctx,
            artifact=engineered_preview,
            contract=contract,
        )
        if not readiness.eligible_for_split:
            return _blocked(
                "Training readiness gate blocked execution.",
                report=readiness.result.report,
                prof=prof_res,
                lin=preview_lin,
                readiness=readiness,
            )

        split_cfg = split_configuration or build_default_split_configuration(contract)
        population = (
            workflow.inspect_training_population(
                preview_context=preview_ctx,
                engineered_artifact=engineered_preview,
                contract=contract,
                split=split_cfg,
            )
            if training_configuration is None
            else None
        )
        train_cfg = training_configuration or build_default_training_configuration(
            contract=contract,
            zero_target_fraction=population.zero_target_fraction if population is not None else 0.0,
        )
        policy = acceptance_policy or AcceptancePolicy(
            minimum_improvement_pct=5.0,
            justification="Controlled Iron V1 Waste evaluation policy requiring >=5% MAE gain.",
            created_at=datetime.now(UTC) - timedelta(seconds=1),
        )

        train_ctx = PipelineContext.from_task(
            factory_id=factory_id,
            dataset_revision_id=uuid4(),
            task=task,
            purpose=DatasetPurpose.TRAINING,
        )
        raw_train, _ = stage_raw_csv_artifact(
            composed.dataset_storage,
            factory_id=factory_id,
            context=train_ctx,
            raw_bytes=raw_bytes,
        )
        intent = TrainingIntent(
            context=train_ctx,
            mode=mode,
            requested_by=requested_by,
            reason=reason,
            previous_model_version_id=(
                current_active.version.model_version_id
                if mode == TrainingMode.RETRAINING and current_active is not None
                else None
            ),
        )
        command = TrainingCommand(
            intent=intent,
            raw_artifact=raw_train,
            contract=contract,
            mapping=approval,
            split=split_cfg,
            configuration=train_cfg,
            policy=policy,
            expected_active_generation=(
                snapshot.active_generation if mode == TrainingMode.RETRAINING else None
            ),
        )

        try:
            workflow_res = workflow.train(command, training_population=population)
        except ValueError as exc:
            try:
                leak = composed.split_registry.get_leakage_validation(
                    factory_id=factory_id,
                    validation_id=_identity(train_ctx, "leakage"),
                )
                split_manifest = composed.split_registry.get_split(
                    factory_id=factory_id,
                    split_id=_identity(train_ctx, "split"),
                )
            except (RegistryNotFoundError, RegistryConsistencyError, RegistryConflictError):
                return _blocked(
                    str(exc),
                    exec_id=train_ctx.execution_id,
                    prof=prof_res,
                    lin=preview_lin,
                    readiness=readiness,
                )
            leak_readiness = readiness
            try:
                leak_eng = composed.dataset_registry.get(
                    factory_id=factory_id,
                    dataset_revision_id=split_manifest.dataset_revision_id,
                )
                leak_readiness = composed.readiness_checker.assess(
                    context=train_ctx,
                    artifact=leak_eng,
                    contract=contract,
                )
            except (RegistryNotFoundError, RegistryConsistencyError, ValueError):
                pass
            return _blocked(
                "Leakage validation failed; production training blocked.",
                exec_id=train_ctx.execution_id,
                report=leak.report,
                prof=prof_res,
                lin=preview_lin,
                readiness=leak_readiness,
                manifest=split_manifest,
                leak=leak,
            )

        train_run = workflow_res.run
        split_id = train_run.development_split.split_id
        split_manifest = composed.split_registry.get_split(
            factory_id=factory_id,
            split_id=split_id,
        )
        leak_val: LeakageValidationResult | None = None
        try:
            leak_val = composed.split_registry.get_leakage_validation(
                factory_id=factory_id,
                validation_id=_identity(train_run.development_split.context, "leakage"),
            )
        except RegistryNotFoundError:
            leak_val = None

        train_membership = composed.lineage_registry.get_membership(
            scope=build_record_scope(train_run.development_split.context),
            dataset_revision_id=split_manifest.dataset_revision_id,
        )
        train_eng_artifact = composed.dataset_registry.get(
            factory_id=factory_id,
            dataset_revision_id=split_manifest.dataset_revision_id,
        )
        train_readiness = composed.readiness_checker.assess(
            context=train_run.development_split.context,
            artifact=train_eng_artifact,
            contract=contract,
        )
        train_lin = LineageResolutionSummary(
            manifest=train_membership,
            new_records=preview_mem.new_records if preview_mem else 0,
            exact_matches=(
                train_membership.unique_record_count
                - (preview_mem.new_records if preview_mem else 0)
            ),
            corrected_records=0,
            unverified_or_ambiguous=0,
            row_match_statuses=(),
            conflicts=(),
        )

        prep_sha256 = build_preparation_descriptor(composed).canonical_sha256
        contract_sha = calculate_authoritative_contract_sha256(contract)
        impl_sha = resolve_trainer_implementation_sha256(
            composed.trainer,
            legacy_fallback_fn=calculate_implementation_sha256,
        )
        split_sha = calculate_split_fingerprint(split_manifest, train_membership)
        cfg_sha = composed.trainer.configuration_fingerprint(train_run.configuration, policy)
        reuse_key = TrainingReuseKey.from_intent(
            intent=intent,
            dataset_content_sha256=train_eng_artifact.reference.content_sha256,
            contract_sha256=contract_sha,
            split_sha256=split_sha,
            training_configuration_sha256=cfg_sha,
            implementation_sha256=impl_sha,
            preparation_semantic_sha256=prep_sha256,
        )

        if workflow_res.disposition == "reused":
            return TrainingWorkflowOutcome(
                status="reused",
                mode=mode,
                execution_id=train_run.development_split.context.execution_id,
                source_file_sha256=source_sha,
                is_duplicate_source_file=is_dup_file,
                profiling_result=prof_res,
                lineage_summary=train_lin,
                readiness_result=train_readiness,
                split_manifest=split_manifest,
                leakage_validation=leak_val,
                training_run=train_run,
                final_evaluation=None,
                model_entry=None,
                active_model_entry=current_active,
                reused_training_run=True,
                reuse_key_fingerprint=reuse_key.fingerprint,
                validation_report=leak_val.report if leak_val else None,
                blocked_reason=None,
            )

        if not train_run.eligible_for_final_evaluation:
            return TrainingWorkflowOutcome(
                status="rejected",
                mode=mode,
                execution_id=train_ctx.execution_id,
                source_file_sha256=source_sha,
                is_duplicate_source_file=is_dup_file,
                profiling_result=prof_res,
                lineage_summary=train_lin,
                readiness_result=train_readiness,
                split_manifest=split_manifest,
                leakage_validation=leak_val,
                training_run=train_run,
                final_evaluation=None,
                model_entry=None,
                active_model_entry=current_active,
                reused_training_run=False,
                reuse_key_fingerprint=reuse_key.fingerprint,
                validation_report=leak_val.report if leak_val else None,
                blocked_reason=(
                    "No challenger outperformed the best baseline on development validation data."
                ),
            )

        evaluated = workflow.evaluate_candidate(
            factory_id=factory_id,
            training_run_id=train_run.training_run_id,
            contract=contract,
        )
        final_eval = evaluated.evaluation
        final_entry = evaluated.entry
        active_after = current_active

        if (
            mode == TrainingMode.INITIAL
            and auto_activate_first
            and final_entry.status == ModelStatus.VALIDATED
            and current_active is None
        ):
            activation_req = ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=final_entry.version.model_version_id,
                requested_by=requested_by,
                reason="Initial validated model activation after passing protected evaluation.",
            )
            final_entry = workflow.transition(activation_req)
            active_after = final_entry

        outcome_status = (
            "succeeded" if final_eval.decision == EvaluationDecision.ACCEPTED else "rejected"
        )
        return TrainingWorkflowOutcome(
            status=outcome_status,
            mode=mode,
            execution_id=train_ctx.execution_id,
            source_file_sha256=source_sha,
            is_duplicate_source_file=is_dup_file,
            profiling_result=prof_res,
            lineage_summary=train_lin,
            readiness_result=train_readiness,
            split_manifest=split_manifest,
            leakage_validation=leak_val,
            training_run=train_run,
            final_evaluation=final_eval,
            model_entry=final_entry,
            active_model_entry=active_after,
            reused_training_run=False,
            reuse_key_fingerprint=reuse_key.fingerprint,
            validation_report=leak_val.report if leak_val else None,
            blocked_reason=(
                None
                if outcome_status == "succeeded"
                else f"Model rejected by acceptance policy: {final_eval.rejection_reasons}"
            ),
            promotion_comparison=None,
        )

    def _compare_active_vs_challenger_on_test(
        self,
        *,
        scope: ModelScope,
        active_entry: ModelRegistryEntry,
        challenger_entry: ModelRegistryEntry,
        manifest: SplitManifest,
        eng_df: Any,
        lineage_summary: LineageResolutionSummary,
        contract: DatasetContract,
        minimum_improvement_pct: float,
    ) -> PromotionComparison:
        """Blocked legacy helper (IR-R10 / CIR-IRON-005)."""
        _ = (
            scope,
            active_entry,
            challenger_entry,
            manifest,
            eng_df,
            lineage_summary,
            contract,
            minimum_improvement_pct,
        )
        raise DataAccessDeniedError(
            "DIRECT_PROTECTED_TEST_ACCESS_BLOCKED: Direct slicing of protected test rows "
            "outside ProtectedTestDataProvider is prohibited (IR-R10 / CIR-IRON-005)."
        )

    def promote_model(
        self,
        *,
        scope: ModelScope,
        target_model_version_id: UUID,
        comparison: PromotionComparison | None = None,
        requested_by: str,
        reason: str,
    ) -> ModelRegistryEntry:
        """Reject caller-fabricated PromotionComparison; defer replacement authority to Core."""
        active = self._model_registry.get_active(scope=scope)
        if active is None:
            raise ValueError("Cannot promote without an existing active model.")
        if comparison is None:
            raise ValueError(
                "Replacement promotion requires an approved PromotionComparison with verified "
                "active-vs-challenger evaluation provenance (IR-C01 / CIR-IRON-005)."
            )
        if not isinstance(comparison, PromotionComparison):
            raise ValueError("comparison must be a valid PromotionComparison instance.")

        target = self._model_registry.get(
            scope=scope,
            model_version_id=target_model_version_id,
        )
        req = ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=target_model_version_id,
            expected_active_model_version_id=active.version.model_version_id,
            requested_by=requested_by,
            reason=reason,
            comparison=comparison,
        )
        validate_model_transition(request=req, target=target, active=active)
        raise DataAccessDeniedError(
            "PROMOTION_AUTHORITY_UNAVAILABLE: Caller-supplied PromotionComparison lacks "
            "verified Core active-vs-challenger evaluation provenance (IR-C01 / CIR-IRON-005). "
            "Replacement promotion cannot proceed without verified Core evaluation provenance; "
            "the current ACTIVE model has been preserved."
        )

    def rollback_model(
        self,
        *,
        scope: ModelScope,
        target_archived_version_id: UUID,
        requested_by: str,
        reason: str,
    ) -> ModelRegistryEntry:
        """Delegate explicit rollback to Core model registry / workflow transition."""
        active = self._model_registry.get_active(scope=scope)
        if active is None:
            raise ValueError("Cannot rollback without an existing active model.")
        req = ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.ROLLBACK,
            target_model_version_id=target_archived_version_id,
            expected_active_model_version_id=active.version.model_version_id,
            requested_by=requested_by,
            reason=reason,
        )
        if self._core is not None:
            return self._core.workflow().transition(req)
        return self._model_registry.transition(request=req)
