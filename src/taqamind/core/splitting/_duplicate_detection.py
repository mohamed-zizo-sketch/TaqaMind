"""Canonical predictor-only duplicate and leakage classification helpers."""

from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.enums import IssueImpact, PipelineStage, ValidationSeverity
from taqamind.core.contracts.validation import ValidationIssue
from taqamind.core.interfaces.fingerprint import FINGERPRINT_VERSION_V3, hash_canonical_v3_row
from taqamind.core.lineage.canonicalization import CanonicalizationError, canonicalize_column


@dataclass(frozen=True, slots=True)
class PredictorDuplicateAnalysis:
    """Bounded, non-disclosing summary of predictor-only equivalence across partitions."""

    cross_partition_equal_x_equal_y_rows: tuple[int, ...]
    cross_partition_equal_x_equal_y_count: int
    cross_partition_equal_x_diff_y_rows: tuple[int, ...]
    cross_partition_equal_x_diff_y_count: int
    cross_partition_test_equal_x_rows: tuple[int, ...]
    cross_partition_test_equal_x_count: int
    within_partition_equal_x_rows: tuple[int, ...]
    within_partition_equal_x_count: int
    missing_predictor_columns: tuple[str, ...] = ()
    invalid_predictor_column: str | None = None
    invalid_predictor_positions: tuple[int, ...] = ()
    invalid_predictor_message: str | None = None
    invalid_target_column: str | None = None
    invalid_target_positions: tuple[int, ...] = ()
    invalid_target_message: str | None = None


def _empty_analysis(
    *,
    missing_predictor_columns: tuple[str, ...] = (),
    invalid_predictor_column: str | None = None,
    invalid_predictor_positions: tuple[int, ...] = (),
    invalid_predictor_message: str | None = None,
    invalid_target_column: str | None = None,
    invalid_target_positions: tuple[int, ...] = (),
    invalid_target_message: str | None = None,
) -> PredictorDuplicateAnalysis:
    return PredictorDuplicateAnalysis(
        cross_partition_equal_x_equal_y_rows=(),
        cross_partition_equal_x_equal_y_count=0,
        cross_partition_equal_x_diff_y_rows=(),
        cross_partition_equal_x_diff_y_count=0,
        cross_partition_test_equal_x_rows=(),
        cross_partition_test_equal_x_count=0,
        within_partition_equal_x_rows=(),
        within_partition_equal_x_count=0,
        missing_predictor_columns=missing_predictor_columns,
        invalid_predictor_column=invalid_predictor_column,
        invalid_predictor_positions=invalid_predictor_positions,
        invalid_predictor_message=invalid_predictor_message,
        invalid_target_column=invalid_target_column,
        invalid_target_positions=invalid_target_positions,
        invalid_target_message=invalid_target_message,
    )


