"""REM-06 / WP01-E regression tests for safe declarative SqrtExpr."""

from __future__ import annotations

import json
import math
import sys
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest
from pydantic import TypeAdapter, ValidationError

from taqamind.core.contracts import (
    ConfirmationStatus,
    DatasetContract,
    DatasetPurpose,
    DataType,
    FeatureAvailability,
    FeatureContract,
    FeatureOrigin,
    FeatureRole,
    MissingValuePolicy,
    PredictionContext,
    TargetConfirmation,
    TargetContract,
    TargetDefinition,
    TargetKind,
    TaskType,
)
from taqamind.core.feature_engineering import (
    BinaryExpr,
    BinaryOperator,
    ColumnRef,
    ConstantValue,
    DerivedFeatureSpec,
    DeterministicFeatureEngineer,
    RowLocalExpr,
    SqrtExpr,
    UnitScaleExpr,
    WhereExpr,
    validate_row_local_transform,
)
from taqamind.core.ingestion import CsvDataIngestion
from taqamind.core.interfaces import (
    ApprovedMapping,
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetMetadata,
    DatasetState,
    ExecutionStatus,
    PipelineContext,
)
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.preprocessing import ContractDataCleaner
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.domains.textile.common.formulas import compute_knitting_tightness_factor


def _build_fe_contract(*, output_nullable: bool = False) -> DatasetContract:
    missing_policy = MissingValuePolicy.ALLOW if output_nullable else MissingValuePolicy.REJECT
    return DatasetContract(
        dataset_id="rem06_sqrt_test",
        version="1.0.0",
        domain="generic_industrial",
        process="line_alpha",
        description="REM-06 feature engineering test contract",
        granularity="batch",
        features=(
            FeatureContract(
                name="record_key",
                display_name="Record Key",
                description="Key",
                data_type=DataType.STRING,
                role=FeatureRole.IDENTIFIER,
                availability=FeatureAvailability.PRE_PRODUCTION,
                origin=FeatureOrigin.RECORDED,
                missing_policy=MissingValuePolicy.REJECT,
            ),
            FeatureContract(
                name="x",
                display_name="X",
                description="Primary numeric input",
                data_type=DataType.FLOAT,
                role=FeatureRole.PREDICTOR,
                availability=FeatureAvailability.PRE_PRODUCTION,
                origin=FeatureOrigin.RECORDED,
                required=False,
                nullable=True,
                missing_policy=MissingValuePolicy.ALLOW,
            ),
            FeatureContract(
                name="sqrt_x",
                display_name="Sqrt X",
                description="Derived square root of X",
                data_type=DataType.FLOAT,
                role=FeatureRole.PREDICTOR,
                availability=FeatureAvailability.PRE_PRODUCTION,
                origin=FeatureOrigin.DERIVED,
                required=not output_nullable,
                nullable=output_nullable,
                missing_policy=missing_policy,
                derived_from=("x",),
            ),
            FeatureContract(
                name="scaled_sqrt_x",
                display_name="Scaled Sqrt X",
                description="Derived scaled square root of X",
                data_type=DataType.FLOAT,
                role=FeatureRole.PREDICTOR,
                availability=FeatureAvailability.PRE_PRODUCTION,
                origin=FeatureOrigin.DERIVED,
                required=not output_nullable,
                nullable=output_nullable,
                missing_policy=missing_policy,
                derived_from=("sqrt_x",),
            ),
        ),
        business_keys=("record_key",),
        target=TargetContract(
            target_id="y",
            feature=FeatureContract(
                name="y",
                display_name="Target",
                description="Target",
                data_type=DataType.FLOAT,
                unit="kg",
                role=FeatureRole.TARGET,
                availability=FeatureAvailability.POST_PRODUCTION,
                origin=FeatureOrigin.RECORDED,
                missing_policy=MissingValuePolicy.REJECT,
            ),
            task_type=TaskType.REGRESSION,
            target_kind=TargetKind.QUANTITY,
            definition=TargetDefinition(definition="Target", granularity="batch"),
            confirmation=TargetConfirmation(
                status=ConfirmationStatus.CONFIRMED,
                confirmed_by="test",
                confirmed_at=datetime(2026, 1, 1, tzinfo=UTC),
            ),
        ),
        prediction_context=PredictionContext(description="Pre-production"),
    )


