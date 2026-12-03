"""Model candidate results for controlled regression training."""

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
from taqamind.core.interfaces.results import (
    ExecutionError,
    StageTiming,
)
from taqamind.core.interfaces.training import (
    CandidateRole,
    DevelopmentSplit,
    RegressionMetric,
    TrainingConfiguration,
)


class CandidateStatus(StrEnum):
    """Final status of an individual model training trial."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class ValidationMetric(BaseModel):
    """A regression metric calculated on validation data."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
    )

    metric: RegressionMetric

    value: float | None

    undefined_reason: NonEmptyString | None = None

    @model_validator(mode="after")
    def validate_metric(self) -> Self:
        if self.value is None:
            if self.undefined_reason is None:
                raise ValueError("Undefined metrics require a reason.")

            return self

        if self.undefined_reason is not None:
            raise ValueError("Defined metrics cannot have an undefined reason.")

        if self.metric in {
            RegressionMetric.MAE,
            RegressionMetric.RMSE,
            RegressionMetric.WAPE,
        }:
            if self.value < 0:
                raise ValueError("Error metrics cannot be negative.")

        if self.metric == RegressionMetric.R2:
            if self.value > 1:
                raise ValueError("R2 cannot exceed one.")

        return self


class CandidateModelReference(BaseModel):
    """Reference to a fitted candidate model bundle."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    artifact_id: UUID = Field(default_factory=uuid4)

    factory_id: UUID

    execution_id: UUID

    candidate_id: UUID

    content_sha256: SHA256Digest

    size_bytes: int = Field(gt=0)

    @property
    def storage_key(self) -> str:
        return (
            f"factories/{self.factory_id}/"
            f"training/{self.execution_id}/"
            f"candidates/{self.candidate_id}/"
            f"{self.artifact_id}.bundle"
        )


class CandidateExecutionEvidence(BaseModel):
    """Bounded, nondeterministic execution observations excluded from reuse identity."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    schedule_position: int = Field(ge=0)
    effective_parameters: dict[str, str | int | float] = Field(max_length=8)
    reason: (
        Literal[
            "CANDIDATE_TIMEOUT",
            "MEMORY_LIMIT",
            "MONITORING_UNAVAILABLE",
            "WORKER_STARTUP_FAILED",
            "WORKER_EXIT",
            "WORKER_PROTOCOL_ERROR",
            "OPTIONAL_DEPENDENCY_UNAVAILABLE",
            "RUN_BUDGET_EXHAUSTED",
            "CANDIDATE_TRAINING_FAILED",
        ]
        | None
    ) = None
    elapsed_seconds: float = Field(ge=0)
    phases: dict[str, float] = Field(default_factory=dict, max_length=20)
    native_pools: tuple[tuple[str, Literal[1]], ...] = Field(default=(), max_length=32)
    worker_pid: int | None = Field(default=None, gt=0)
    peak_worker_rss: int = Field(default=0, ge=0)
    monitoring_samples: int = Field(default=0, ge=0)
    descendant_count: int = Field(default=0, ge=0)
    parent_rss_before: int = Field(default=0, ge=0)
    parent_rss_after: int = Field(default=0, ge=0)
    worker_exit_code: int | None = None
    termination_requested: bool = False
    unreferenced_artifact: CandidateModelReference | None = None

    @model_validator(mode="after")
    def validate_candidate_execution(self) -> Self:
        if any(not isfinite(val) or val < 0 for val in self.phases.values()):
            raise ValueError("Candidate phase durations must be finite and non-negative.")
        return self