def analyze_predictor_duplicates(
    df: pd.DataFrame,
    *,
    contract: DatasetContract,
    row_partitions: dict[int, str],
) -> PredictorDuplicateAnalysis:
    """Classify predictor-only equivalence in O(n) expected time without inspecting test targets.

    - Requires all ``contract.predictor_names`` to be present and contract-valid; never emits
      misleading partial-feature equivalence when predictors are missing or invalid.
    - Canonicalizes ``contract.predictor_names`` in sorted column order using V3 typed encoding.
    - Selects only development (``train``/``val``) rows before target canonicalization, preserving
      an explicit mapping between development-local indices and original physical row positions.
    """
    col_map = contract.column_map
    expected_predictors = tuple(sorted(contract.predictor_names))
    if not expected_predictors or not row_partitions:
        return _empty_analysis()

    missing_predictors = tuple(name for name in expected_predictors if name not in df.columns)
    if missing_predictors:
        return _empty_analysis(missing_predictor_columns=missing_predictors)

    n_rows = len(df)
    try:
        encoded_predictors = [
            (col, canonicalize_column(df[col], col_map[col]).v3_encoded)
            for col in expected_predictors
        ]
    except CanonicalizationError as exc:
        return _empty_analysis(
            invalid_predictor_column=exc.column,
            invalid_predictor_positions=exc.invalid_positions,
            invalid_predictor_message=str(exc),
        )

    # F01: Select development rows BEFORE target canonicalization so test target values
    # are never passed to canonicalize_column.
    dev_positions = sorted(
        pos
        for pos, part in row_partitions.items()
        if part in {"train", "val"} and 0 <= pos < n_rows
    )
    dev_local_by_phys = {phys_pos: local_idx for local_idx, phys_pos in enumerate(dev_positions)}

    target_col = contract.target.feature.name
    encoded_dev_target: list[dict[str, object]] | None = None
    if dev_positions and target_col in df.columns:
        dev_target_series = df[target_col].iloc[dev_positions]
        try:
            encoded_dev_target = canonicalize_column(
                dev_target_series, contract.target.feature
            ).v3_encoded
        except CanonicalizationError as exc:
            phys_invalid = tuple(
                sorted(
                    dev_positions[pos]
                    for pos in exc.invalid_positions
                    if 0 <= pos < len(dev_positions)
                )
            )
            return _empty_analysis(
                invalid_target_column=exc.column,
                invalid_target_positions=phys_invalid,
                invalid_target_message=str(exc),
            )

    groups: dict[str, list[tuple[int, str, tuple[str, object] | None]]] = defaultdict(list)

    for row_pos, partition in row_partitions.items():
        if row_pos < 0 or row_pos >= n_rows:
            continue
        entries = [(col, col_vals[row_pos]) for col, col_vals in encoded_predictors]
        pred_hash = hash_canonical_v3_row(
            namespace="predictor_content",
            fields=entries,
            version=FINGERPRINT_VERSION_V3,
        )
        if encoded_dev_target is not None and row_pos in dev_local_by_phys:
            enc = encoded_dev_target[dev_local_by_phys[row_pos]]
            target_sig: tuple[str, object] | None = (str(enc["t"]), enc["v"])
        else:
            target_sig = None
        groups[pred_hash].append((row_pos, partition, target_sig))

    eq_x_eq_y: set[int] = set()
    eq_x_diff_y: set[int] = set()
    test_eq_x: set[int] = set()
    within_eq_x: set[int] = set()

    for members in groups.values():
        if len(members) < 2:
            continue

        by_part: dict[str, list[tuple[int, tuple[str, object] | None]]] = defaultdict(list)
        for pos, part, t_sig in members:
            by_part[part].append((pos, t_sig))

        for part_rows in by_part.values():
            if len(part_rows) > 1:
                within_eq_x.update(pos for pos, _ in part_rows)

        has_train = "train" in by_part
        has_val = "val" in by_part
        has_test = "test" in by_part

        if has_test and (has_train or has_val):
            for part in ("train", "val", "test"):
                test_eq_x.update(pos for pos, _ in by_part.get(part, ()))

        # F02: Exact per-row classification via target-signature membership in the opposite
        # development partition (O(1) set lookup per row).
        if has_train and has_val:
            train_sigs = {t_sig for _, t_sig in by_part["train"] if t_sig is not None}
            val_sigs = {t_sig for _, t_sig in by_part["val"] if t_sig is not None}
            if val_sigs:
                for pos, t_sig in by_part["train"]:
                    if t_sig is None:
                        continue
                    if t_sig in val_sigs:
                        eq_x_eq_y.add(pos)
                    if len(val_sigs) > 1 or t_sig not in val_sigs:
                        eq_x_diff_y.add(pos)
            if train_sigs:
                for pos, t_sig in by_part["val"]:
                    if t_sig is None:
                        continue
                    if t_sig in train_sigs:
                        eq_x_eq_y.add(pos)
                    if len(train_sigs) > 1 or t_sig not in train_sigs:
                        eq_x_diff_y.add(pos)

    return PredictorDuplicateAnalysis(
        cross_partition_equal_x_equal_y_rows=tuple(heapq.nsmallest(20, eq_x_eq_y)),
        cross_partition_equal_x_equal_y_count=len(eq_x_eq_y),
        cross_partition_equal_x_diff_y_rows=tuple(heapq.nsmallest(20, eq_x_diff_y)),
        cross_partition_equal_x_diff_y_count=len(eq_x_diff_y),
        cross_partition_test_equal_x_rows=tuple(heapq.nsmallest(20, test_eq_x)),
        cross_partition_test_equal_x_count=len(test_eq_x),
        within_partition_equal_x_rows=tuple(heapq.nsmallest(20, within_eq_x)),
        within_partition_equal_x_count=len(within_eq_x),
    )