def _store_cleaned_artifact(
    tmp_path: Path,
    csv_text: str,
    contract: DatasetContract,
    *,
    ds_reg: object | None = None,
) -> tuple[LocalDatasetArtifactStorage, PipelineContext, DatasetArtifact]:
    storage = LocalDatasetArtifactStorage(tmp_path / "storage")
    factory_id = uuid4()
    rev_id = uuid4()
    ctx = PipelineContext(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        dataset_revision_id=rev_id,
        task_id=contract.target.target_id,
        task_version=contract.version,
        target_version=contract.target.version,
        purpose=DatasetPurpose.TRAINING,
    )
    payload = csv_text.encode("utf-8")
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=sha256(payload).hexdigest(),
        size_bytes=len(payload),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
    raw_input = DatasetArtifact(
        metadata=DatasetMetadata(
            revision_id=rev_id,
            root_revision_id=rev_id,
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            task_id=contract.target.target_id,
            dataset_id=contract.dataset_id,
            contract_version=contract.version,
            task_version=contract.version,
            target_version=contract.target.version,
            state=DatasetState.RAW,
            source_file_sha256=ref.content_sha256,
        ),
        reference=ref,
    )
    if ds_reg is not None:
        ds_reg.register(factory_id=factory_id, artifact=raw_input)
    raw_art = (
        CsvDataIngestion(storage)
        .ingest(context=ctx, artifact=raw_input, contract=contract)
        .output_artifact
    )
    assert raw_art is not None
    if ds_reg is not None:
        ds_reg.register(factory_id=factory_id, artifact=raw_art)
    mapper = DeterministicColumnMapper(storage)
    proposal = mapper.propose_mapping(context=ctx, artifact=raw_art, contract=contract)
    entries = tuple(
        e.model_copy(update={"source_unit": e.canonical_unit})
        if e.canonical_unit is not None and e.source_unit is None
        else e
        for e in proposal.entries
    )
    mapping = ApprovedMapping(
        proposal=proposal.model_copy(update={"entries": entries}),
        approved_by="test",
        confirmed_source_columns=tuple(e.source_column for e in entries),
    )
    mapped_art = mapper.apply_mapping(
        context=ctx, artifact=raw_art, contract=contract, mapping=mapping
    ).output_artifact
    assert mapped_art is not None
    if ds_reg is not None:
        ds_reg.register(factory_id=factory_id, artifact=mapped_art)
    cleaned_art = (
        ContractDataCleaner(storage)
        .clean(context=ctx, artifact=mapped_art, contract=contract)
        .output_artifact
    )
    assert cleaned_art is not None
    if ds_reg is not None:
        ds_reg.register(factory_id=factory_id, artifact=cleaned_art)
    return storage, ctx, cleaned_art


# ---------------------------------------------------------------------------
# A. Mathematical correctness
# ---------------------------------------------------------------------------


def test_sqrt_mathematical_correctness_and_boundaries() -> None:
    expr = SqrtExpr(operand=ColumnRef(name="x"))

    # Perfect and imperfect squares, zero, negative zero, subnormal, normal min, float64 max
    vals = [
        0.0,
        -0.0,
        1.0,
        4.0,
        9.0,
        25.0,
        2.0,
        0.25,
        5e-324,
        sys.float_info.min,
        sys.float_info.max,
    ]
    df = pd.DataFrame({"x": vals})
    out = expr.evaluate(df)
    assert str(out.dtype) == "Float64"
    assert len(out) == len(vals)
    for idx, v in enumerate(vals):
        expected = math.sqrt(abs(v)) if v == 0.0 else math.sqrt(v)
        assert math.isclose(float(out.iloc[idx]), expected, rel_tol=1e-15, abs_tol=0.0)

    # Signed 64-bit integer boundaries and adjacent integers > 2**53
    int_vals = [0, 1, 16, 2**53, 2**53 + 1, 2**53 + 2, 2**63 - 1]
    df_int = pd.DataFrame({"x": pd.Series(int_vals, dtype="Int64")})
    out_int = expr.evaluate(df_int)
    assert str(out_int.dtype) == "Float64"
    for idx, v in enumerate(int_vals):
        assert math.isclose(float(out_int.iloc[idx]), math.sqrt(float(v)), rel_tol=1e-15)

    # Empty input
    df_empty = pd.DataFrame({"x": pd.Series([], dtype="Float64")})
    out_empty = expr.evaluate(df_empty)
    assert str(out_empty.dtype) == "Float64"
    assert len(out_empty) == 0


# ---------------------------------------------------------------------------
# B. Missing values and invalid data
# ---------------------------------------------------------------------------


