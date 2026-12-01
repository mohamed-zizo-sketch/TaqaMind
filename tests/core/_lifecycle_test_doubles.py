"""File-backed test double registries for unit tests exercising LocalModelRegistry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from taqamind.core.contracts.dataset import DatasetPurpose
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.candidates import (
    CandidateModelReference,
    CandidateResult,
    CandidateStatus,
    StageTiming,
    TrainingExecutionProvenance,
    TrainingRunResult,
    ValidationMetric,
)
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset_registry import RegistryNotFoundError
from taqamind.core.interfaces.evaluation import (
    AcceptancePolicy,
    ActiveComparisonEvidence,
    EvaluationCoverage,
    EvaluationEvidence,
    FinalEvaluationResult,
    FrozenModelSelection,
    SelectionAuthority,
    TestMetricResult,
)
from taqamind.core.interfaces.model_registry import (
    ModelRegistryEntry,
    ModelScope,
    ModelVersion,
    PromotionComparison,
    build_promotion_comparison_from_evaluation,
)
from taqamind.core.interfaces.splitting import (
    SplitConfiguration,
    SplitManifest,
    SplitPartition,
    SplitRole,
    SplitStrategy,
)
from taqamind.core.interfaces.storage import ModelArtifactStorage
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    DevelopmentSplit,
    ModelFamily,
    RegressionMetric,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    AuthoritativeEvaluationReader,
    TrainingIntent,
    TrainingMode,
    TrainingRegistry,
    TrainingReuseKey,
    canonical_record_fingerprint,
)
from taqamind.core.registry import LocalModelRegistry
from taqamind.core.registry._json_store import atomic_write_text, dump_json_model, load_json_model


def _sha(label: str) -> str:
    return calculate_bytes_sha256(label.encode("utf-8"))


def _metrics(mae: float) -> tuple[ValidationMetric, ...]:
    return (
        ValidationMetric(metric=RegressionMetric.MAE, value=mae),
        ValidationMetric(metric=RegressionMetric.RMSE, value=mae + 0.5),
        ValidationMetric(metric=RegressionMetric.WAPE, value=10.0),
        ValidationMetric(metric=RegressionMetric.R2, value=0.8),
    )


class FileBackedAuthorityDouble(TrainingRegistry, AuthoritativeEvaluationReader):
    """Disk-backed test double implementing TrainingRegistry and AuthoritativeEvaluationReader."""

    def __init__(self, root_dir: Path) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)

    def _run_path(self, factory_id: UUID, training_run_id: UUID) -> Path:
        return self._root / str(factory_id) / "runs" / f"{training_run_id}.json"

    def _eval_path(self, factory_id: UUID, evaluation_id: UUID) -> Path:
        return self._root / str(factory_id) / "evals" / f"{evaluation_id}.json"

    def _source_path(self, factory_id: UUID, training_run_id: UUID) -> Path:
        return self._root / str(factory_id) / "sources" / f"{training_run_id}.json"

    def register_intent(self, *, factory_id: UUID, intent: TrainingIntent, **kwargs) -> None:
        return None

    def find_reusable_result(self, *, key: TrainingReuseKey) -> TrainingRunResult | None:
        return None

    def register_result(
        self, *, factory_id: UUID, key: TrainingReuseKey, result: TrainingRunResult
    ) -> None:
        atomic_write_text(
            self._run_path(factory_id, result.training_run_id), dump_json_model(result)
        )

    def get_result(self, *, factory_id: UUID, training_run_id: UUID) -> TrainingRunResult:
        path = self._run_path(factory_id, training_run_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Training run '{training_run_id}' not found.")
        return load_json_model(path, TrainingRunResult)

    def get_authoritative_training_source(
        self, *, factory_id: UUID, training_run_id: UUID
    ) -> tuple[TrainingRunResult, TrainingIntent, AcceptancePolicy]:
        import json

        run = self.get_result(factory_id=factory_id, training_run_id=training_run_id)
        src_path = self._source_path(factory_id, training_run_id)
        if not src_path.is_file():
            raise RegistryNotFoundError(f"Training source '{training_run_id}' not found.")
        payload = json.loads(src_path.read_text(encoding="utf-8"))
        intent = TrainingIntent.model_validate(payload["intent"])
        policy = AcceptancePolicy.model_validate(payload["policy"])
        return run, intent, policy

    def get_authoritative_evaluation(
        self, *, factory_id: UUID, evaluation_id: UUID
    ) -> FinalEvaluationResult:
        path = self._eval_path(factory_id, evaluation_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Evaluation '{evaluation_id}' not found.")
        return load_json_model(path, FinalEvaluationResult)

    def get_evaluation(self, *, factory_id: UUID, evaluation_id: UUID) -> FinalEvaluationResult:
        return self.get_authoritative_evaluation(factory_id=factory_id, evaluation_id=evaluation_id)

    def issue_version_and_evaluation(
        self,
        *,
        version: ModelVersion,
        baseline_mae: float = 10.0,
        challenger_mae: float = 1.0,
        active_entry: ModelRegistryEntry | None = None,
        active_generation: int = 0,
        active_mae: float = 2.0,
        minimum_improvement_pct: float = 1.0,
    ) -> FinalEvaluationResult:
        """Persist matching training run and FinalEvaluationResult for a ModelVersion."""
        t_ref = version.created_at
        policy_time = t_ref - timedelta(minutes=10)
        ctx_time = t_ref - timedelta(minutes=8)
        train_start = t_ref - timedelta(minutes=6)
        train_end = t_ref - timedelta(minutes=4)
        sel_time = t_ref - timedelta(minutes=2)
        eval_start = t_ref
        eval_end = max(t_ref, datetime.now(UTC))

        ctx = PipelineContext(
            factory_id=version.identity.factory_id,
            execution_id=version.artifact.execution_id,
            dataset_revision_id=version.training_dataset_revision_id,
            domain=version.identity.domain,
            process=version.identity.process,
            task_id=version.identity.task_id,
            dataset_id=version.identity.dataset_id,
            contract_version=version.identity.contract_version,
            task_version=version.identity.task_version,
            target_version=version.identity.target_version,
            purpose=DatasetPurpose.TRAINING,
            created_at=ctx_time,
        )
        train_ids = tuple(uuid4() for _ in range(7))
        val_ids = tuple(uuid4() for _ in range(2))
        test_ids = tuple(uuid4() for _ in range(2))
        manifest = SplitManifest(
            split_id=version.split_id,
            dataset_revision_id=version.training_dataset_revision_id,
            context=ctx,
            configuration=SplitConfiguration(
                strategy=SplitStrategy.GROUP_TEMPORAL,
                train_ratio=0.70,
                validation_ratio=0.15,
                test_ratio=0.15,
                random_seed=42,
                justification="Synthetic unit test split.",
            ),
            train=SplitPartition(role=SplitRole.TRAIN, record_ids=train_ids),
            validation=SplitPartition(role=SplitRole.VALIDATION, record_ids=val_ids),
            test=SplitPartition(role=SplitRole.TEST, record_ids=test_ids),
        )
        development = DevelopmentSplit.from_manifest(manifest)

        baseline_cfg = CandidateConfiguration(
            family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE
        )
        challenger_cfg = version.candidate
        config = TrainingConfiguration(
            candidates=(baseline_cfg, challenger_cfg),
            justification="Synthetic unit test configuration.",
        )

        base_ref = CandidateModelReference(
            factory_id=version.identity.factory_id,
            execution_id=version.artifact.execution_id,
            candidate_id=baseline_cfg.candidate_id,
            content_sha256=_sha(f"baseline:{baseline_cfg.candidate_id}"),
            size_bytes=16,
        )
        base_res = CandidateResult(
            candidate_id=baseline_cfg.candidate_id,
            status=CandidateStatus.SUCCEEDED,
            validation_metrics=_metrics(max(baseline_mae, 10.0)),
            evaluated_row_count=development.validation.row_count,
            model_reference=base_ref,
            timing=StageTiming(started_at=train_start, finished_at=train_end),
        )
        chal_res = CandidateResult(
            candidate_id=challenger_cfg.candidate_id,
            status=CandidateStatus.SUCCEEDED,
            validation_metrics=_metrics(1.0),
            evaluated_row_count=development.validation.row_count,
            model_reference=version.artifact,
            timing=StageTiming(started_at=train_start, finished_at=train_end),
        )
        policy = AcceptancePolicy(
            minimum_improvement_pct=minimum_improvement_pct,
            justification="Synthetic test acceptance policy.",
            created_at=policy_time,
        )
        intent = TrainingIntent(
            context=ctx,
            mode=(
                TrainingMode.INITIAL
                if version.previous_model_version_id is None
                else TrainingMode.RETRAINING
            ),
            requested_by="test-double",
            reason="Synthetic unit test training intent.",
            previous_model_version_id=version.previous_model_version_id,
        )
        provenance = TrainingExecutionProvenance(
            execution_id=ctx.execution_id,
            split_id=version.split_id,
            dataset_revision_id=version.training_dataset_revision_id,
            leakage_validation_id=uuid4(),
            contract_sha256=version.contract_sha256,
            acceptance_policy_sha256=canonical_record_fingerprint(policy),
            policy_minimum_improvement_pct=policy.minimum_improvement_pct,
            training_configuration_sha256=_sha(f"cfg:{version.training_run_id}"),
            implementation_sha256=version.implementation_sha256,
        )
        run = TrainingRunResult(
            training_run_id=version.training_run_id,
            configuration=config,
            development_split=development,
            results=(base_res, chal_res),
            provenance=provenance,
        )
        import json

        atomic_write_text(
            self._run_path(version.identity.factory_id, run.training_run_id),
            dump_json_model(run),
        )
        atomic_write_text(
            self._source_path(version.identity.factory_id, run.training_run_id),
            json.dumps(
                {
                    "intent": intent.model_dump(mode="json"),
                    "policy": policy.model_dump(mode="json"),
                },
                indent=2,
            ),
        )

        authority = SelectionAuthority(
            training_sha256=canonical_record_fingerprint(run),
            intent_sha256=canonical_record_fingerprint(intent),
            policy_sha256=canonical_record_fingerprint(policy),
            contract_sha256=version.contract_sha256,
            split_sha256=_sha(f"split:{version.split_id}"),
            membership_sha256=_sha(f"mem:{version.split_id}"),
            dataset_sha256=_sha(f"ds:{version.training_dataset_revision_id}"),
            cohort_sha256=_sha(f"cohort:{version.split_id}"),
            target_name=version.feature_specification.target_name,
            target_unit=version.feature_specification.target_unit,
        )
        selection = FrozenModelSelection(
            selection_id=version.selection_id,
            authority=authority,
            training_run=run,
            policy=policy,
            baseline_candidate_id=baseline_cfg.candidate_id,
            selected_candidate_id=challenger_cfg.candidate_id,
            selected_at=sel_time,
        )
        if active_entry is not None:
            assert active_entry.evaluation_id is not None
            active_cmp = ActiveComparisonEvidence(
                model_version_id=active_entry.version.model_version_id,
                source_evaluation_id=active_entry.evaluation_id,
                active_generation=active_generation,
                artifact_id=active_entry.version.artifact.artifact_id,
                artifact_sha256=active_entry.version.artifact.content_sha256,
                artifact_size_bytes=active_entry.version.artifact.size_bytes,
                result=TestMetricResult(
                    candidate_id=active_entry.version.candidate.candidate_id,
                    model_artifact_id=active_entry.version.artifact.artifact_id,
                    record_ids=test_ids,
                    metrics=_metrics(active_mae),
                ),
            )
        else:
            active_cmp = ActiveComparisonEvidence(unavailable_reason="NO_ACTIVE_MODEL")

        coverage = EvaluationCoverage(
            rows=len(test_ids),
            records=len(test_ids),
            record_versions=len(test_ids),
            positive_targets=len(test_ids),
            zero_targets=0,
            negative_targets=0,
        )
        evidence = EvaluationEvidence(
            reservation_id=uuid4(),
            selection_sha256=_sha(f"sel:{selection.selection_id}"),
            projection_sha256=_sha(f"proj:{selection.selection_id}"),
            exposed_at=eval_start,
            coverage=coverage,
            active=active_cmp,
        )
        eval_result = FinalEvaluationResult(
            selection=selection,
            split_manifest=manifest,
            baseline_result=TestMetricResult(
                candidate_id=baseline_cfg.candidate_id,
                model_artifact_id=base_ref.artifact_id,
                record_ids=test_ids,
                metrics=_metrics(baseline_mae),
            ),
            selected_result=TestMetricResult(
                candidate_id=challenger_cfg.candidate_id,
                model_artifact_id=version.artifact.artifact_id,
                record_ids=test_ids,
                metrics=_metrics(challenger_mae),
            ),
            timing=StageTiming(started_at=eval_start, finished_at=eval_end),
            evidence=evidence,
        )
        atomic_write_text(
            self._eval_path(version.identity.factory_id, eval_result.evaluation_id),
            dump_json_model(eval_result),
        )
        return eval_result


def create_test_model_registry(
    *,
    root_dir: Path,
    model_storage: ModelArtifactStorage,
    authority_dir: Path | None = None,
) -> tuple[LocalModelRegistry, FileBackedAuthorityDouble]:
    """Build a LocalModelRegistry wired with an explicit disk-backed test authority."""
    auth = FileBackedAuthorityDouble(authority_dir or (root_dir.parent / ".test_authority"))
    reg = LocalModelRegistry(
        root_dir=root_dir,
        model_storage=model_storage,
        evaluation_registry=auth,
        training_registry=auth,
    )
    return reg, auth


def register_and_validate_with_double(
    *,
    reg: LocalModelRegistry,
    auth: FileBackedAuthorityDouble,
    scope: ModelScope,
    version: ModelVersion,
    baseline_mae: float = 10.0,
    challenger_mae: float = 1.0,
    active_entry: ModelRegistryEntry | None = None,
    active_generation: int = 0,
    active_mae: float = 2.0,
) -> tuple[ModelRegistryEntry, FinalEvaluationResult]:
    """Register a synthetic version and apply authoritative test-double evaluation."""
    eval_result = auth.issue_version_and_evaluation(
        version=version,
        baseline_mae=baseline_mae,
        challenger_mae=challenger_mae,
        active_entry=active_entry,
        active_generation=active_generation,
        active_mae=active_mae,
    )
    reg.register_candidate(scope=scope, version=version)
    validated = reg.apply_evaluation(
        scope=scope,
        model_version_id=version.model_version_id,
        evaluation=eval_result,
    )
    return validated, eval_result


def promotion_comparison(
    *,
    scope: ModelScope,
    active_entry: ModelRegistryEntry,
    challenger_entry: ModelRegistryEntry,
    evaluation: FinalEvaluationResult,
) -> PromotionComparison:
    return build_promotion_comparison_from_evaluation(
        scope=scope,
        active_model_version_id=active_entry.version.model_version_id,
        challenger_model_version_id=challenger_entry.version.model_version_id,
        evaluation=evaluation,
    )
