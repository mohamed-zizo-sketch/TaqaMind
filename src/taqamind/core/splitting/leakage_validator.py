"""Core P1.6 LeakageValidator implementation."""

from __future__ import annotations

from uuid import UUID

from taqamind.core.contracts.enums import (
    IssueImpact,
    PipelineStage,
    ValidationSeverity,
)
from taqamind.core.contracts.validation import ValidationIssue, ValidationReport
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.resource_policy import (
    CsvResourcePolicy,
    resolve_internal_csv_policy,
)
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces.dataset_registry import RecordLineageRegistry
from taqamind.core.interfaces.leakage import (
    LeakageCheck,
    LeakageCheckResult,
    LeakageCheckStatus,
    LeakageValidationResult,
)
from taqamind.core.interfaces.lineage import RecordScope, RecordVersion
from taqamind.core.interfaces.ml import LeakageValidator
from taqamind.core.interfaces.readiness import (
    TrainingReadinessPolicy,
    TrainingReadinessResult,
)
from taqamind.core.interfaces.splitting import SplitManifest
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.interfaces.training_registry import (
    RecordUsageRegistry,
    find_previously_exposed_test_records,
)
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter
from taqamind.core.readiness.readiness_checker import evaluate_target_readiness
from taqamind.core.splitting._duplicate_detection import (
    analyze_predictor_duplicates,
    build_predictor_duplicate_issues,
)
from taqamind.core.splitting.partition_rules import (
    group_boundary_failure,
    temporal_boundary_failure,
)