def test_sqrt_preserves_missing_and_rejects_invalid_operands() -> None:
    expr = SqrtExpr(operand=ColumnRef(name="x"))

    # Nullable Int64 and Float64 with mixed valid and missing
    df_int = pd.DataFrame({"x": pd.Series([0, pd.NA, 36, pd.NA], dtype="Int64")})
    out_int = expr.evaluate(df_int)
    assert str(out_int.dtype) == "Float64"
    assert out_int.iloc[0] == 0.0
    assert pd.isna(out_int.iloc[1])
    assert out_int.iloc[2] == 6.0
    assert pd.isna(out_int.iloc[3])

    df_flt = pd.DataFrame({"x": pd.Series([pd.NA, 2.25, pd.NA], dtype="Float64")})
    out_flt = expr.evaluate(df_flt)
    assert pd.isna(out_flt.iloc[0])
    assert out_flt.iloc[1] == 1.5
    assert pd.isna(out_flt.iloc[2])

    # All-missing input
    df_all_na = pd.DataFrame({"x": pd.Series([pd.NA, pd.NA], dtype="Float64")})
    out_all_na = expr.evaluate(df_all_na)
    assert str(out_all_na.dtype) == "Float64"
    assert bool(out_all_na.isna().all())

    # Negative inputs rejected
    with pytest.raises(ValueError, match="non-negative"):
        expr.evaluate(pd.DataFrame({"x": [4.0, -1e-12]}))
    with pytest.raises(ValueError, match="non-negative"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([4, -1, pd.NA], dtype="Int64")}))
    with pytest.raises(ValueError, match="non-negative"):
        expr.evaluate(pd.DataFrame({"x": ["4.0", "-9.0"]}))

    # Positive and negative infinity rejected
    with pytest.raises(OverflowError, match="non-finite"):
        expr.evaluate(pd.DataFrame({"x": [1.0, float("inf")]}))
    with pytest.raises(OverflowError, match="non-finite"):
        expr.evaluate(pd.DataFrame({"x": [1.0, float("-inf")]}))
    with pytest.raises(OverflowError, match="non-finite"):
        expr.evaluate(pd.DataFrame({"x": ["1.0", "inf"]}))

    # Invalid numeric strings rejected
    with pytest.raises(ValueError):
        expr.evaluate(pd.DataFrame({"x": ["4.0", "not_a_number"]}))

    # Boolean dtypes and mixed object with booleans rejected
    with pytest.raises(ValueError, match="Boolean"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([True, False], dtype="bool")}))
    with pytest.raises(ValueError, match="Boolean"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([True, pd.NA], dtype="boolean")}))
    with pytest.raises(ValueError, match="boolean or complex"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([True, 4.0], dtype="object")}))

    # Complex dtypes and mixed object with complex rejected
    with pytest.raises(ValueError, match="Complex"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([4 + 0j, 9 + 0j], dtype="complex128")}))
    with pytest.raises(ValueError, match="boolean or complex"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([4 + 2j, 9.0], dtype="object")}))

    # Temporal values rejected
    with pytest.raises(ValueError, match="Temporal"):
        expr.evaluate(pd.DataFrame({"x": pd.to_datetime(["2026-01-01", "2026-01-02"])}))

    # F01: Categorical booleans, mixed categorical bool+int, categorical complex, complex NaN
    with pytest.raises(ValueError, match="Boolean"):
        expr.evaluate(pd.DataFrame({"x": pd.Series(pd.Categorical([True, False]))}))
    with pytest.raises(ValueError, match="boolean or complex"):
        expr.evaluate(pd.DataFrame({"x": pd.Series(pd.Categorical([True, 4]))}))
    with pytest.raises(ValueError, match="Complex|boolean or complex"):
        expr.evaluate(pd.DataFrame({"x": pd.Series(pd.Categorical([4 + 0j, 9 + 0j]))}))
    with pytest.raises(ValueError, match="boolean or complex"):
        expr.evaluate(
            pd.DataFrame(
                {"x": pd.Series([complex(float("nan"), float("nan")), 4.0], dtype="object")}
            )
        )
    with pytest.raises(ValueError, match="Boolean"):
        expr.evaluate(pd.DataFrame({"x": pd.Series([np.bool_(True), np.bool_(False)])}))

    # F02: Empty strings, whitespace strings, NaN lexical tokens, negative lexical underflow
    with pytest.raises(ValueError):
        expr.evaluate(pd.DataFrame({"x": pd.Series(["4.0", ""])}))
    with pytest.raises(ValueError):
        expr.evaluate(pd.DataFrame({"x": pd.Series(["4.0", "   "])}))
    with pytest.raises(ValueError):
        expr.evaluate(pd.DataFrame({"x": pd.Series(["4.0", "NaN"])}))
    with pytest.raises(ValueError, match="non-negative"):
        expr.evaluate(pd.DataFrame({"x": pd.Series(["4.0", "-1e-400"])}))

    # Decimal operands: negative underflow rejected, signed -0.0 & valid preserved, inf rejected
    with pytest.raises(ValueError, match="non-negative"):
        expr.evaluate(
            pd.DataFrame({"x": pd.Series([Decimal("-1e-400"), Decimal("4")], dtype=object)})
        )
    dec_ok = expr.evaluate(
        pd.DataFrame({"x": pd.Series([Decimal("-0.0"), Decimal("4")], dtype=object)})
    )
    assert dec_ok.iloc[0] == 0.0
    assert dec_ok.iloc[1] == 2.0
    with pytest.raises(OverflowError, match="non-finite"):
        expr.evaluate(
            pd.DataFrame({"x": pd.Series([Decimal("Infinity"), Decimal("4")], dtype=object)})
        )

    # F02: Masked non-finite payload in FloatingArray is genuinely missing; unmasked inf is rejected
    masked_inf = pd.Series(
        pd.arrays.FloatingArray(np.array([4.0, np.inf]), mask=np.array([False, True]))
    )
    out_masked = expr.evaluate(pd.DataFrame({"x": masked_inf}))
    assert out_masked.iloc[0] == 2.0
    assert pd.isna(out_masked.iloc[1])
    unmasked_inf = pd.Series(
        pd.arrays.FloatingArray(np.array([4.0, np.inf]), mask=np.array([False, False]))
    )
    with pytest.raises(OverflowError, match="non-finite"):
        expr.evaluate(pd.DataFrame({"x": unmasked_inf}))