def build_predictor_duplicate_issues(
    analysis: PredictorDuplicateAnalysis,
) -> list[ValidationIssue]:
    """Build structured diagnostics from predictor duplicate analysis."""
    issues: list[ValidationIssue] = []

    if analysis.missing_predictor_columns:
        issues.append(
            ValidationIssue(
                code="MISSING_PREDICTOR_COLUMNS",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.ERROR,
                impact=IssueImpact.BLOCKING,
                message=(
                    "Required predictor columns are missing from the dataset; "
                    "predictor-content equivalence could not be verified."
                ),
                columns=analysis.missing_predictor_columns,
            )
        )
        return issues

    if analysis.invalid_predictor_column is not None:
        pos = analysis.invalid_predictor_positions
        issues.append(
            ValidationIssue(
                code="INVALID_PREDICTOR_VALUES",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.ERROR,
                impact=IssueImpact.BLOCKING,
                message=(
                    f"Predictor column '{analysis.invalid_predictor_column}' failed contract "
                    "canonicalization; predictor-content equivalence could not be verified."
                ),
                columns=(analysis.invalid_predictor_column,),
                affected_rows=len(pos) if pos else None,
                row_samples=pos[:20],
            )
        )
        return issues

    if analysis.invalid_target_column is not None:
        pos = analysis.invalid_target_positions
        issues.append(
            ValidationIssue(
                code="INVALID_TARGET_VALUES",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.ERROR,
                impact=IssueImpact.BLOCKING,
                message=(
                    f"Development target column '{analysis.invalid_target_column}' failed "
                    "contract canonicalization; target-aware duplicate checks "
                    "could not be verified."
                ),
                columns=(analysis.invalid_target_column,),
                affected_rows=len(pos) if pos else None,
                row_samples=pos[:20],
            )
        )
        return issues

    if analysis.cross_partition_equal_x_equal_y_count > 0:
        issues.append(
            ValidationIssue(
                code="DUPLICATE_PREDICTORS_EQUAL_TARGET",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.WARNING,
                impact=IssueImpact.NONE,
                message=(
                    "Distinct development records share identical predictors and target values "
                    "across train and validation partitions; review for repeated operating states."
                ),
                affected_rows=analysis.cross_partition_equal_x_equal_y_count,
                row_samples=analysis.cross_partition_equal_x_equal_y_rows,
            )
        )

    if analysis.cross_partition_equal_x_diff_y_count > 0:
        issues.append(
            ValidationIssue(
                code="EQUAL_PREDICTORS_DIFFERENT_TARGET",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.WARNING,
                impact=IssueImpact.NONE,
                message=(
                    "Distinct development records share identical predictors with differing "
                    "target values across train and validation partitions."
                ),
                affected_rows=analysis.cross_partition_equal_x_diff_y_count,
                row_samples=analysis.cross_partition_equal_x_diff_y_rows,
            )
        )

    if analysis.cross_partition_test_equal_x_count > 0:
        issues.append(
            ValidationIssue(
                code="CROSS_PARTITION_EQUAL_PREDICTORS",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.WARNING,
                impact=IssueImpact.NONE,
                message=(
                    "Distinct records share identical predictors across development and test "
                    "partitions; target comparison omitted to preserve test isolation."
                ),
                affected_rows=analysis.cross_partition_test_equal_x_count,
                row_samples=analysis.cross_partition_test_equal_x_rows,
            )
        )

    if analysis.within_partition_equal_x_count > 0:
        issues.append(
            ValidationIssue(
                code="WITHIN_PARTITION_DUPLICATE_PREDICTORS",
                stage=PipelineStage.SPLITTING,
                severity=ValidationSeverity.WARNING,
                impact=IssueImpact.NONE,
                message=(
                    "Repeated predictor profiles detected within individual split partitions."
                ),
                affected_rows=analysis.within_partition_equal_x_count,
                row_samples=analysis.within_partition_equal_x_rows,
            )
        )

    return issues