class CoreLeakageValidator(LeakageValidator):
    """Evaluate all required data-leakage checks across split partitions and usage history."""

    def __init__(
        self,
        storage: DatasetArtifactStorage,
        lineage_registry: RecordLineageRegistry,
        usage_registry: RecordUsageRegistry,
        *,
        readiness_policy: TrainingReadinessPolicy | None = None,
        delimiter: str = ",",
        identity_namespace: str = "production_record",
        resource_policy: CsvResourcePolicy | None = None,
    ) -> None:
        self._storage = storage
        self._lineage = lineage_registry
        self._usage = usage_registry
        self._readiness_policy = readiness_policy
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._reader = SafeCsvReader(delimiter=delimiter, resource_policy=self._resource_policy)
        self._identity_namespace = identity_namespace
        self._converter = ContractTypeConverter()

    def validate(
        self,
        *,
        readiness: TrainingReadinessResult,
        manifest: SplitManifest,
    ) -> LeakageValidationResult:
        manifest.validate_readiness(readiness)
        context = manifest.context
        contract = readiness.contract
        artifact = readiness.result.input_artifact
        scope = RecordScope(
            factory_id=context.factory_id,
            domain=context.domain,
            process=context.process,
            dataset_id=context.dataset_id,
            identity_namespace=self._identity_namespace,
        )

        membership = self._lineage.get_membership(
            scope=scope,
            dataset_revision_id=manifest.dataset_revision_id,
        )
        membership.validate_artifact(artifact)
        df = read_verified_csv(
            storage=self._storage,
            factory_id=context.factory_id,
            reference=artifact.reference,
            reader=self._reader,
            policy=self._resource_policy,
        )

        checks: list[LeakageCheckResult] = []
        issues: list[ValidationIssue] = []

        # 1. RECORD_OVERLAP
        train_set = set(manifest.train.record_ids)
        val_set = set(manifest.validation.record_ids)
        test_set = set(manifest.test.record_ids)
        if membership.has_repeated_record_ids or (train_set & val_set) | (train_set & test_set) | (
            val_set & test_set
        ):
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.RECORD_OVERLAP,
                    status=LeakageCheckStatus.FAILED,
                    reason="Overlapping record_ids across split partitions.",
                )
            )
            issues.append(self._blocking_issue("LEAKAGE_RECORD_OVERLAP", "Overlapping records."))
        else:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.RECORD_OVERLAP, status=LeakageCheckStatus.PASSED
                )
            )

        # 2. RECORD_COVERAGE
        expected_ids = tuple(item.record_id for item in membership.memberships)
        try:
            manifest.validate_record_coverage(expected_ids)
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.RECORD_COVERAGE, status=LeakageCheckStatus.PASSED
                )
            )
        except ValueError as exc:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.RECORD_COVERAGE,
                    status=LeakageCheckStatus.FAILED,
                    reason=str(exc),
                )
            )
            issues.append(self._blocking_issue("LEAKAGE_RECORD_COVERAGE", str(exc)))

        # 3. RECORD_IDENTITY & 4. DUPLICATE_CONTENT
        row_by_record: dict[UUID, int] = {}
        row_partitions: dict[int, str] = {}
        train_positions: list[int] = []
        unconfirmed = False
        partition_hashes: dict[str, set[str]] = {"train": set(), "val": set(), "test": set()}
        partition_versions: dict[str, set[UUID]] = {"train": set(), "val": set(), "test": set()}
        version_cache: dict[UUID, RecordVersion] = {}
        for item in membership.memberships:
            row_by_record[item.record_id] = item.row_position
            ver = version_cache.get(item.record_version_id)
            if ver is None:
                ver = self._lineage.get_version(
                    scope=scope, record_version_id=item.record_version_id
                )
                version_cache[item.record_version_id] = ver
            if not ver.identity.eligible_for_automatic_matching:
                unconfirmed = True
            if item.record_id in train_set:
                part = "train"
                train_positions.append(item.row_position)
            elif item.record_id in val_set:
                part = "val"
            elif item.record_id in test_set:
                part = "test"
            else:
                continue
            row_partitions[item.row_position] = part
            partition_hashes[part].add(ver.content_sha256)
            partition_versions[part].add(item.record_version_id)

        if unconfirmed:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.RECORD_IDENTITY,
                    status=LeakageCheckStatus.FAILED,
                    reason="One or more records lack confirmed business key identity.",
                )
            )
            issues.append(
                self._blocking_issue("LEAKAGE_UNCONFIRMED_IDENTITY", "Unconfirmed record identity.")
            )
        else:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.RECORD_IDENTITY, status=LeakageCheckStatus.PASSED
                )
            )

        dup_versions = (
            (partition_versions["train"] & partition_versions["val"])
            | (partition_versions["train"] & partition_versions["test"])
            | (partition_versions["val"] & partition_versions["test"])
        )
        dup_cross = (
            (partition_hashes["train"] & partition_hashes["val"])
            | (partition_hashes["train"] & partition_hashes["test"])
            | (partition_hashes["val"] & partition_hashes["test"])
        )
        if dup_versions or dup_cross:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.DUPLICATE_CONTENT,
                    status=LeakageCheckStatus.FAILED,
                    reason=(
                        "Shared record_version_id spans multiple split partitions."
                        if dup_versions
                        else "Identical copied record content spans multiple split partitions."
                    ),
                )
            )
            issues.append(
                self._blocking_issue(
                    "LEAKAGE_DUPLICATE_CONTENT",
                    (
                        "Duplicate record version across splits."
                        if dup_versions
                        else "Duplicate copied content across splits."
                    ),
                )
            )
        else:
            pred_analysis = analyze_predictor_duplicates(
                df,
                contract=contract,
                row_partitions=row_partitions,
            )
            if (
                pred_analysis.missing_predictor_columns
                or pred_analysis.invalid_predictor_column is not None
            ):
                checks.append(
                    LeakageCheckResult(
                        check=LeakageCheck.DUPLICATE_CONTENT,
                        status=LeakageCheckStatus.NOT_VERIFIED,
                        reason="Predictor columns are missing or invalid.",
                    )
                )
            else:
                checks.append(
                    LeakageCheckResult(
                        check=LeakageCheck.DUPLICATE_CONTENT, status=LeakageCheckStatus.PASSED
                    )
                )
            issues.extend(build_predictor_duplicate_issues(pred_analysis))

        # F04: Enforce authoritative readiness policy owned by the validator/composition root.
        # Untrusted TrainingReadinessResult.policy must never weaken validation checks.
        effective_policy = (
            self._readiness_policy
            if self._readiness_policy is not None
            else TrainingReadinessPolicy()
        )
        if readiness.policy is not None and readiness.policy != effective_policy:
            raise ValueError("Incompatible readiness_policy supplied to CoreLeakageValidator.")
        effective_policy.validate_against_contract(contract)
        if len(train_positions) < effective_policy.min_train_rows:
            issues.append(
                self._blocking_issue(
                    "INSUFFICIENT_TRAIN_ROWS",
                    (
                        f"Train partition has {len(train_positions)} rows; "
                        f"minimum required is {effective_policy.min_train_rows}."
                    ),
                )
            )
        target_col = contract.target.feature.name
        if target_col in df.columns and train_positions:
            train_target_series = df[target_col].iloc[train_positions]
            issues.extend(
                evaluate_target_readiness(
                    train_target_series,
                    contract=contract,
                    policy=effective_policy,
                    converter=self._converter,
                    stage=PipelineStage.SPLITTING,
                    partition_label="train",
                    physical_positions=train_positions,
                )
            )

        if not (train_set | val_set | test_set).issubset(row_by_record):
            for check in (LeakageCheck.GROUP_OVERLAP, LeakageCheck.TEMPORAL_ORDER):
                checks.append(
                    LeakageCheckResult(
                        check=check,
                        status=LeakageCheckStatus.NOT_VERIFIED,
                        reason="Split contains records missing from dataset membership.",
                    )
                )
        else:
            for check, failure in (
                (
                    LeakageCheck.GROUP_OVERLAP,
                    group_boundary_failure(df, contract, manifest, row_by_record),
                ),
                (
                    LeakageCheck.TEMPORAL_ORDER,
                    temporal_boundary_failure(df, contract.time_column, manifest, row_by_record),
                ),
            ):
                if failure is None:
                    checks.append(LeakageCheckResult(check=check, status=LeakageCheckStatus.PASSED))
                elif not failure:
                    checks.append(
                        LeakageCheckResult(
                            check=check,
                            status=LeakageCheckStatus.NOT_APPLICABLE,
                            reason="Split does not require this boundary check.",
                        )
                    )
                else:
                    checks.append(
                        LeakageCheckResult(
                            check=check, status=LeakageCheckStatus.FAILED, reason=failure
                        )
                    )
                    issues.append(self._blocking_issue(f"LEAKAGE_{check.name}", failure))

        # 7. HISTORICAL_USAGE
        all_ids = tuple(
            manifest.train.record_ids + manifest.validation.record_ids + manifest.test.record_ids
        )
        history = self._usage.get_history(scope=scope, record_ids=all_ids)
        exposed_test = find_previously_exposed_test_records(
            manifest=manifest, scope=scope, history=history
        )
        if exposed_test:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.HISTORICAL_USAGE,
                    status=LeakageCheckStatus.FAILED,
                    reason=f"{len(exposed_test)} test record(s) already exposed in prior ML runs.",
                )
            )
            issues.append(
                self._blocking_issue(
                    "LEAKAGE_HISTORICAL_TEST_REUSE",
                    "Protected test contains previously exposed records.",
                )
            )
        else:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.HISTORICAL_USAGE, status=LeakageCheckStatus.PASSED
                )
            )

        # 8. FEATURE_AVAILABILITY
        try:
            contract.validate_prediction_features()
            for pname in contract.predictor_names:
                feat = contract.get_feature(pname)
                if not contract.is_available_at_prediction(feat):
                    raise ValueError(f"Predictor '{pname}' unavailable at prediction time.")
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.FEATURE_AVAILABILITY, status=LeakageCheckStatus.PASSED
                )
            )
        except ValueError as exc:
            checks.append(
                LeakageCheckResult(
                    check=LeakageCheck.FEATURE_AVAILABILITY,
                    status=LeakageCheckStatus.FAILED,
                    reason=str(exc),
                )
            )
            issues.append(self._blocking_issue("LEAKAGE_FEATURE_AVAILABILITY", str(exc)))

        report = ValidationReport(
            dataset_id=context.dataset_id,
            contract_version=context.contract_version,
            dataset_revision_id=manifest.dataset_revision_id,
            domain=context.domain,
            process=context.process,
            purpose=context.purpose,
            completed_stages=(PipelineStage.SPLITTING,),
            issues=tuple(issues),
        )
        return LeakageValidationResult(
            readiness=readiness,
            manifest=manifest,
            checks=tuple(checks),
            report=report,
        )

    @staticmethod
    def _blocking_issue(code: str, message: str) -> ValidationIssue:
        return ValidationIssue(
            code=code,
            stage=PipelineStage.SPLITTING,
            severity=ValidationSeverity.CRITICAL,
            impact=IssueImpact.BLOCKING,
            message=message,
        )