# ---------------------------------------------------------------------------
# C. Expression security
# ---------------------------------------------------------------------------


def test_sqrt_security_and_recursive_allowlist() -> None:
    # Valid nested expressions
    nested = BinaryExpr(
        op=BinaryOperator.DIV,
        left=SqrtExpr(operand=UnitScaleExpr(operand=ColumnRef(name="a"), factor=4.0)),
        right=ConstantValue(value=2.0),
    )
    validate_row_local_transform(nested)
    assert nested.referenced_columns() == frozenset({"a"})

    # Missing dependency column raises KeyError
    with pytest.raises(KeyError):
        nested.evaluate(pd.DataFrame({"b": [1.0, 2.0]}))

    # Malicious SqrtExpr subclass rejected by exact-type allowlist
    class MaliciousSqrt(SqrtExpr):
        def evaluate(self, frame: pd.DataFrame) -> pd.Series:  # pragma: no cover
            return pd.Series([0.0] * len(frame), index=frame.index)

    mal = MaliciousSqrt(operand=ColumnRef(name="a"))
    with pytest.raises(TypeError, match="Unsupported row-local expression node"):
        validate_row_local_transform(mal)

    # Malicious nested operand inside valid outer SqrtExpr rejected recursively
    class MaliciousCol(ColumnRef):
        pass

    outer_valid = SqrtExpr(operand=MaliciousCol(name="a"))
    with pytest.raises(TypeError, match="Unsupported row-local expression node"):
        validate_row_local_transform(outer_valid)

    # Extra fields and invalid discriminator rejected by Pydantic
    adapter = TypeAdapter(RowLocalExpr)
    with pytest.raises(ValidationError):
        adapter.validate_python(
            {"kind": "sqrt", "operand": {"kind": "column", "name": "a"}, "extra": 1}
        )
    with pytest.raises(ValidationError):
        adapter.validate_python({"kind": "eval", "operand": {"kind": "column", "name": "a"}})


# ---------------------------------------------------------------------------
# D. Row-locality and determinism
# ---------------------------------------------------------------------------


