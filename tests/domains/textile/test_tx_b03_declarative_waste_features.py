"""TX-B03 / TX-B03-H regression tests for Waste V1 declarative feature engineering migration.

Covers:
1. Declarative transform registration, trust, and dependency declarations (no legacy callbacks).
2. Independent numerical correctness (hand-calculated expectations, never calling production code).
3. Expression-level arithmetic edge cases (zero, negative, NA, bools, strings, overflow/underflow).
4. TX-B03-R01: Independent poisoning of BOTH training and prediction precomputed derived columns.
5. TX-B03-R02: Explicit assertions for canonical column ordering, physical business-key row
   alignment (under reordered rows & columns), input DataFrame & artifact byte immutability,
   and deterministic configuration fingerprints across instances and purposes.
6. TX-B03-R03: Actual domain physical validation through ContractSemanticValidator and
   DeterministicFeatureEngineer (valid boundaries, below-minimum, zero/negative, missing,
   invalid strings, nonfinite values, exact issue codes & affected columns, training & prediction).
7. TX-B03-R04: Canonical contract identity via calculate_contract_fingerprint(contract) vs
   declarative feature configuration identity and AST sensitivity.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from taqamind.core.contracts import DatasetPurpose, FeatureOrigin
from taqamind.core.feature_engineering import (
    BinaryExpr,
    BinaryOperator,
    ColumnRef,
    DerivedFeatureSpec,
    DeterministicFeatureEngineer,
    SqrtExpr,
    UnitScaleExpr,
    validate_row_local_transform,
)
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMetadata,
    DatasetState,
    ExecutionStatus,
    PipelineContext,
    TransformationRecord,
    calculate_bytes_sha256,
)
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.core.validation import ContractSemanticValidator
from taqamind.domains.textile.knitting import (
    KNITTING_PROCESS_ID,
    KNITTING_TASK_ID,
    build_knitting_dataset_contract,
    build_knitting_derived_specs,
    build_synthetic_knitting_confirmation,
    generate_synthetic_knitting_prediction_frame,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.weaving import (
    WEAVING_PROCESS_ID,
    WEAVING_TASK_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    build_weaving_derived_specs,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
)


def _stage_artifact(
    *,
    storage: LocalDatasetArtifactStorage,
    factory_id,
    contract,
    task_id: str,
    df: pd.DataFrame,
    purpose: DatasetPurpose,
    state: DatasetState = DatasetState.CLEANED,
) -> tuple[PipelineContext, DatasetArtifact, bytes]:
    csv_bytes = df.to_csv(index=False, lineterminator="\r\n").encode("utf-8")
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(csv_bytes),
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(csv_bytes))
    root_id = uuid4()
    rev_id = uuid4()
    stage_name = "column_mapping" if state == DatasetState.MAPPED else "cleaning"
    op_name = "apply_mapping" if state == DatasetState.MAPPED else "clean_dataset"
    artifact = DatasetArtifact(
        metadata=DatasetMetadata(
            revision_id=rev_id,
            root_revision_id=root_id,
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            dataset_id=contract.dataset_id,
            contract_version=contract.version,
            task_id=task_id,
            task_version="1.0.0",
            target_version=contract.target.version,
            source_file_sha256=ref.content_sha256,
            state=state,
            row_count=len(df),
            columns=tuple(
                DatasetColumnSchema(name=str(c), physical_dtype=str(df[c].dtype))
                for c in df.columns
            ),
            transformation=TransformationRecord(
                execution_id=uuid4(),
                parent_revision_id=root_id,
                stage=stage_name,
                operation=op_name,
                implementation_version="1.0.0",
                description=f"Test {state.value} artifact.",
            ),
        ),
        reference=ref,
    )
    ctx = PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=rev_id,
        domain=contract.domain,
        process=contract.process,
        task_id=task_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version=contract.target.version,
        purpose=purpose,
        model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
    )
    return ctx, artifact, csv_bytes


def _read_artifact_frame(
    storage: LocalDatasetArtifactStorage,
    *,
    factory_id,
    artifact: DatasetArtifact,
) -> pd.DataFrame:
    with storage.open_verified(factory_id=factory_id, reference=artifact.reference) as stream:
        return SafeCsvReader().read(stream.read())


# ---------------------------------------------------------------------------
# 1. Declarative Spec Registration, AST Shape & Dependency Trust
# ---------------------------------------------------------------------------


def test_weaving_derived_spec_uses_restricted_declarative_add_transform() -> None:
    specs = build_weaving_derived_specs()
    assert len(specs) == 1
    spec = specs[0]
    assert spec.feature_name == "total_thread_density_per_inch"
    assert spec.is_restricted_row_local is True
    assert spec.compute is None
    assert spec.transform is not None
    validate_row_local_transform(spec.transform)

    assert isinstance(spec.transform, BinaryExpr)
    assert spec.transform.op == BinaryOperator.ADD
    assert spec.transform.referenced_columns() == frozenset(
        {"warp_ends_per_inch", "weft_picks_per_inch"}
    )

    contract = build_weaving_dataset_contract()
    feat = contract.column_map["total_thread_density_per_inch"]
    assert feat.origin == FeatureOrigin.DERIVED
    assert feat.unit == "threads/in"
    assert set(feat.derived_from) == set(spec.transform.referenced_columns())
    assert contract.target.feature.name not in spec.transform.referenced_columns()


def test_knitting_derived_spec_uses_restricted_declarative_sqrt_and_safe_div() -> None:
    specs = build_knitting_derived_specs()
    assert len(specs) == 1
    spec = specs[0]
    assert spec.feature_name == "knitting_tightness_factor"
    assert spec.is_restricted_row_local is True
    assert spec.compute is None
    assert spec.transform is not None
    validate_row_local_transform(spec.transform)

    assert isinstance(spec.transform, BinaryExpr)
    assert spec.transform.op == BinaryOperator.SAFE_DIV_POSITIVE
    assert isinstance(spec.transform.left, SqrtExpr)
    assert spec.transform.left.operand == ColumnRef(name="yarn_count_tex_1")
    assert isinstance(spec.transform.right, UnitScaleExpr)
    assert spec.transform.right.operand == ColumnRef(name="stitch_length_mm")
    assert spec.transform.right.factor == pytest.approx(0.1)
    assert spec.transform.referenced_columns() == frozenset(
        {"yarn_count_tex_1", "stitch_length_mm"}
    )

    contract = build_knitting_dataset_contract()
    feat = contract.column_map["knitting_tightness_factor"]
    assert feat.origin == FeatureOrigin.DERIVED
    assert feat.unit == "tex^0.5/cm"
    assert set(feat.derived_from) == set(spec.transform.referenced_columns())
    assert contract.target.feature.name not in spec.transform.referenced_columns()


# ---------------------------------------------------------------------------
# 2. Weaving Expression-Level Numerical Correctness & Edge Cases
# ---------------------------------------------------------------------------


def test_weaving_declarative_expression_numerical_expectations_and_dtypes() -> None:
    spec = build_weaving_derived_specs()[0]
    assert spec.transform is not None

    df = pd.DataFrame(
        {
            "warp_ends_per_inch": pd.Series([80.0, 100.0, 75.5, 1.0, 1e6], dtype="Float64"),
            "weft_picks_per_inch": pd.Series([60.0, 50.0, 44.25, 1.0, 2e6], dtype="Float64"),
        }
    )
    snapshot = df.copy(deep=True)
    out = spec.transform.evaluate(df)

    expected = [140.0, 150.0, 119.75, 2.0, 3e6]
    assert list(out.to_numpy(dtype=float)) == pytest.approx(expected, rel=1e-12, abs=1e-12)
    pd.testing.assert_frame_equal(df, snapshot)

    df_int = pd.DataFrame(
        {
            "warp_ends_per_inch": pd.Series([80, pd.NA, 100], dtype="Int64"),
            "weft_picks_per_inch": pd.Series([60, 50, pd.NA], dtype="Int64"),
        }
    )
    out_int = spec.transform.evaluate(df_int)
    assert out_int.iloc[0] == 140
    assert pd.isna(out_int.iloc[1])
    assert pd.isna(out_int.iloc[2])

    df_str = pd.DataFrame(
        {
            "warp_ends_per_inch": pd.Series(["80", "100.5"], dtype="string"),
            "weft_picks_per_inch": pd.Series(["60", "50.25"], dtype="string"),
        }
    )
    out_str = spec.transform.evaluate(df_str)
    assert out_str.iloc[0] == pytest.approx(140.0, rel=1e-12)
    assert out_str.iloc[1] == pytest.approx(150.75, rel=1e-12)


def test_weaving_declarative_expression_rejects_invalid_types_and_overflow() -> None:
    spec = build_weaving_derived_specs()[0]
    assert spec.transform is not None

    with pytest.raises(ValueError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "warp_ends_per_inch": pd.Series([True, False], dtype=bool),
                    "weft_picks_per_inch": pd.Series([60.0, 50.0]),
                }
            )
        )

    with pytest.raises(ValueError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "warp_ends_per_inch": pd.Series(["80", "bad_epi"], dtype="string"),
                    "weft_picks_per_inch": pd.Series(["60", "50"], dtype="string"),
                }
            )
        )

    with pytest.raises(OverflowError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "warp_ends_per_inch": pd.Series([1e308], dtype="Float64"),
                    "weft_picks_per_inch": pd.Series([1e308], dtype="Float64"),
                }
            )
        )
    with pytest.raises(OverflowError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "warp_ends_per_inch": pd.Series([np.inf], dtype="float64"),
                    "weft_picks_per_inch": pd.Series([60.0], dtype="float64"),
                }
            )
        )


# ---------------------------------------------------------------------------
# 3. Knitting Expression-Level Numerical Correctness & Edge Cases
# ---------------------------------------------------------------------------


def test_knitting_declarative_expression_numerical_expectations() -> None:
    spec = build_knitting_derived_specs()[0]
    assert spec.transform is not None

    df = pd.DataFrame(
        {
            "yarn_count_tex_1": pd.Series([25.0, 36.0, 16.0, 25.0], dtype="Float64"),
            "stitch_length_mm": pd.Series([2.5, 3.0, 4.0, 3.0], dtype="Float64"),
        }
    )
    snapshot = df.copy(deep=True)
    out = spec.transform.evaluate(df)

    assert out.iloc[0] == pytest.approx(20.0, rel=1e-12, abs=1e-12)
    assert out.iloc[1] == pytest.approx(20.0, rel=1e-12, abs=1e-12)
    assert out.iloc[2] == pytest.approx(10.0, rel=1e-12, abs=1e-12)
    assert out.iloc[3] == pytest.approx(16.666666666666668, rel=1e-10, abs=1e-10)
    assert str(out.dtype) == "Float64"
    pd.testing.assert_frame_equal(df, snapshot)


def test_knitting_declarative_expression_edge_cases_and_invalid_domain() -> None:
    spec = build_knitting_derived_specs()[0]
    assert spec.transform is not None

    df_safe = pd.DataFrame(
        {
            "yarn_count_tex_1": pd.Series([25.0, 25.0, 0.0, pd.NA, 25.0, np.nan], dtype="Float64"),
            "stitch_length_mm": pd.Series([0.0, -2.5, 2.5, 2.5, pd.NA, 2.5], dtype="Float64"),
        }
    )
    out_safe = spec.transform.evaluate(df_safe)
    assert pd.isna(out_safe.iloc[0])
    assert pd.isna(out_safe.iloc[1])
    assert out_safe.iloc[2] == pytest.approx(0.0, abs=1e-15)
    assert pd.isna(out_safe.iloc[3])
    assert pd.isna(out_safe.iloc[4])
    assert pd.isna(out_safe.iloc[5])

    df_str = pd.DataFrame(
        {
            "yarn_count_tex_1": pd.Series(["25", "1e12", "1e-6"], dtype="string"),
            "stitch_length_mm": pd.Series(["2.5", "10.0", "1.0"], dtype="string"),
        }
    )
    out_str = spec.transform.evaluate(df_str)
    assert out_str.iloc[0] == pytest.approx(20.0, rel=1e-12)
    assert out_str.iloc[1] == pytest.approx(1e6, rel=1e-12)
    assert out_str.iloc[2] == pytest.approx(0.01, rel=1e-12)

    with pytest.raises(ValueError, match="non-negative"):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series([-1.0], dtype="Float64"),
                    "stitch_length_mm": pd.Series([2.5], dtype="Float64"),
                }
            )
        )

    with pytest.raises(ValueError, match="non-negative"):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series(["-1e-400"], dtype="string"),
                    "stitch_length_mm": pd.Series(["2.5"], dtype="string"),
                }
            )
        )

    with pytest.raises(ValueError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series([np.bool_(True)], dtype=object),
                    "stitch_length_mm": pd.Series([2.5]),
                }
            )
        )
    with pytest.raises(ValueError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series([True], dtype=bool),
                    "stitch_length_mm": pd.Series([2.5]),
                }
            )
        )

    with pytest.raises(ValueError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series(["30/1"], dtype="string"),
                    "stitch_length_mm": pd.Series(["2.5"], dtype="string"),
                }
            )
        )

    with pytest.raises(OverflowError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series([np.inf], dtype="float64"),
                    "stitch_length_mm": pd.Series([2.5], dtype="float64"),
                }
            )
        )

    out_underflow = spec.transform.evaluate(
        pd.DataFrame(
            {
                "yarn_count_tex_1": pd.Series([25.0], dtype="Float64"),
                "stitch_length_mm": pd.Series([1e-323], dtype="Float64"),
            }
        )
    )
    assert pd.isna(out_underflow.iloc[0])

    with pytest.raises(OverflowError):
        spec.transform.evaluate(
            pd.DataFrame(
                {
                    "yarn_count_tex_1": pd.Series([1e308], dtype="Float64"),
                    "stitch_length_mm": pd.Series([1e-300], dtype="Float64"),
                }
            )
        )


# ---------------------------------------------------------------------------
# 4. TX-B03-R01 & TX-B03-R02: Training + Prediction Poisoning, Ordering,
#    Row Alignment, Immutability & Deterministic Config Fingerprints
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_waste_v1_strict_feature_engineering_recalculates_untrusted_precomputed_values(
    tmp_path: Path,
    process_id: str,
) -> None:
    """TX-B03-R01 & TX-B03-R02: Strict DeterministicFeatureEngineer must:
    - Drop & recalculate distinct poisoned precomputed values in BOTH training AND prediction.
    - Preserve exact physical business-key row alignment even when rows & columns are reordered.
    - Enforce canonical contract column ordering in engineered output artifacts.
    - Leave input DataFrames and original staged input artifact bytes completely immutable.
    - Produce identical deterministic configuration fingerprints across instances and purposes.
    """
    storage = LocalDatasetArtifactStorage(tmp_path / f"blobs_{process_id}")
    factory_id = uuid4()

    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        specs = build_weaving_derived_specs()
        task_id = WEAVING_TASK_ID
        key_col = "batch_record_id"
        derived_col = "total_thread_density_per_inch"
        train_df = generate_synthetic_weaving_training_frame(
            num_orders=4, batches_per_order=2, seed=101
        )
        expected_by_key = {
            str(row[key_col]): float(row["warp_ends_per_inch"]) + float(row["weft_picks_per_inch"])
            for _, row in train_df.iterrows()
        }
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        specs = build_knitting_derived_specs()
        task_id = KNITTING_TASK_ID
        key_col = "run_id"
        derived_col = "knitting_tightness_factor"
        train_df = generate_synthetic_knitting_training_frame(num_lots=4, runs_per_lot=2, seed=101)
        expected_by_key = {
            str(row[key_col]): float(np.sqrt(float(row["yarn_count_tex_1"])))
            / (float(row["stitch_length_mm"]) * 0.1)
            for _, row in train_df.iterrows()
        }

    # Poison training with -999999.0 and reverse input column order
    poisoned_train = train_df.copy()
    poisoned_train[derived_col] = -999999.0
    poisoned_train = poisoned_train[list(reversed(poisoned_train.columns))]
    poisoned_train_snapshot = poisoned_train.copy(deep=True)

    # Poison prediction batch 1 with +888888.0, reversed rows AND reversed columns
    base_pred = train_df.drop(columns=[contract.target.feature.name]).copy()
    poisoned_pred_num = base_pred.iloc[::-1].reset_index(drop=True).copy()
    poisoned_pred_num[derived_col] = 888888.0
    poisoned_pred_num = poisoned_pred_num[list(reversed(poisoned_pred_num.columns))]
    poisoned_pred_snapshot = poisoned_pred_num.copy(deep=True)

    # Poison prediction batch 2 with non-numeric string sentinel to prove pre-conversion drop
    poisoned_pred_str = base_pred.copy()
    poisoned_pred_str[derived_col] = "UNTRUSTED_STALE_VALUE"

    engineer_a = DeterministicFeatureEngineer(
        storage, derived_specs=specs, allow_unverified_callbacks=False
    )
    engineer_b = DeterministicFeatureEngineer(
        storage, derived_specs=specs, allow_unverified_callbacks=False
    )
    assert engineer_a._configuration_sha256 == engineer_b._configuration_sha256

    train_ctx, train_art, train_in_bytes = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=task_id,
        df=poisoned_train,
        purpose=DatasetPurpose.TRAINING,
    )
    train_res = engineer_a.engineer(context=train_ctx, artifact=train_art, contract=contract)
    assert train_res.status == ExecutionStatus.SUCCEEDED
    assert train_res.output_artifact is not None

    pred1_ctx, pred1_art, pred1_in_bytes = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=task_id,
        df=poisoned_pred_num,
        purpose=DatasetPurpose.PREDICTION,
    )
    pred1_res = engineer_b.engineer(context=pred1_ctx, artifact=pred1_art, contract=contract)
    assert pred1_res.status == ExecutionStatus.SUCCEEDED
    assert pred1_res.output_artifact is not None

    pred2_ctx, pred2_art, _ = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=task_id,
        df=poisoned_pred_str,
        purpose=DatasetPurpose.PREDICTION,
    )
    pred2_res = engineer_a.engineer(context=pred2_ctx, artifact=pred2_art, contract=contract)
    assert pred2_res.status == ExecutionStatus.SUCCEEDED
    assert pred2_res.output_artifact is not None

    # Input DataFrame immutability
    pd.testing.assert_frame_equal(poisoned_train, poisoned_train_snapshot)
    pd.testing.assert_frame_equal(poisoned_pred_num, poisoned_pred_snapshot)

    # Original staged input artifact bytes remain byte-for-byte unchanged
    with storage.open_verified(factory_id=factory_id, reference=train_art.reference) as s:
        assert s.read() == train_in_bytes
    with storage.open_verified(factory_id=factory_id, reference=pred1_art.reference) as s:
        assert s.read() == pred1_in_bytes

    out_train = _read_artifact_frame(
        storage, factory_id=factory_id, artifact=train_res.output_artifact
    )
    out_pred1 = _read_artifact_frame(
        storage, factory_id=factory_id, artifact=pred1_res.output_artifact
    )
    out_pred2 = _read_artifact_frame(
        storage, factory_id=factory_id, artifact=pred2_res.output_artifact
    )

    # Explicit canonical feature column ordering despite reversed input columns
    expected_train_cols = [f.name for f in contract.all_columns if f.name in out_train.columns]
    expected_pred_cols = [f.name for f in contract.all_columns if f.name in out_pred1.columns]
    assert list(out_train.columns) == expected_train_cols
    assert list(out_pred1.columns) == expected_pred_cols
    assert contract.target.feature.name not in out_pred1.columns

    # Exact physical business-key row alignment across normal & reversed row orders
    assert list(out_pred1[key_col]) == list(poisoned_pred_num[key_col])
    for frame in (out_train, out_pred1, out_pred2):
        observed_by_key = {
            str(k): float(v)
            for k, v in zip(
                frame[key_col].tolist(),
                pd.to_numeric(frame[derived_col], errors="raise").tolist(),
                strict=True,
            )
        }
        assert set(observed_by_key) == set(expected_by_key)
        for k, exp_val in expected_by_key.items():
            assert observed_by_key[k] == pytest.approx(exp_val, rel=1e-10, abs=1e-10)

    # Identical deterministic configuration fingerprints across training & prediction artifacts
    assert train_res.output_artifact.metadata.transformation is not None
    assert pred1_res.output_artifact.metadata.transformation is not None
    train_cfg = train_res.output_artifact.metadata.transformation.configuration_sha256
    pred_cfg = pred1_res.output_artifact.metadata.transformation.configuration_sha256
    assert train_cfg == engineer_a._configuration_sha256
    assert pred_cfg == engineer_a._configuration_sha256
    assert train_cfg == pred_cfg


# ---------------------------------------------------------------------------
# 5. TX-B03-R03: Actual Domain Physical Validation (Validator + Engineer)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("purpose", [DatasetPurpose.TRAINING, DatasetPurpose.PREDICTION])
def test_weaving_domain_physical_validation_boundaries_and_rejections(
    tmp_path: Path,
    purpose: DatasetPurpose,
) -> None:
    """Verify Weaving contract constraints (EPI>=1, PPI>=1, density>=2) on valid boundaries
    and prove invalid physical inputs are blocked with exact issue codes & columns."""
    storage = LocalDatasetArtifactStorage(tmp_path / f"w_dom_{purpose.value}")
    factory_id = uuid4()
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    validator = ContractSemanticValidator(storage)
    engineer = DeterministicFeatureEngineer(
        storage, derived_specs=build_weaving_derived_specs(), allow_unverified_callbacks=False
    )

    base = (
        generate_synthetic_weaving_training_frame(num_orders=2, batches_per_order=2, seed=7)
        if purpose == DatasetPurpose.TRAINING
        else generate_synthetic_weaving_prediction_frame(num_batches=4, seed=7)
    )

    # 1. Valid lower boundary: EPI=1.0, PPI=1.0 -> total_thread_density_per_inch=2.0
    valid_df = base.copy()
    valid_df.loc[valid_df.index[0], "warp_ends_per_inch"] = 1.0
    valid_df.loc[valid_df.index[0], "weft_picks_per_inch"] = 1.0
    ctx, art, _ = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=WEAVING_TASK_ID,
        df=valid_df,
        purpose=purpose,
        state=DatasetState.MAPPED,
    )
    v_res = validator.validate(context=ctx, artifact=art, contract=contract)
    assert v_res.status == ExecutionStatus.SUCCEEDED
    c_ctx, c_art, _ = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=WEAVING_TASK_ID,
        df=valid_df,
        purpose=purpose,
        state=DatasetState.CLEANED,
    )
    e_res = engineer.engineer(context=c_ctx, artifact=c_art, contract=contract)
    assert e_res.status == ExecutionStatus.SUCCEEDED
    assert e_res.output_artifact is not None
    out = _read_artifact_frame(storage, factory_id=factory_id, artifact=e_res.output_artifact)
    assert float(out.loc[out.index[0], "total_thread_density_per_inch"]) == pytest.approx(2.0)

    # 2. Invalid physical values must block in ContractSemanticValidator with exact code & column
    invalid_cases = [
        ("warp_ends_per_inch", 0.99, "CONSTRAINT_RANGE_VIOLATION"),
        ("warp_ends_per_inch", 0.0, "CONSTRAINT_RANGE_VIOLATION"),
        ("warp_ends_per_inch", -5.0, "CONSTRAINT_RANGE_VIOLATION"),
        ("weft_picks_per_inch", 0.99, "CONSTRAINT_RANGE_VIOLATION"),
        ("weft_picks_per_inch", pd.NA, "MISSING_VALUES_REJECTED"),
        ("warp_ends_per_inch", "bad_epi", "INVALID_DATA_TYPE"),
        ("weft_picks_per_inch", "inf", "INVALID_DATA_TYPE"),
    ]
    for col, bad_val, expected_code in invalid_cases:
        bad_df = base.copy()
        bad_df[col] = bad_df[col].astype(object)
        bad_df.loc[bad_df.index[0], col] = bad_val
        b_ctx, b_art, _ = _stage_artifact(
            storage=storage,
            factory_id=factory_id,
            contract=contract,
            task_id=WEAVING_TASK_ID,
            df=bad_df,
            purpose=purpose,
            state=DatasetState.MAPPED,
        )
        res = validator.validate(context=b_ctx, artifact=b_art, contract=contract)
        assert res.status == ExecutionStatus.BLOCKED
        assert res.report is not None
        matching = [
            issue
            for issue in res.report.issues
            if issue.code == expected_code and col in issue.columns
        ]
        assert matching, f"Expected {expected_code} on {col}, got {res.report.issues}"


@pytest.mark.parametrize("purpose", [DatasetPurpose.TRAINING, DatasetPurpose.PREDICTION])
def test_knitting_domain_physical_validation_boundaries_and_rejections(
    tmp_path: Path,
    purpose: DatasetPurpose,
) -> None:
    """Verify Knitting contract constraints (tex>=1.0, stitch>=0.5, K>=0.1) on valid boundaries
    and prove invalid physical inputs cannot silently degrade into imputed derived values."""
    storage = LocalDatasetArtifactStorage(tmp_path / f"k_dom_{purpose.value}")
    factory_id = uuid4()
    contract = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    validator = ContractSemanticValidator(storage)
    engineer = DeterministicFeatureEngineer(
        storage, derived_specs=build_knitting_derived_specs(), allow_unverified_callbacks=False
    )

    base = (
        generate_synthetic_knitting_training_frame(num_lots=2, runs_per_lot=2, seed=7)
        if purpose == DatasetPurpose.TRAINING
        else generate_synthetic_knitting_prediction_frame(num_runs=4, seed=7)
    )

    # 1. Valid lower boundaries: (tex=1.0, stitch=0.5 -> K=20.0) and (tex=1.0, stitch=100 -> K=0.1)
    valid_df = base.copy()
    valid_df.loc[valid_df.index[0], "yarn_count_tex_1"] = 1.0
    valid_df.loc[valid_df.index[0], "stitch_length_mm"] = 0.5
    valid_df.loc[valid_df.index[1], "yarn_count_tex_1"] = 1.0
    valid_df.loc[valid_df.index[1], "stitch_length_mm"] = 100.0
    ctx, art, _ = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=KNITTING_TASK_ID,
        df=valid_df,
        purpose=purpose,
        state=DatasetState.MAPPED,
    )
    v_res = validator.validate(context=ctx, artifact=art, contract=contract)
    assert v_res.status == ExecutionStatus.SUCCEEDED
    c_ctx, c_art, _ = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=KNITTING_TASK_ID,
        df=valid_df,
        purpose=purpose,
        state=DatasetState.CLEANED,
    )
    e_res = engineer.engineer(context=c_ctx, artifact=c_art, contract=contract)
    assert e_res.status == ExecutionStatus.SUCCEEDED
    assert e_res.output_artifact is not None
    out = _read_artifact_frame(storage, factory_id=factory_id, artifact=e_res.output_artifact)
    assert float(out.loc[out.index[0], "knitting_tightness_factor"]) == pytest.approx(20.0)
    assert float(out.loc[out.index[1], "knitting_tightness_factor"]) == pytest.approx(0.1)

    # 2. Invalid physical inputs blocked at semantic validation before feature engineering
    invalid_cases = [
        ("yarn_count_tex_1", 0.99, "CONSTRAINT_RANGE_VIOLATION"),
        ("yarn_count_tex_1", 0.0, "CONSTRAINT_RANGE_VIOLATION"),
        ("yarn_count_tex_1", -2.0, "CONSTRAINT_RANGE_VIOLATION"),
        ("stitch_length_mm", 0.49, "CONSTRAINT_RANGE_VIOLATION"),
        ("stitch_length_mm", 0.0, "CONSTRAINT_RANGE_VIOLATION"),
        ("stitch_length_mm", -1.0, "CONSTRAINT_RANGE_VIOLATION"),
        ("yarn_count_tex_1", pd.NA, "MISSING_VALUES_REJECTED"),
        ("stitch_length_mm", pd.NA, "MISSING_VALUES_REJECTED"),
        ("yarn_count_tex_1", "30/1", "INVALID_DATA_TYPE"),
        ("stitch_length_mm", "inf", "INVALID_DATA_TYPE"),
    ]
    for col, bad_val, expected_code in invalid_cases:
        bad_df = base.copy()
        bad_df[col] = bad_df[col].astype(object)
        bad_df.loc[bad_df.index[0], col] = bad_val
        b_ctx, b_art, _ = _stage_artifact(
            storage=storage,
            factory_id=factory_id,
            contract=contract,
            task_id=KNITTING_TASK_ID,
            df=bad_df,
            purpose=purpose,
            state=DatasetState.MAPPED,
        )
        res = validator.validate(context=b_ctx, artifact=b_art, contract=contract)
        assert res.status == ExecutionStatus.BLOCKED
        assert res.report is not None
        matching = [
            issue
            for issue in res.report.issues
            if issue.code == expected_code and col in issue.columns
        ]
        assert matching, f"Expected {expected_code} on {col}, got {res.report.issues}"


def test_knitting_domain_constraint_blocks_zero_tex_output_below_minimum(tmp_path: Path) -> None:
    """Domain-level validation in DeterministicFeatureEngineer blocks knitting_tightness_factor=0.0
    below minimum=0.1 with explicit CONSTRAINT_RANGE_VIOLATION on knitting_tightness_factor."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_min")
    factory_id = uuid4()
    contract = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    df = generate_synthetic_knitting_prediction_frame(num_runs=2, seed=55).copy()
    df.loc[df.index[0], "yarn_count_tex_1"] = 0.0

    engineer = DeterministicFeatureEngineer(
        storage,
        derived_specs=build_knitting_derived_specs(),
        allow_unverified_callbacks=False,
    )
    ctx, art, _ = _stage_artifact(
        storage=storage,
        factory_id=factory_id,
        contract=contract,
        task_id=KNITTING_TASK_ID,
        df=df,
        purpose=DatasetPurpose.PREDICTION,
    )
    res = engineer.engineer(context=ctx, artifact=art, contract=contract)
    assert res.status == ExecutionStatus.BLOCKED
    assert res.report is not None
    assert any(
        issue.code == "CONSTRAINT_RANGE_VIOLATION" and "knitting_tightness_factor" in issue.columns
        for issue in res.report.issues
    )