class RunExecutionEvidence(BaseModel):
    """Execution-wide WP06 settings and preparation measurements."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    policy_version: Literal[1] = 1
    xgboost_available: bool
    memory_mode: Literal["sampled_tree_rss"] = "sampled_tree_rss"
    threshold_bytes: int = Field(gt=0)
    sample_seconds: float = Field(gt=0)
    elapsed_seconds: float = Field(ge=0)
    phases: dict[str, float] = Field(default_factory=dict, max_length=12)
    staged_bytes: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_run_execution(self) -> Self:
        if any(not isfinite(val) or val < 0 for val in self.phases.values()):
            raise ValueError("Run phase durations must be finite and non-negative.")
        return self


class CandidateResult(BaseModel):
    """Outcome of a single model training trial."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    result_id: UUID = Field(default_factory=uuid4)

    candidate_id: UUID

    status: CandidateStatus

    timing: StageTiming

    validation_metrics: tuple[ValidationMetric, ...] = ()

    evaluated_row_count: int | None = Field(
        default=None,
        gt=0,
    )

    model_reference: CandidateModelReference | None = None

    error: ExecutionError | None = None

    skip_reason: NonEmptyString | None = None
    execution: CandidateExecutionEvidence | None = None

    def get_metric(
        self,
        metric: RegressionMetric,
    ) -> float | None:
        for item in self.validation_metrics:
            if item.metric == metric:
                return item.value

        return None

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        metrics = [item.metric for item in self.validation_metrics]

        if len(metrics) != len(set(metrics)):
            raise ValueError("Validation metrics must be unique.")

        if self.status == CandidateStatus.SUCCEEDED:
            if self.model_reference is None:
                raise ValueError("Successful candidates require a model reference.")

            if self.model_reference.candidate_id != self.candidate_id:
                raise ValueError("Candidate model reference mismatch.")

            if self.evaluated_row_count is None:
                raise ValueError("Successful candidates require evaluation row count.")

            if self.get_metric(RegressionMetric.MAE) is None:
                raise ValueError("Successful candidates require a defined MAE.")

            if self.error is not None or self.skip_reason is not None:
                raise ValueError("Successful candidate cannot contain failure information.")

        else:
            if (
                self.model_reference is not None
                or self.validation_metrics
                or self.evaluated_row_count is not None
            ):
                raise ValueError("Unsuccessful candidates cannot expose usable model results.")

            if self.status == CandidateStatus.FAILED:
                if self.error is None:
                    raise ValueError("Failed candidates require error information.")

                if self.skip_reason is not None:
                    raise ValueError("Failed candidates cannot contain a skip reason.")

            elif self.status == CandidateStatus.SKIPPED:
                if self.skip_reason is None:
                    raise ValueError("Skipped candidates require a reason.")

                if self.error is not None:
                    raise ValueError("Skipped candidates cannot contain execution errors.")

        return self