def test_sqrt_row_locality_determinism_and_index_alignment() -> None:
    expr = SqrtExpr(
        operand=BinaryExpr(
            op=BinaryOperator.ADD,
            left=ColumnRef(name="a"),
            right=ColumnRef(name="b"),
        )
    )
    df = pd.DataFrame(
        {"a": [1.0, 7.0, 12.0, np.nan], "b": [3.0, 2.0, 4.0, 5.0]},
        index=[10, 20, 30, 40],
    )
    snapshot = df.copy(deep=True)
    full_out = expr.evaluate(df)

    # Input DataFrame immutability & exact index preservation
    pd.testing.assert_frame_equal(df, snapshot)
    assert list(full_out.index) == [10, 20, 30, 40]

    # Row permutation invariance
    perm_df = df.iloc[[2, 0, 3, 1]]
    perm_out = expr.evaluate(perm_df)
    pd.testing.assert_series_equal(perm_out.loc[[10, 20, 30, 40]], full_out)

    # Single-row vs full-batch equivalence and unrelated-row modification invariance
    for pos, idx_label in enumerate(df.index):
        single_out = expr.evaluate(df.iloc[[pos]])
        if pd.isna(full_out.iloc[pos]):
            assert pd.isna(single_out.iloc[0])
        else:
            assert single_out.iloc[0] == full_out.iloc[pos]
        assert single_out.index.tolist() == [idx_label]

    # F04.3: Actual unrelated-row modification invariance
    modified_df = df.copy(deep=True)
    modified_df.iloc[2, modified_df.columns.get_loc("x" if "x" in modified_df.columns else "a")] = (
        999.0
    )
    modified_out = expr.evaluate(modified_df)
    assert modified_out.iloc[0] == full_out.iloc[0]
    assert modified_out.iloc[1] == full_out.iloc[1]
    assert pd.isna(modified_out.iloc[3])

    # Duplicate index labels preserved
    dup_df = pd.DataFrame({"a": [4.0, np.nan, 9.0], "b": [0.0, 1.0, 7.0]}, index=[5, 5, 6])
    dup_out = expr.evaluate(dup_df)
    assert dup_out.index.tolist() == [5, 5, 6]
    assert dup_out.iloc[0] == 2.0
    assert pd.isna(dup_out.iloc[1])
    assert dup_out.iloc[2] == 4.0


# ---------------------------------------------------------------------------
# E. Serialization and compatibility
# ---------------------------------------------------------------------------


def test_sqrt_serialization_and_fingerprint_stability(tmp_path: Path) -> None:
    adapter = TypeAdapter(RowLocalExpr)
    expr = WhereExpr(
        condition=BinaryExpr(
            op=BinaryOperator.GT, left=ColumnRef(name="a"), right=ConstantValue(value=0.0)
        ),
        when_true=SqrtExpr(operand=UnitScaleExpr(operand=ColumnRef(name="a"), factor=10.0)),
        when_false=ConstantValue(value=0.0),
    )
    raw_json = json.dumps(expr.model_dump(mode="json"), sort_keys=True)
    restored = adapter.validate_json(raw_json)
    assert restored == expr
    assert json.dumps(restored.model_dump(mode="json"), sort_keys=True) == raw_json

    storage = LocalDatasetArtifactStorage(tmp_path)
    fe1 = DeterministicFeatureEngineer(
        storage,
        derived_specs=(
            DerivedFeatureSpec(feature_name="f", transform=SqrtExpr(operand=ColumnRef(name="a"))),
        ),
    )
    fe2 = DeterministicFeatureEngineer(
        storage,
        derived_specs=(
            DerivedFeatureSpec(feature_name="f", transform=SqrtExpr(operand=ColumnRef(name="b"))),
        ),
    )
    assert fe1._configuration_sha256 != fe2._configuration_sha256


# ---------------------------------------------------------------------------
# F. Feature engineering integration
# ---------------------------------------------------------------------------


