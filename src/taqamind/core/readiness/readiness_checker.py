"""Core P1.6 TrainingReadinessChecker implementation."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.enums import (
    DatasetPurpose,
    DataType,
    IssueImpact,
    PipelineStage,
    ReadinessStatus,
    ValidationSeverity,
)
from taqamind.core.contracts.validation import ValidationIssue, ValidationReport
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.resource_policy import (
    CsvResourcePolicy,
    resolve_internal_csv_policy,
)
from taqamind.core.ingestion.safe_csv import SafeCsvError, SafeCsvReader
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset import DatasetArtifact, DatasetState
from taqamind.core.interfaces.dataset_registry import (
    RecordLineageRegistry,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.ml import TrainingReadinessChecker
from taqamind.core.interfaces.processing import validate_processing_input
from taqamind.core.interfaces.readiness import (
    TrainingReadinessPolicy,
    TrainingReadinessResult,
)
from taqamind.core.interfaces.results import (
    ExecutionError,
    ExecutionStatus,
    StageResult,
    StageTiming,
)
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter


def _map_physical_positions(
    local_positions: Sequence[int],
    physical_positions: Sequence[int] | None,
) -> list[int]:
    if physical_positions is None:
        return sorted({int(pos) for pos in local_positions})
    return sorted({int(physical_positions[int(pos)]) for pos in local_positions})


def evaluate_target_readiness(
    series: pd.Series,
    *,
    contract: DatasetContract,
    policy: TrainingReadinessPolicy,
    converter: ContractTypeConverter | None = None,
    stage: PipelineStage = PipelineStage.READINESS,
    partition_label: str | None = None,
    physical_positions: Sequence[int] | None = None,
) -> list[ValidationIssue]:
    """Evaluate target value integrity and task-policy statistical readiness."""
    if physical_positions is not None and len(physical_positions) != len(series):
        raise ValueError("physical_positions length must match series length.")

    policy.validate_against_contract(contract)
    target_name = contract.target.feature.name
    target_type = contract.target.feature.data_type
    effective_type = (
        target_type if target_type in {DataType.INTEGER, DataType.FLOAT} else DataType.FLOAT
    )
    conv = (converter or ContractTypeConverter()).convert(series, data_type=effective_type)

    invalid_positions = {int(pos) for pos in conv.invalid_positions}
    missing_mask = conv.values.isna().to_numpy(dtype=bool, na_value=True)
    missing_positions = {int(idx) for idx, is_na in enumerate(missing_mask) if is_na}
    non_finite_positions: set[int] = set()
    typed_values: list[int | float] = []

    raw_values = conv.values.tolist()
    for idx, (is_na, raw_val) in enumerate(zip(missing_mask, raw_values, strict=True)):
        if is_na:
            continue
        if effective_type == DataType.INTEGER:
            typed_values.append(int(raw_val))
        else:
            f_val = float(raw_val)
            if not math.isfinite(f_val):
                non_finite_positions.add(idx)
            else:
                typed_values.append(0.0 if f_val == 0.0 else f_val)

    bad_local = invalid_positions | missing_positions | non_finite_positions
    if bad_local:
        affected_positions = _map_physical_positions(sorted(bad_local), physical_positions)
        scope_prefix = f"{partition_label} " if partition_label else ""
        return [
            ValidationIssue(
                code="MISSING_OR_INVALID_TARGET_VALUES",
                stage=stage,
                severity=ValidationSeverity.ERROR,
                impact=IssueImpact.BLOCKING,
                message=f"{scope_prefix}Target contains missing or non-numeric values.".strip(),
                columns=(target_name,),
                affected_rows=len(affected_positions),
                row_samples=tuple(affected_positions[:20]),
            )
        ]

    issues: list[ValidationIssue] = []
    constraints = contract.target.feature.constraints
    out_of_range_local: list[int] = []
    for idx, val in enumerate(typed_values):
        out_of_range = False
        if constraints.minimum is not None:
            if constraints.minimum_inclusive:
                out_of_range |= val < constraints.minimum
            else:
                out_of_range |= val <= constraints.minimum
        if constraints.maximum is not None:
            if constraints.maximum_inclusive:
                out_of_range |= val > constraints.maximum
            else:
                out_of_range |= val >= constraints.maximum
        if policy.allow_negative_targets is False:
            out_of_range |= val < 0
        if out_of_range:
            out_of_range_local.append(idx)

    if out_of_range_local:
        out_of_range_positions = _map_physical_positions(out_of_range_local, physical_positions)
        scope_msg = f" in {partition_label} partition" if partition_label else ""
        issues.append(
            ValidationIssue(
                code="TARGET_OUT_OF_RANGE",
                stage=stage,
                severity=ValidationSeverity.ERROR,
                impact=IssueImpact.BLOCKING,
                message=f"Target contains values outside allowed range{scope_msg}.",
                columns=(target_name,),
                affected_rows=len(out_of_range_positions),
                row_samples=tuple(out_of_range_positions[:20]),
            )
        )

    if policy.require_positive_targets:
        pos_count = sum(1 for val in typed_values if val > 0)
        if pos_count < policy.min_positive_targets:
            scope_msg = f" in {partition_label} partition" if partition_label else ""
            issues.append(
                ValidationIssue(
                    code="INSUFFICIENT_POSITIVE_TARGETS",
                    stage=stage,
                    severity=ValidationSeverity.ERROR,
                    impact=IssueImpact.BLOCKING,
                    message=(
                        f"Insufficient positive target events{scope_msg}: "
                        f"found {pos_count}, required {policy.min_positive_targets}."
                    ),
                    columns=(target_name,),
                )
            )

    if policy.require_non_zero_variance and typed_values:
        first_val = typed_values[0]
        if all(val == first_val for val in typed_values):
            scope_msg = f" in {partition_label} partition" if partition_label else ""
            issues.append(
                ValidationIssue(
                    code="ZERO_TARGET_VARIANCE",
                    stage=stage,
                    severity=ValidationSeverity.ERROR,
                    impact=IssueImpact.BLOCKING,
                    message=f"Target has zero variance{scope_msg}.",
                    columns=(target_name,),
                )
            )

    if policy.min_distinct_targets > 1 and typed_values:
        distinct_count = len(set(typed_values))
        if distinct_count < policy.min_distinct_targets:
            scope_msg = f" in {partition_label} partition" if partition_label else ""
            issues.append(
                ValidationIssue(
                    code="INSUFFICIENT_TARGET_DIVERSITY",
                    stage=stage,
                    severity=ValidationSeverity.ERROR,
                    impact=IssueImpact.BLOCKING,
                    message=(
                        f"Target has {distinct_count} distinct values{scope_msg}; "
                        f"minimum required is {policy.min_distinct_targets}."
                    ),
                    columns=(target_name,),
                )
            )

    return issues


class CoreTrainingReadinessChecker(TrainingReadinessChecker):
    """Assess whether an engineered dataset artifact is eligible for splitting and training."""

    def __init__(
        self,
        storage: DatasetArtifactStorage,
        lineage_registry: RecordLineageRegistry,
        *,
        min_rows: int = 12,
        min_positive_targets: int = 2,
        policy: TrainingReadinessPolicy | None = None,
        delimiter: str = ",",
        identity_namespace: str = "production_record",
        resource_policy: CsvResourcePolicy | None = None,
    ) -> None:
        if policy is not None and (min_rows != 12 or min_positive_targets != 2):
            raise ValueError("Pass either 'policy' or 'min_rows'/'min_positive_targets', not both.")
        self._storage = storage
        self._lineage = lineage_registry
        self._policy = (
            policy
            if policy is not None
            else TrainingReadinessPolicy(
                min_rows=min_rows,
                min_positive_targets=min_positive_targets,
                require_positive_targets=min_positive_targets > 0,
            )
        )
        self._min_rows = self._policy.min_rows
        self._min_positive_targets = self._policy.min_positive_targets
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._reader = SafeCsvReader(delimiter=delimiter, resource_policy=self._resource_policy)
        self._converter = ContractTypeConverter()
        self._identity_namespace = identity_namespace

    def assess(
        self,
        *,
        context: PipelineContext,
        artifact: DatasetArtifact,
        contract: DatasetContract,
    ) -> TrainingReadinessResult:
        started_at = datetime.now(UTC)
        validate_processing_input(
            context=context,
            artifact=artifact,
            contract=contract,
            expected_state=DatasetState.ENGINEERED,
        )
        if context.purpose != DatasetPurpose.TRAINING:
            raise ValueError("Training readiness requires a training context.")

        issues: list[ValidationIssue] = []

        if not contract.target.is_confirmed:
            issues.append(
                ValidationIssue(
                    code="TARGET_SEMANTICS_UNCONFIRMED",
                    stage=PipelineStage.READINESS,
                    severity=ValidationSeverity.CRITICAL,
                    impact=IssueImpact.BLOCKING,
                    message="Target semantics are unconfirmed; production training is blocked.",
                    columns=(contract.target.feature.name,),
                )
            )

        try:
            df = read_verified_csv(
                storage=self._storage,
                factory_id=context.factory_id,
                reference=artifact.reference,
                reader=self._reader,
                policy=self._resource_policy,
            )
        except SafeCsvError as exc:
            stage_err = StageResult(
                context=context,
                stage=PipelineStage.READINESS,
                status=ExecutionStatus.FAILED,
                input_artifact=artifact,
                report=None,
                timing=StageTiming(started_at=started_at, finished_at=datetime.now(UTC)),
                error=ExecutionError(code=exc.code, message=str(exc)),
            )
            return TrainingReadinessResult(result=stage_err, contract=contract)

        target_name = contract.target.feature.name
        if len(df) < self._min_rows:
            issues.append(
                ValidationIssue(
                    code="INSUFFICIENT_ROW_COUNT",
                    stage=PipelineStage.READINESS,
                    severity=ValidationSeverity.ERROR,
                    impact=IssueImpact.BLOCKING,
                    message=f"Dataset has {len(df)} rows; minimum required is {self._min_rows}.",
                )
            )

        if target_name not in df.columns:
            issues.append(
                ValidationIssue(
                    code="MISSING_TRAINING_TARGET",
                    stage=PipelineStage.READINESS,
                    severity=ValidationSeverity.CRITICAL,
                    impact=IssueImpact.BLOCKING,
                    message=f"Target column '{target_name}' is missing.",
                    columns=(target_name,),
                )
            )
        else:
            issues.extend(
                evaluate_target_readiness(
                    df[target_name],
                    contract=contract,
                    policy=self._policy,
                    converter=self._converter,
                    stage=PipelineStage.READINESS,
                )
            )

        scope = RecordScope(
            factory_id=context.factory_id,
            domain=context.domain,
            process=context.process,
            dataset_id=context.dataset_id,
            identity_namespace=self._identity_namespace,
        )
        try:
            manifest = self._lineage.get_membership(
                scope=scope,
                dataset_revision_id=artifact.metadata.revision_id,
            )
            manifest.validate_artifact(artifact)
        except (RegistryNotFoundError, ValueError) as exc:
            issues.append(
                ValidationIssue(
                    code="MISSING_OR_INVALID_MEMBERSHIP",
                    stage=PipelineStage.READINESS,
                    severity=ValidationSeverity.CRITICAL,
                    impact=IssueImpact.BLOCKING,
                    message=f"Registered record membership unavailable or invalid: {exc}",
                )
            )

        report = ValidationReport(
            dataset_id=context.dataset_id,
            contract_version=context.contract_version,
            dataset_revision_id=artifact.metadata.revision_id,
            domain=context.domain,
            process=context.process,
            purpose=context.purpose,
            completed_stages=(PipelineStage.READINESS,),
            issues=tuple(issues),
        )
        status = (
            ExecutionStatus.BLOCKED
            if report.status == ReadinessStatus.BLOCKED
            else ExecutionStatus.SUCCEEDED
        )
        stage_result = StageResult(
            context=context,
            stage=PipelineStage.READINESS,
            status=status,
            input_artifact=artifact,
            output_artifact=None,
            report=report,
            timing=StageTiming(started_at=started_at, finished_at=datetime.now(UTC)),
        )
        return TrainingReadinessResult(
            result=stage_result,
            contract=contract,
            policy=self._policy,
        )
