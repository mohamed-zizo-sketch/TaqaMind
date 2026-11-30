"""Training readiness contracts for industrial ML tasks."""

from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.enums import (
    DatasetPurpose,
    PipelineStage,
    ReadinessStatus,
)
from taqamind.core.interfaces.dataset import DatasetState
from taqamind.core.interfaces.results import (
    ExecutionStatus,
    StageResult,
)


class TrainingReadinessPolicy(BaseModel):
    """Explicit domain-agnostic policy for dataset and partition training readiness."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    min_rows: int = Field(default=12, ge=1)

    min_train_rows: int = Field(default=1, ge=1)

    min_positive_targets: int = Field(default=2, ge=0)

    require_positive_targets: bool = True

    allow_negative_targets: bool | None = None

    require_non_zero_variance: bool = False

    min_distinct_targets: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_policy(self) -> Self:
        if self.min_train_rows > self.min_rows:
            raise ValueError("min_train_rows cannot exceed min_rows.")
        if self.require_positive_targets and self.min_positive_targets == 0:
            raise ValueError("require_positive_targets=True requires min_positive_targets >= 1.")
        return self

    def validate_against_contract(self, contract: DatasetContract) -> None:
        """Reject policy settings that contradict the target contract."""
        minimum = contract.target.feature.constraints.minimum
        if self.allow_negative_targets is True and minimum is not None and minimum >= 0.0:
            raise ValueError(
                "allow_negative_targets=True conflicts with non-negative target constraints."
            )


class TrainingReadinessResult(BaseModel):
    """Result of assessing a prepared dataset for training."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    result: StageResult

    contract: DatasetContract

    policy: TrainingReadinessPolicy | None = None

    @property
    def status(self) -> ReadinessStatus:
        """Return the effective readiness status."""

        if self.result.status != ExecutionStatus.SUCCEEDED:
            return ReadinessStatus.BLOCKED

        if self.result.report is None:
            return ReadinessStatus.BLOCKED

        return self.result.report.status

    @property
    def eligible_for_split(self) -> bool:
        """Check eligibility to proceed to split validation."""

        return self.status == ReadinessStatus.READY and self.contract.target.is_confirmed

    def require_split_eligibility(self) -> None:
        """Reject automatic continuation when readiness fails."""

        if not self.eligible_for_split:
            raise ValueError("Dataset is not eligible for production splitting.")

    @model_validator(mode="after")
    def validate_readiness(self) -> Self:
        if self.result.stage != PipelineStage.READINESS:
            raise ValueError("Readiness result requires the readiness stage.")

        context = self.result.context

        if context.purpose != DatasetPurpose.TRAINING:
            raise ValueError("Training readiness requires a training context.")

        context.validate_dataset_contract(self.contract)

        metadata = self.result.input_artifact.metadata

        if metadata.state != DatasetState.ENGINEERED:
            raise ValueError("Training readiness requires an engineered dataset.")

        if self.status == ReadinessStatus.READY and not self.contract.target.is_confirmed:
            raise ValueError("An unconfirmed target cannot be marked ready.")

        if self.status == ReadinessStatus.READY and metadata.row_count == 0:
            raise ValueError("An empty dataset cannot be marked ready.")

        return self