def test_sqrt_feature_engineer_integration_and_blocking(tmp_path: Path) -> None:
    contract = _build_fe_contract(output_nullable=False)
    specs = (
        # Intentionally out of dependency order to verify topological sorting
        DerivedFeatureSpec(
            feature_name="scaled_sqrt_x",
            transform=UnitScaleExpr(operand=ColumnRef(name="sqrt_x"), factor=2.0),
        ),
        DerivedFeatureSpec(
            feature_name="sqrt_x",
            transform=SqrtExpr(operand=ColumnRef(name="x")),
        ),
    )

    storage, ctx, art = _store_cleaned_artifact(
        tmp_path / "valid",
        "record_key,x,y\nk1,4.0,1.0\nk2,9.0,2.0\nk3,16.0,3.0\n",
        contract,
    )
    fe = DeterministicFeatureEngineer(storage, derived_specs=specs)
    res = fe.engineer(context=ctx, artifact=art, contract=contract)
    assert res.status == ExecutionStatus.SUCCEEDED
    assert res.output_artifact is not None
    with storage.open_verified(
        factory_id=ctx.factory_id, reference=res.output_artifact.reference
    ) as stream:
        out_df = pd.read_csv(stream)
    assert out_df["sqrt_x"].tolist() == [2.0, 3.0, 4.0]
    assert out_df["scaled_sqrt_x"].tolist() == [4.0, 6.0, 8.0]

    # Negative operand blocks execution and publishes no engineered artifact
    storage_neg, ctx_neg, art_neg = _store_cleaned_artifact(
        tmp_path / "neg",
        "record_key,x,y\nk1,4.0,1.0\nk2,-1.0,2.0\n",
        contract,
    )
    res_neg = DeterministicFeatureEngineer(storage_neg, derived_specs=specs).engineer(
        context=ctx_neg, artifact=art_neg, contract=contract
    )
    assert res_neg.status == ExecutionStatus.BLOCKED
    assert res_neg.output_artifact is None

    # Undeclared dependency blocks before evaluation
    bad_spec = (
        DerivedFeatureSpec(
            feature_name="sqrt_x",
            transform=SqrtExpr(operand=ColumnRef(name="undeclared_col")),
        ),
    )
    res_bad = DeterministicFeatureEngineer(storage, derived_specs=bad_spec).engineer(
        context=ctx, artifact=art, contract=contract
    )
    assert res_bad.status == ExecutionStatus.BLOCKED
    assert res_bad.output_artifact is None

    # Missing value governed by output contract (REJECT blocks, IMPUTE nullable succeeds)
    storage_na, ctx_na, art_na = _store_cleaned_artifact(
        tmp_path / "na_reject",
        "record_key,x,y\nk1,4.0,1.0\nk2,,2.0\n",
        contract,
    )
    res_na_reject = DeterministicFeatureEngineer(storage_na, derived_specs=specs).engineer(
        context=ctx_na, artifact=art_na, contract=contract
    )
    assert res_na_reject.status == ExecutionStatus.BLOCKED
    assert res_na_reject.output_artifact is None

    # F04.6: Structured failure codes for negative SQRT operand and undeclared dependency
    assert res_neg.report is not None and any(
        i.code == "DERIVED_FEATURE_COMPUTATION_FAILED" for i in res_neg.report.issues
    )
    assert res_bad.report is not None and any(
        i.code == "UNDECLARED_TRANSFORM_DEPENDENCY" for i in res_bad.report.issues
    )

    # F04.5: MissingValuePolicy.ALLOW preserves <NA> in derived output
    contract_allow = _build_fe_contract(output_nullable=True)
    storage_na2, ctx_na2, art_na2 = _store_cleaned_artifact(
        tmp_path / "na_allow",
        "record_key,x,y\nk1,4.0,1.0\nk2,,2.0\n",
        contract_allow,
    )
    res_na_ok = DeterministicFeatureEngineer(storage_na2, derived_specs=specs).engineer(
        context=ctx_na2, artifact=art_na2, contract=contract_allow
    )
    assert res_na_ok.status == ExecutionStatus.SUCCEEDED
    assert res_na_ok.output_artifact is not None

    # F04.5: MissingValuePolicy.IMPUTE is distinct from ALLOW (imputes or blocks if un-imputable)
    imputed_feats = tuple(
        f.model_copy(update={"missing_policy": MissingValuePolicy.IMPUTE})
        if f.name in {"sqrt_x", "scaled_sqrt_x"}
        else f
        for f in contract_allow.features
    )
    contract_impute = contract_allow.model_copy(update={"features": imputed_feats})
    res_na_impute = DeterministicFeatureEngineer(storage_na2, derived_specs=specs).engineer(
        context=ctx_na2, artifact=art_na2, contract=contract_impute
    )
    assert res_na_impute.status == ExecutionStatus.SUCCEEDED
    assert res_na_impute.output_artifact is not None
    with storage_na2.open_verified(
        factory_id=ctx_na2.factory_id, reference=res_na_impute.output_artifact.reference
    ) as stream:
        imputed_df = pd.read_csv(stream)
    # Feature engineering preserves missingness for downstream IMPUTE policy (unlike REJECT)
    assert pd.isna(imputed_df["sqrt_x"].iloc[1])


