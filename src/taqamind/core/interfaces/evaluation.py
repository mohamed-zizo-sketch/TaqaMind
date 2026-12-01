"""Protected final evaluation contracts for industrial regression."""

from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from taqamind.core.contracts.feature import NonEmptyString
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.candidates import (
    TrainingRunResult,
    ValidationMetric,
)
from taqamind.core.interfaces.results import StageTiming
from taqamind.core.interfaces.splitting import SplitManifest
from taqamind.core.interfaces.training import (
    DevelopmentSplit,
    RegressionMetric,
)


class EvaluationDecision(StrEnum):
    """Final model evaluation decision."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"


class AcceptancePolicy(BaseModel):
    """Predefined acceptance requirements for regression models."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
    )

    policy_id: UUID = Field(default_factory=uuid4)

    minimum_improvement_pct: float = Field(
        gt=0,
        le=100,
    )

    maximum_test_mae: float | None = Field(
        default=None,
        gt=0,
    )

    justification: NonEmptyString

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )

    @model_validator(mode="after")
    def validate_policy(self) -> Self:
        if self.created_at.utcoffset() is None:
            raise ValueError("Policy timestamp must be timezone-aware.")

        return self


class SelectionAuthority(BaseModel):
    """Versioned identity of the registered freeze."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    ranking_protocol: Literal["wp06_validation_mae_schedule"] = "wp06_validation_mae_schedule"
    training_sha256: SHA256Digest
    intent_sha256: SHA256Digest
    policy_sha256: SHA256Digest
    contract_sha256: SHA256Digest
    split_sha256: SHA256Digest
    membership_sha256: SHA256Digest
    dataset_sha256: SHA256Digest
    cohort_sha256: SHA256Digest
    target_name: NonEmptyString
    target_unit: NonEmptyString | None = None


class FrozenModelSelection(BaseModel):
    """Model selection fixed before protected test evaluation."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    selection_id: UUID = Field(default_factory=uuid4)

    authority: SelectionAuthority | None = None
    training_run: TrainingRunResult

    policy: AcceptancePolicy

    baseline_candidate_id: UUID

    selected_candidate_id: UUID

    selected_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )

    @classmethod
    def from_training_run(
        cls,
        *,
        training_run: TrainingRunResult,
        policy: AcceptancePolicy,
    ) -> Self:
        if not training_run.eligible_for_final_evaluation:
            raise ValueError("Training run is not eligible for final evaluation.")

        baseline = training_run.best_baseline
        challenger = training_run.best_challenger

        if baseline is None or challenger is None:
            raise ValueError("Model selection requires a baseline and challenger.")

        return cls(
            training_run=training_run,
            policy=policy,
            baseline_candidate_id=baseline.candidate_id,
            selected_candidate_id=challenger.candidate_id,
        )

    @model_validator(mode="after")
    def validate_selection(self) -> Self:
        if self.selected_at.utcoffset() is None:
            raise ValueError("Selection timestamp must be timezone-aware.")

        run = self.training_run

        if not run.eligible_for_final_evaluation:
            raise ValueError("Training run is not eligible for final evaluation.")

        baseline = run.best_baseline
        challenger = run.best_challenger

        if baseline is None or challenger is None:
            raise ValueError("Model selection requires a baseline and challenger.")

        if self.baseline_candidate_id != baseline.candidate_id:
            raise ValueError("Selected baseline does not match training results.")

        if self.selected_candidate_id != challenger.candidate_id:
            raise ValueError("Selected challenger does not match training results.")

        context = run.development_split.context

        if self.policy.created_at > context.created_at:
            raise ValueError("Acceptance policy must be defined before training.")

        for result in run.results:
            if result.timing.finished_at > self.selected_at:
                raise ValueError("Model selection cannot precede training completion.")

        return self