class TrainingExecutionProvenance(BaseModel):
    """Authoritative execution provenance captured during controlled training."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
    )

    execution_id: UUID

    split_id: UUID

    dataset_revision_id: UUID

    leakage_validation_id: UUID

    contract_sha256: SHA256Digest

    acceptance_policy_sha256: SHA256Digest | None = None
    metric_protocol: Literal["stable_regression_v2", "stable_regression_v3"] | None = None
    policy_minimum_improvement_pct: float = Field(gt=0, le=100)

    policy_maximum_test_mae: float | None = Field(default=None, gt=0)

    training_configuration_sha256: SHA256Digest

    implementation_sha256: SHA256Digest

    preprocessing_version: int | None = Field(default=None, ge=1)

    implementation_override_sha256: SHA256Digest | None = None
    execution_policy_version: Literal[1] | None = None
    preparation_semantic_sha256: SHA256Digest | None = None


class TrainingRunResult(BaseModel):
    """Development results of a controlled training execution."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    training_run_id: UUID = Field(default_factory=uuid4)

    configuration: TrainingConfiguration

    development_split: DevelopmentSplit

    results: tuple[CandidateResult, ...]

    provenance: TrainingExecutionProvenance | None = None
    execution: RunExecutionEvidence | None = None

    @property
    def execution_complete(self) -> bool:
        if (
            self.execution is None
            or self.execution.elapsed_seconds >= self.configuration.budget.max_training_seconds
        ):
            return False
        return bool(self.best_baseline and self.best_challenger) and all(
            result.status == CandidateStatus.SUCCEEDED
            or (
                result.status == CandidateStatus.SKIPPED
                and not self.execution.xgboost_available
                and result.execution.reason == "OPTIONAL_DEPENDENCY_UNAVAILABLE"
                and self.configuration.get_candidate(result.candidate_id).family.value == "xgboost"
            )
            for result in self.results
        )

    @property
    def eligible_for_reuse(self) -> bool:
        return self.execution_complete if self.execution else bool(self.successful_results)

    @property
    def successful_results(self) -> tuple[CandidateResult, ...]:
        return tuple(
            result for result in self.results if result.status == CandidateStatus.SUCCEEDED
        )

    def get_best_result(
        self,
        role: CandidateRole,
    ) -> CandidateResult | None:
        candidates = [
            result
            for result in self.successful_results
            if self.configuration.get_candidate(result.candidate_id).role == role
        ]

        if not candidates:
            return None

        def ranking_key(result: CandidateResult) -> tuple[float, str]:
            value = result.get_metric(self.configuration.primary_metric)

            if value is None:
                raise ValueError("Successful candidate has no primary metric.")

            return value, str(result.execution.schedule_position).zfill(
                20
            ) if self.execution else str(result.candidate_id)

        return min(
            candidates,
            key=ranking_key,
        )

    @property
    def best_baseline(self) -> CandidateResult | None:
        return self.get_best_result(CandidateRole.BASELINE)

    @property
    def best_challenger(self) -> CandidateResult | None:
        return self.get_best_result(CandidateRole.CHALLENGER)

    @property
    def validation_improvement_pct(self) -> float | None:
        baseline = self.best_baseline
        challenger = self.best_challenger

        if baseline is None or challenger is None:
            return None

        baseline_mae = baseline.get_metric(RegressionMetric.MAE)

        challenger_mae = challenger.get_metric(RegressionMetric.MAE)

        if baseline_mae is None or challenger_mae is None:
            return None

        if baseline_mae == 0:
            return None

        return ((baseline_mae - challenger_mae) / baseline_mae) * 100

    @property
    def eligible_for_final_evaluation(self) -> bool:
        if self.execution is not None and not self.execution_complete:
            return False
        baseline = self.best_baseline
        challenger = self.best_challenger

        if baseline is None or challenger is None:
            return False

        dummy_succeeded = any(
            self.configuration.get_candidate(result.candidate_id).family.value == "dummy_regressor"
            for result in self.successful_results
        )

        if not dummy_succeeded:
            return False

        baseline_mae = baseline.get_metric(RegressionMetric.MAE)

        challenger_mae = challenger.get_metric(RegressionMetric.MAE)

        return (
            baseline_mae is not None
            and challenger_mae is not None
            and challenger_mae < baseline_mae
        )

    @model_validator(mode="after")
    def validate_training_run(self) -> Self:
        expected_ids = {candidate.candidate_id for candidate in self.configuration.candidates}

        actual_ids = [result.candidate_id for result in self.results]

        if len(actual_ids) != len(set(actual_ids)):
            raise ValueError("Candidate results must be unique.")

        if set(actual_ids) != expected_ids:
            raise ValueError("Training results must account for every candidate.")

        current = (
            self.provenance is not None and self.provenance.execution_policy_version is not None
        )
        if current != (self.execution is not None) or any(
            (result.execution is not None) != current for result in self.results
        ):
            raise ValueError("Current training result requires complete execution evidence")
        context = self.development_split.context

        if current:
            from taqamind.core.interfaces.execution_policy import SAMPLE_SECONDS, execution_plan

            if (
                self.execution.threshold_bytes != self.configuration.budget.max_memory_mb * 1024**2
                or self.execution.sample_seconds != SAMPLE_SECONDS
            ):
                raise ValueError("Training resource evidence disagrees with configuration.")
            skip_only_reasons = {"OPTIONAL_DEPENDENCY_UNAVAILABLE", "RUN_BUDGET_EXHAUSTED"}
            by_candidate = {result.candidate_id: result for result in self.results}
            for position, planned in enumerate(execution_plan(self.configuration)):
                result = by_candidate[planned.requested.candidate_id]
                evidence = result.execution
                expected_params = dict(planned.parameters)
                actual_params = evidence.effective_parameters
                params_exact = len(actual_params) == len(expected_params) and all(
                    key in actual_params
                    and type(actual_params[key]) is type(val)
                    and actual_params[key] == val
                    for key, val in expected_params.items()
                )
                if (
                    evidence.schedule_position != position
                    or not params_exact
                    or (evidence.reason is None) != (result.status == CandidateStatus.SUCCEEDED)
                ):
                    raise ValueError(
                        "Candidate execution evidence disagrees with its plan or outcome."
                    )
                if result.status == CandidateStatus.FAILED and evidence.reason in skip_only_reasons:
                    raise ValueError("Failed candidate cannot carry a skip-only reason.")
                if (
                    result.status == CandidateStatus.SKIPPED
                    and evidence.reason not in skip_only_reasons
                ):
                    raise ValueError("Skipped candidate cannot carry a failure-only reason.")
                if evidence.reason == "OPTIONAL_DEPENDENCY_UNAVAILABLE" and (
                    self.execution.xgboost_available or planned.requested.family.value != "xgboost"
                ):
                    raise ValueError(
                        "Optional dependency absence reason disagrees with capability or family."
                    )
                if result.status == CandidateStatus.SUCCEEDED and (
                    evidence.worker_pid is None
                    or evidence.worker_exit_code != 0
                    or evidence.termination_requested
                    or evidence.unreferenced_artifact is not None
                    or evidence.peak_worker_rss > self.execution.threshold_bytes
                ):
                    raise ValueError("Successful training requires a verified completed worker.")
                if evidence.unreferenced_artifact is not None:
                    unref = evidence.unreferenced_artifact
                    if (
                        unref.factory_id != context.factory_id
                        or unref.execution_id != context.execution_id
                        or unref.candidate_id != result.candidate_id
                    ):
                        raise ValueError(
                            "Unreferenced candidate artifact does not match run/candidate scope."
                        )
                if result.error is not None and result.error.code != evidence.reason:
                    raise ValueError("Candidate error disagrees with its execution reason.")

        expected_rows = self.development_split.validation.row_count

        expected_metrics = {
            self.configuration.primary_metric,
            *self.configuration.secondary_metrics,
        }

        artifact_ids = set()

        for result in self.results:
            if result.timing.started_at < context.created_at:
                raise ValueError("Candidate training precedes execution creation.")

            if result.status != CandidateStatus.SUCCEEDED:
                continue

            if result.evaluated_row_count != expected_rows:
                raise ValueError("Candidate validation row count mismatch.")

            actual_metrics = {metric.metric for metric in result.validation_metrics}

            if actual_metrics != expected_metrics:
                raise ValueError("Candidate evaluation metrics do not match configuration.")

            reference = result.model_reference

            if reference is None:
                raise ValueError("Missing candidate model reference.")

            if reference.factory_id != context.factory_id:
                raise ValueError("Candidate model factory mismatch.")

            if reference.execution_id != context.execution_id:
                raise ValueError("Candidate model execution mismatch.")

            if reference.artifact_id in artifact_ids:
                raise ValueError("Candidate model artifacts must be unique.")

            artifact_ids.add(reference.artifact_id)

        if self.provenance is not None:
            if self.provenance.execution_id != context.execution_id:
                raise ValueError("Training execution provenance execution_id mismatch.")
            if self.provenance.split_id != self.development_split.split_id:
                raise ValueError("Training execution provenance split_id mismatch.")
            if self.provenance.dataset_revision_id != self.development_split.dataset_revision_id:
                raise ValueError("Training execution provenance dataset_revision_id mismatch.")

        return self