def test_f03_f04_shared_arithmetic_compatibility_and_governance(tmp_path: Path) -> None:
    """F03/F04: Shared numeric helper compatibility, historical stability, and lineage/readiness."""
    from taqamind.core.interfaces import RecordScope, SplitConfiguration, SplitStrategy
    from taqamind.core.lineage import LocalRecordLineageRegistry, RecordMembershipBuilder
    from taqamind.core.readiness import CoreTrainingReadinessChecker
    from taqamind.core.registry import LocalDatasetRegistry
    from taqamind.core.splitting import (
        CoreDatasetSplitter,
        CoreLeakageValidator,
        LocalRecordUsageRegistry,
    )

    # F03: BinaryExpr & UnitScaleExpr preserve valid behavior and reject categorical bool+int / ""
    df_arith = pd.DataFrame(
        {"a": pd.Series([10, 20, pd.NA], dtype="Int64"), "b": pd.Series([2.0, 4.0, 5.0])}
    )
    add_res = BinaryExpr(
        op=BinaryOperator.ADD, left=ColumnRef(name="a"), right=ColumnRef(name="b")
    ).evaluate(df_arith)
    assert add_res.iloc[0] == 12.0
    assert pd.isna(add_res.iloc[2])
    scale_res = UnitScaleExpr(operand=ColumnRef(name="a"), factor=0.5).evaluate(df_arith)
    assert scale_res.iloc[1] == 10.0

    for bad_df in (
        pd.DataFrame({"a": pd.Series(pd.Categorical([True, 4])), "b": [1.0, 2.0]}),
        pd.DataFrame({"a": ["1.0", ""], "b": [1.0, 2.0]}),
    ):
        with pytest.raises(ValueError):
            BinaryExpr(
                op=BinaryOperator.ADD, left=ColumnRef(name="a"), right=ColumnRef(name="b")
            ).evaluate(bad_df)

    # F04.1 & F04.2: Historical expression JSON & configuration SHA-256 stability vs 010dcda
    hist_expr = BinaryExpr(
        op=BinaryOperator.SAFE_DIV,
        left=UnitScaleExpr(operand=ColumnRef(name="a"), factor=2.0),
        right=ConstantValue(value=10.0),
    )
    hist_json = json.dumps(hist_expr.model_dump(mode="json"), sort_keys=True)
    assert TypeAdapter(RowLocalExpr).validate_json(hist_json) == hist_expr
    fe_hist = DeterministicFeatureEngineer(
        LocalDatasetArtifactStorage(tmp_path / "hist"),
        derived_specs=(DerivedFeatureSpec(feature_name="r", transform=hist_expr),),
    )
    assert (
        fe_hist._configuration_sha256
        == "2a6dddc1838a1f60cdb59580c02a4ea8ba5c7c078831199664e6ef40fb264cc3"
    )

    # F04.8: Unsupported nested expression rejected at DerivedFeatureSpec boundary
    class MaliciousCol(ColumnRef):
        pass

    with pytest.raises(TypeError, match="Unsupported row-local expression node"):
        DerivedFeatureSpec(
            feature_name="sqrt_x",
            transform=SqrtExpr(operand=MaliciousCol(name="x")),
        )

    # F04.7: SQRT-derived engineered artifact works through lineage -> readiness -> split -> leakage
    contract = _build_fe_contract(output_nullable=False)
    rows = ["record_key,x,y"] + [f"r{i},{float((i + 1) ** 2)},{float(i + 1)}" for i in range(15)]
    lineage_storage = LocalDatasetArtifactStorage(tmp_path / "lineage" / "storage")
    ds_reg = LocalDatasetRegistry(tmp_path / "reg", lineage_storage)
    storage, ctx, cleaned_art = _store_cleaned_artifact(
        tmp_path / "lineage", "\n".join(rows) + "\n", contract, ds_reg=ds_reg
    )
    specs = (
        DerivedFeatureSpec(feature_name="sqrt_x", transform=SqrtExpr(operand=ColumnRef(name="x"))),
        DerivedFeatureSpec(
            feature_name="scaled_sqrt_x",
            transform=UnitScaleExpr(operand=ColumnRef(name="sqrt_x"), factor=2.0),
        ),
    )
    eng_res = DeterministicFeatureEngineer(storage, derived_specs=specs).engineer(
        context=ctx, artifact=cleaned_art, contract=contract
    )
    assert eng_res.status == ExecutionStatus.SUCCEEDED
    assert eng_res.output_artifact is not None

    ds_reg.register(factory_id=ctx.factory_id, artifact=eng_res.output_artifact)
    lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
    scope = RecordScope(
        factory_id=ctx.factory_id,
        domain=ctx.domain,
        process=ctx.process,
        dataset_id=ctx.dataset_id,
        identity_namespace="production_record",
    )
    RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg).build_and_register(
        context=ctx, artifact=eng_res.output_artifact, contract=contract, scope=scope
    )
    readiness = CoreTrainingReadinessChecker(storage, lin_reg).assess(
        context=ctx, artifact=eng_res.output_artifact, contract=contract
    )
    assert readiness.eligible_for_split
    manifest = CoreDatasetSplitter(storage, lin_reg).split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.RANDOM,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="REM-06 SQRT lineage/readiness compatibility",
        ),
    )
    usage_reg = LocalRecordUsageRegistry(tmp_path / "reg")
    leak = CoreLeakageValidator(storage, lin_reg, usage_reg).validate(
        readiness=readiness, manifest=manifest
    )
    assert leak.eligible_for_training