# ---------------------------------------------------------------------------
# 6. TX-B03-R04: Canonical Contract Identity & AST Fingerprint Sensitivity
# ---------------------------------------------------------------------------


def test_canonical_contract_fingerprint_and_ast_configuration_sensitivity(tmp_path: Path) -> None:
    """Verify authoritative Core calculate_contract_fingerprint(contract) determinism,
    independence from declarative feature configuration_sha256, and AST sensitivity."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_fp")

    w_contract_1 = build_weaving_dataset_contract()
    w_contract_2 = build_weaving_dataset_contract()
    k_contract_1 = build_knitting_dataset_contract()
    k_contract_2 = build_knitting_dataset_contract()

    w_fp_1 = calculate_contract_fingerprint(w_contract_1)
    w_fp_2 = calculate_contract_fingerprint(w_contract_2)
    k_fp_1 = calculate_contract_fingerprint(k_contract_1)
    k_fp_2 = calculate_contract_fingerprint(k_contract_2)
    assert w_fp_1 == w_fp_2
    assert k_fp_1 == k_fp_2
    assert w_fp_1 != k_fp_1

    # Equivalent declarative engineers produce identical configuration_sha256
    w_eng_1 = DeterministicFeatureEngineer(storage, derived_specs=build_weaving_derived_specs())
    w_eng_2 = DeterministicFeatureEngineer(storage, derived_specs=build_weaving_derived_specs())
    k_eng_1 = DeterministicFeatureEngineer(storage, derived_specs=build_knitting_derived_specs())
    k_eng_2 = DeterministicFeatureEngineer(storage, derived_specs=build_knitting_derived_specs())
    assert w_eng_1._configuration_sha256 == w_eng_2._configuration_sha256
    assert k_eng_1._configuration_sha256 == k_eng_2._configuration_sha256
    assert w_eng_1._configuration_sha256 != w_fp_1
    assert k_eng_1._configuration_sha256 != k_fp_1

    # Meaningful AST change alters configuration_sha256 deterministically
    w_mutated_spec = (
        DerivedFeatureSpec(
            feature_name="total_thread_density_per_inch",
            transform=BinaryExpr(
                op=BinaryOperator.SUB,
                left=ColumnRef(name="warp_ends_per_inch"),
                right=ColumnRef(name="weft_picks_per_inch"),
            ),
        ),
    )
    k_mutated_spec = (
        DerivedFeatureSpec(
            feature_name="knitting_tightness_factor",
            transform=BinaryExpr(
                op=BinaryOperator.SAFE_DIV_POSITIVE,
                left=SqrtExpr(operand=ColumnRef(name="yarn_count_tex_1")),
                right=UnitScaleExpr(operand=ColumnRef(name="stitch_length_mm"), factor=0.2),
            ),
        ),
    )
    w_eng_mut = DeterministicFeatureEngineer(storage, derived_specs=w_mutated_spec)
    k_eng_mut = DeterministicFeatureEngineer(storage, derived_specs=k_mutated_spec)
    assert w_eng_mut._configuration_sha256 != w_eng_1._configuration_sha256
    assert k_eng_mut._configuration_sha256 != k_eng_1._configuration_sha256

    # Legacy callback mode produces a different configuration_sha256 than declarative AST
    w_legacy = DeterministicFeatureEngineer(
        storage,
        derived_specs=(
            DerivedFeatureSpec(
                feature_name="total_thread_density_per_inch",
                compute=lambda df: df["warp_ends_per_inch"] + df["weft_picks_per_inch"],
            ),
        ),
        allow_unverified_callbacks=True,
    )
    assert w_legacy._configuration_sha256 != w_eng_1._configuration_sha256