class TestMetricResult(BaseModel):
    """Regression metrics measured on the protected test partition."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    candidate_id: UUID

    model_artifact_id: UUID

    record_ids: tuple[UUID, ...] = Field(
        min_length=1,
    )

    metrics: tuple[ValidationMetric, ...] = Field(
        min_length=1,
    )

    @property
    def evaluated_row_count(self) -> int:
        return len(self.record_ids)

    def get_metric(
        self,
        metric: RegressionMetric,
    ) -> float | None:
        for item in self.metrics:
            if item.metric == metric:
                return item.value

        return None

    @model_validator(mode="after")
    def validate_metrics(self) -> Self:
        if len(self.record_ids) != len(set(self.record_ids)):
            raise ValueError("Test record identifiers must be unique.")

        metric_names = [item.metric for item in self.metrics]

        if len(metric_names) != len(set(metric_names)):
            raise ValueError("Test metrics must be unique.")

        if self.get_metric(RegressionMetric.MAE) is None:
            raise ValueError("Final evaluation requires a defined MAE.")

        return self


class EvaluationCoverage(BaseModel):
    """Aggregate descriptors for the exact protected cohort."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    version: Literal[1] = 1
    rows: int = Field(gt=0)
    records: int = Field(gt=0)
    record_versions: int = Field(gt=0)
    independent_groups: int | None = Field(default=None, ge=1)
    time_start: datetime | None = None
    time_end: datetime | None = None
    positive_targets: int = Field(ge=0)
    zero_targets: int = Field(ge=0)
    negative_targets: int = Field(ge=0)
    support_notes: tuple[str, ...] = ()
    strata_counts: tuple[tuple[str, int], ...] = ()

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if (
            self.positive_targets + self.zero_targets + self.negative_targets != self.rows
            or self.records > self.rows
            or self.record_versions > self.rows
            or (self.independent_groups is not None and self.independent_groups > self.rows)
            or (self.time_start is None) != (self.time_end is None)
            or (self.time_start is not None and self.time_start > self.time_end)
        ):
            raise ValueError("Coverage counts or temporal bounds are inconsistent.")
        return self


class ActiveComparisonEvidence(BaseModel):
    """Comparable active-model metrics or a recorded reason for unavailability."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    model_version_id: UUID | None = None
    source_evaluation_id: UUID | None = None
    active_generation: int | None = Field(default=None, ge=1)
    artifact_id: UUID | None = None
    artifact_sha256: SHA256Digest | None = None
    artifact_size_bytes: int | None = Field(default=None, gt=0)
    result: TestMetricResult | None = None
    unavailable_reason: (
        Literal[
            "NO_ACTIVE_MODEL",
            "UNKNOWN_PROVENANCE",
            "INCOMPATIBLE_TASK_OR_TARGET",
            "MISSING_INPUTS",
            "INCOMPATIBLE_CONTRACT_OR_UNITS",
            "PRIOR_EXPOSURE",
            "STALE_ACTIVE_MODEL",
            "ARTIFACT_VERIFICATION_FAILED",
            "RESOURCE_LIMIT",
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def validate_comparison(self) -> Self:
        if self.active_generation is not None and self.model_version_id is None:
            raise ValueError("active_generation requires model_version_id.")
        if self.result is None:
            if self.unavailable_reason is None:
                raise ValueError("Unavailable comparison requires a reason.")
            if self.unavailable_reason == "NO_ACTIVE_MODEL" and self.active_generation is not None:
                raise ValueError("NO_ACTIVE_MODEL cannot bind active_generation.")
        elif (
            self.unavailable_reason is not None
            or any(
                item is None
                for item in (
                    self.model_version_id,
                    self.source_evaluation_id,
                    self.artifact_id,
                    self.artifact_sha256,
                    self.artifact_size_bytes,
                )
            )
            or self.result.model_artifact_id != self.artifact_id
        ):
            raise ValueError("Comparable metrics require a bound active artifact.")
        return self


class EvaluationEvidence(BaseModel):
    """Registry-issued evidence of a completed trusted evaluator operation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    metric_protocol: Literal["stable_regression_v2", "stable_regression_v3"] = (
        "stable_regression_v2"
    )
    reservation_id: UUID
    selection_sha256: SHA256Digest
    projection_sha256: SHA256Digest
    exposed_at: datetime
    coverage: EvaluationCoverage
    active: ActiveComparisonEvidence