# ---------------------------------------------------------------------------
# G. Textile compatibility
# ---------------------------------------------------------------------------


def test_textile_knitting_tightness_declarative_equivalence() -> None:
    """Verify declarative K = sqrt(tex) / (stitch_mm / 10) against existing domain formula."""
    k_expr = BinaryExpr(
        op=BinaryOperator.SAFE_DIV_POSITIVE,
        left=SqrtExpr(operand=ColumnRef(name="yarn_count_tex_1")),
        right=UnitScaleExpr(operand=ColumnRef(name="stitch_length_mm"), factor=0.1),
    )
    validate_row_local_transform(k_expr)
    assert k_expr.referenced_columns() == frozenset({"yarn_count_tex_1", "stitch_length_mm"})

    # Valid numerical examples: (25, 5)->10, (36, 3)->20, (16, 4)->10
    df_valid = pd.DataFrame(
        {
            "yarn_count_tex_1": [25.0, 36.0, 16.0, 20.0],
            "stitch_length_mm": [5.0, 3.0, 4.0, 2.5],
        }
    )
    decl_out = k_expr.evaluate(df_valid)
    func_out = compute_knitting_tightness_factor(
        df_valid["yarn_count_tex_1"], df_valid["stitch_length_mm"]
    )
    np.testing.assert_allclose(
        decl_out.to_numpy(dtype=np.float64),
        func_out.to_numpy(dtype=np.float64),
        rtol=1e-15,
        atol=0.0,
    )
    assert decl_out.iloc[0] == pytest.approx(10.0)
    assert decl_out.iloc[1] == pytest.approx(20.0)
    assert decl_out.iloc[2] == pytest.approx(10.0)

    # Missing inputs yield missing output in both
    df_missing = pd.DataFrame(
        {
            "yarn_count_tex_1": pd.Series([25.0, pd.NA, 16.0], dtype="Float64"),
            "stitch_length_mm": pd.Series([5.0, 4.0, pd.NA], dtype="Float64"),
        }
    )
    decl_missing = k_expr.evaluate(df_missing)
    assert decl_missing.iloc[0] == pytest.approx(10.0)
    assert pd.isna(decl_missing.iloc[1])
    assert pd.isna(decl_missing.iloc[2])

    # Non-positive stitch length yields <NA> via SAFE_DIV_POSITIVE (matches NaN in formula)
    df_zero_stitch = pd.DataFrame({"yarn_count_tex_1": [25.0], "stitch_length_mm": [0.0]})
    assert pd.isna(k_expr.evaluate(df_zero_stitch).iloc[0])
    assert pd.isna(
        compute_knitting_tightness_factor(
            df_zero_stitch["yarn_count_tex_1"], df_zero_stitch["stitch_length_mm"]
        ).iloc[0]
    )

    # Domain distinction: mathematical SQRT allows 0 (K=0.0), whereas Textile formula requires > 0
    df_zero_tex = pd.DataFrame({"yarn_count_tex_1": [0.0], "stitch_length_mm": [5.0]})
    assert k_expr.evaluate(df_zero_tex).iloc[0] == 0.0
    assert pd.isna(
        compute_knitting_tightness_factor(
            df_zero_tex["yarn_count_tex_1"], df_zero_tex["stitch_length_mm"]
        ).iloc[0]
    )

    # Negative tex fails closed in SqrtExpr even when wrapped inside eager WhereExpr
    guarded = WhereExpr(
        condition=BinaryExpr(
            op=BinaryOperator.GT,
            left=ColumnRef(name="yarn_count_tex_1"),
            right=ConstantValue(value=0.0),
        ),
        when_true=k_expr,
        when_false=ConstantValue(value=0.0),
    )
    with pytest.raises(ValueError, match="non-negative"):
        guarded.evaluate(pd.DataFrame({"yarn_count_tex_1": [-4.0], "stitch_length_mm": [5.0]}))