class FinalEvaluationResult(BaseModel):
    """Final evaluation of a frozen model selection."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    evaluation_id: UUID = Field(default_factory=uuid4)

    selection: FrozenModelSelection

    split_manifest: SplitManifest

    baseline_result: TestMetricResult

    selected_result: TestMetricResult

    timing: StageTiming
    evidence: EvaluationEvidence | None = None

    @property
    def baseline_mae(self) -> float:
        value = self.baseline_result.get_metric(RegressionMetric.MAE)

        if value is None:
            raise ValueError("Baseline MAE is undefined.")

        return value

    @property
    def selected_mae(self) -> float:
        value = self.selected_result.get_metric(RegressionMetric.MAE)

        if value is None:
            raise ValueError("Selected model MAE is undefined.")

        return value

    @property
    def test_improvement_pct(self) -> float | None:
        if self.baseline_mae == 0:
            return None

        value = ((self.baseline_mae - self.selected_mae) / self.baseline_mae) * 100
        return value if self.evidence is None or isfinite(value) else None

    @property
    def rejection_reasons(self) -> tuple[str, ...]:
        reasons = []

        improvement = self.test_improvement_pct
        policy = self.selection.policy

        if improvement is None:
            reasons.append(
                "ZERO_BASELINE_MAE" if self.baseline_mae == 0 else "UNREPRESENTABLE_IMPROVEMENT"
            )

        elif improvement < policy.minimum_improvement_pct:
            reasons.append("INSUFFICIENT_BASELINE_IMPROVEMENT")

        if policy.maximum_test_mae is not None and self.selected_mae > policy.maximum_test_mae:
            reasons.append("MAXIMUM_TEST_MAE_EXCEEDED")

        return tuple(reasons)

    @property
    def decision(self) -> EvaluationDecision:
        if self.rejection_reasons:
            return EvaluationDecision.REJECTED

        return EvaluationDecision.ACCEPTED

    @property
    def eligible_for_registry_validation(self) -> bool:
        return self.decision == EvaluationDecision.ACCEPTED

    @model_validator(mode="after")
    def validate_evaluation(self) -> Self:
        selection = self.selection
        run = selection.training_run

        expected_development = DevelopmentSplit.from_manifest(self.split_manifest)

        if expected_development != run.development_split:
            raise ValueError("Final evaluation split does not match training split.")

        if self.timing.started_at < selection.selected_at:
            raise ValueError("Final evaluation cannot precede model selection.")

        expected_records = set(self.split_manifest.test.record_ids)

        expected_metrics = {
            run.configuration.primary_metric,
            *run.configuration.secondary_metrics,
        }

        evaluation_pairs = (
            (
                self.baseline_result,
                selection.baseline_candidate_id,
            ),
            (
                self.selected_result,
                selection.selected_candidate_id,
            ),
        )

        training_results = {result.candidate_id: result for result in run.successful_results}

        for evaluation, candidate_id in evaluation_pairs:
            if evaluation.candidate_id != candidate_id:
                raise ValueError("Test candidate does not match frozen selection.")

            if set(evaluation.record_ids) != expected_records:
                raise ValueError("Evaluation must use the exact protected test records.")

            actual_metrics = {item.metric for item in evaluation.metrics}

            if actual_metrics != expected_metrics:
                raise ValueError("Final evaluation metrics do not match configuration.")

            reference = training_results[candidate_id].model_reference

            if reference is None:
                raise ValueError("Evaluated model reference is missing.")

            if evaluation.model_artifact_id != reference.artifact_id:
                raise ValueError("Evaluated model does not match selected model artifact.")

        if self.evidence is not None:
            if selection.authority is None:
                raise ValueError("Current evidence requires an authoritative selection.")
            ordered = self.split_manifest.test.record_ids
            if (
                self.baseline_result.record_ids != ordered
                or self.selected_result.record_ids != ordered
                or self.evidence.coverage.rows != len(ordered)
                or not self.timing.started_at <= self.evidence.exposed_at <= self.timing.finished_at
            ):
                raise ValueError(
                    "Current evaluation does not match the canonical protected cohort."
                )
            active = self.evidence.active.result
            if active is not None and (
                active.record_ids != ordered
                or {item.metric for item in active.metrics} != expected_metrics
            ):
                raise ValueError("Active comparison does not match the protected scoring protocol.")
        return self
