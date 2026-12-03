"""TX-B04 Adversarial Regression Suite: Safe CSV Ingestion & Textile Unit Mapping.

Covers all 17 required adversarial, numerical, lexical, security, and provenance
scenarios for `UnitAwareColumnMapperAdapter` on WP05 Shared Core.
"""

from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np
import pandas as pd
import pytest

from taqamind.core.contracts import (
    DatasetContract,
    DatasetPurpose,
    DataType,
    FeatureAvailability,
    FeatureConstraints,
    FeatureContract,
    FeatureOrigin,
    FeatureRole,
    MissingValuePolicy,
    PipelineStage,
)
from taqamind.core.ingestion import CsvDataIngestion, CsvResourcePolicy
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    ApprovedMapping,
    ArtifactFormat,
    ArtifactIntegrityError,
    ArtifactReference,
    ArtifactScopeError,
    ColumnMappingEntry,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMetadata,
    DatasetState,
    ExecutionStatus,
    MappingMethod,
    MappingProposal,
    PipelineContext,
    TransformationRecord,
    calculate_bytes_sha256,
)
from taqamind.core.mapping.unit_conversion import InvalidConversionValueError, UnitConverter
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.core.validation import ContractSemanticValidator
from taqamind.domains.textile.adapters.unit_mapper import UnitAwareColumnMapperAdapter
from taqamind.domains.textile.common.units import (
    UnsupportedUnitConversionError,
    convert_unit_value,
    get_unit_conversion_factor,
)
from taqamind.domains.textile.knitting import (
    KNITTING_PROCESS_ID,
    KNITTING_TASK_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
    generate_synthetic_knitting_prediction_frame,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.weaving import (
    WEAVING_PROCESS_ID,
    WEAVING_TASK_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
)


def _stage_ingested_via_core(
    storage: LocalDatasetArtifactStorage,
    *,
    factory_id: UUID,
    contract: DatasetContract,
    process_id: str,
    task_id: str,
    raw_bytes: bytes,
    purpose: DatasetPurpose = DatasetPurpose.TRAINING,
) -> tuple[PipelineContext, DatasetArtifact]:
    """Store RAW bytes and ingest through Core CsvDataIngestion."""
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(raw_bytes),
        size_bytes=len(raw_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(raw_bytes))
    rev_id = uuid4()
    raw_meta = DatasetMetadata(
        revision_id=rev_id,
        root_revision_id=rev_id,
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_id=task_id,
        task_version="1.0.0",
        target_version=contract.target.version,
        source_file_sha256=ref.content_sha256,
        state=DatasetState.RAW,
        row_count=None,
        columns=(),
    )
    ctx = PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=rev_id,
        domain="textile",
        process=process_id,
        task_id=task_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version=contract.target.version,
        purpose=purpose,
        model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
    )
    ing = CsvDataIngestion(storage).ingest(
        context=ctx,
        artifact=DatasetArtifact(metadata=raw_meta, reference=ref),
        contract=contract,
    )
    assert ing.status == ExecutionStatus.SUCCEEDED and ing.output_artifact is not None
    return ctx, ing.output_artifact


def _stage_raw_ingested_bytes(
    storage: LocalDatasetArtifactStorage,
    *,
    factory_id: UUID,
    contract: DatasetContract,
    process_id: str,
    task_id: str,
    csv_bytes: bytes,
    column_names: tuple[str, ...],
    row_count: int,
    purpose: DatasetPurpose = DatasetPurpose.TRAINING,
) -> tuple[PipelineContext, DatasetArtifact]:
    """Directly stage an INGESTED artifact with arbitrary bytes for adversarial CSV tests."""
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(csv_bytes),
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(csv_bytes))
    root_id = uuid4()
    rev_id = uuid4()
    meta = DatasetMetadata(
        revision_id=rev_id,
        root_revision_id=root_id,
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_id=task_id,
        task_version="1.0.0",
        target_version=contract.target.version,
        source_file_sha256=ref.content_sha256,
        state=DatasetState.INGESTED,
        row_count=row_count,
        columns=tuple(DatasetColumnSchema(name=c, physical_dtype="string") for c in column_names),
        transformation=TransformationRecord(
            execution_id=uuid4(),
            parent_revision_id=root_id,
            stage=PipelineStage.INGESTION,
            operation="ingest_csv",
            implementation_version="0.3.0",
            description="Adversarial test fixture.",
        ),
    )
    ctx = PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=rev_id,
        domain="textile",
        process=process_id,
        task_id=task_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version=contract.target.version,
        purpose=purpose,
        model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
    )
    return ctx, DatasetArtifact(metadata=meta, reference=ref)


def _approve_with_units(
    mapper: UnitAwareColumnMapperAdapter,
    ctx: PipelineContext,
    artifact: DatasetArtifact,
    contract: DatasetContract,
    overrides: dict[str, str],
) -> ApprovedMapping:
    proposal = mapper.propose_mapping(context=ctx, artifact=artifact, contract=contract)
    entries = tuple(
        e.model_copy(update={"source_unit": overrides[e.canonical_column]})
        if e.canonical_column in overrides
        else (
            e.model_copy(update={"source_unit": e.canonical_unit})
            if e.canonical_unit is not None and e.source_unit is None
            else e
        )
        for e in proposal.entries
    )
    return ApprovedMapping(
        proposal=proposal.model_copy(update={"entries": entries}),
        approved_by="tx_b04_test",
        confirmed_source_columns=tuple(e.source_column for e in entries),
    )


def _read_lexical(
    storage: LocalDatasetArtifactStorage,
    factory_id: UUID,
    artifact: DatasetArtifact,
) -> pd.DataFrame:
    reader = SafeCsvReader(resource_policy=CsvResourcePolicy())
    with storage.open_verified(factory_id=factory_id, reference=artifact.reference) as stream:
        return reader.read_stream(stream)


# ---------------------------------------------------------------------------
# 1. Physical Unit Conversions & Mixed Valid CSV (Weaving + Knitting)
# ---------------------------------------------------------------------------


def test_textile_physical_unit_conversions_and_reciprocal_density() -> None:
    """Verify exact SI relationships, reciprocal thread density, and non-linear rejection."""
    assert math.isclose(convert_unit_value(1.0, "yd", "m"), 0.9144, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(0.9144, "m", "yd"), 1.0, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(1.0, "in", "cm"), 2.54, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(2.54, "cm", "in"), 1.0, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(1.0, "kg", "g"), 1000.0, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(1000.0, "g", "kg"), 1.0, rel_tol=1e-12)

    # Thread densities per unit length are reciprocal to length conversion (1 in = 2.54 cm):
    # 25.4 courses/inch = 10.0 courses/cm; 10.0 courses/cm = 25.4 courses/inch.
    assert math.isclose(convert_unit_value(25.4, "CPI", "CPC"), 10.0, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(10.0, "CPC", "CPI"), 25.4, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(25.4, "WPI", "WPC"), 10.0, rel_tol=1e-12)
    assert math.isclose(convert_unit_value(10.0, "WPC", "WPI"), 25.4, rel_tol=1e-12)

    # Non-linear English Cotton Count (Ne <-> tex = 590.5 / Ne) must NOT be linear.
    with pytest.raises(UnsupportedUnitConversionError):
        get_unit_conversion_factor("Ne", "tex")
    with pytest.raises(UnsupportedUnitConversionError):
        get_unit_conversion_factor("pieces", "yd")


# ---------------------------------------------------------------------------
# 2 & 3. Canonical Identifiers & Literal Text Missing-Token Preservation
# ---------------------------------------------------------------------------


def test_identifiers_and_literal_missing_tokens_preserved_verbatim(tmp_path: Path) -> None:
    """Leading zeros, large ints, NA/NULL/NaN, 1e5, Unicode, and punctuation stay exact."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    df = generate_synthetic_weaving_training_frame(num_orders=4, batches_per_order=2, seed=7).copy()
    expected_ids = [
        "000123",
        "001",
        "1",
        "NA",
        "NULL",
        "1e5",
        "9007199254740993",
        "LOT-ÄÖÜ/01 #A",
    ]
    expected_orders = [
        "ORD-0001",
        "NA",
        "NULL",
        "NaN",
        "1e5",
        "  spaced  ",
        "CaseA",
        "casea",
    ]
    expected_constructions = [
        "NA",
        "NULL",
        "NaN",
        "Twill 3/1",
        "Plain 1/1",
        "Satin-5",
        "Poplin (40x40)",
        "Oxford / 2-ply",
    ]
    df["batch_record_id"] = expected_ids
    df["order_id"] = expected_orders
    df["fabric_construction"] = expected_constructions
    df["planned_beam_length_yds"] = [91.44] * len(df)
    df_snapshot = df.copy(deep=True)

    raw_bytes = df.to_csv(index=False).encode("utf-8")
    ctx, ing_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        task_id=WEAVING_TASK_ID,
        raw_bytes=raw_bytes,
    )
    with storage.open_verified(factory_id=factory_id, reference=ing_art.reference) as s:
        ing_bytes_before = s.read()

    mapping = _approve_with_units(mapper, ctx, ing_art, contract, {"planned_beam_length_yds": "m"})
    res = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert res.status == ExecutionStatus.SUCCEEDED
    assert res.output_artifact is not None

    # Input DataFrame & input artifact remain byte-for-byte immutable.
    pd.testing.assert_frame_equal(df, df_snapshot)
    with storage.open_verified(factory_id=factory_id, reference=ing_art.reference) as s:
        assert s.read() == ing_bytes_before

    out_df = _read_lexical(storage, factory_id, res.output_artifact)
    assert out_df["batch_record_id"].tolist() == expected_ids
    assert out_df["order_id"].tolist() == expected_orders
    assert out_df["fabric_construction"].tolist() == expected_constructions
    for val in out_df["planned_beam_length_yds"].tolist():
        assert float(val) == pytest.approx(100.0, rel=1e-10)


# ---------------------------------------------------------------------------
# 4. Optional Numeric Missing-Value Behavior
# ---------------------------------------------------------------------------


def test_optional_nullable_numeric_missing_preserved_without_fabrication(tmp_path: Path) -> None:
    """Genuine empty CSV cell in nullable numeric column stays pd.NA during unit conversion."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    base_contract = build_knitting_dataset_contract(
        confirmation=build_synthetic_knitting_confirmation()
    )
    # Add an optional nullable weight column with canonical unit 'kg'.
    opt_weight = FeatureContract(
        name="optional_sample_mass_kg",
        display_name="Optional Sample Mass (kg)",
        description="Optional nullable laboratory sample mass.",
        data_type=DataType.FLOAT,
        unit="kg",
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.MEASURED,
        required=False,
        nullable=True,
        constraints=FeatureConstraints(minimum=0.0),
        missing_policy=MissingValuePolicy.IMPUTE,
    )
    contract = base_contract.model_copy(update={"features": (*base_contract.features, opt_weight)})
    factory_id = uuid4()

    df = generate_synthetic_knitting_training_frame(num_lots=2, runs_per_lot=2, seed=11).copy()
    df["optional_sample_mass_kg"] = pd.Series([250.0, pd.NA, 1000.0, pd.NA], dtype="Float64")
    raw_bytes = df.to_csv(index=False).encode("utf-8")
    ctx, ing_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=raw_bytes,
    )
    mapping = _approve_with_units(mapper, ctx, ing_art, contract, {"optional_sample_mass_kg": "g"})
    res = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert res.status == ExecutionStatus.SUCCEEDED
    assert res.output_artifact is not None

    out_df = _read_lexical(storage, factory_id, res.output_artifact)
    assert float(out_df["optional_sample_mass_kg"].iloc[0]) == pytest.approx(0.25, rel=1e-12)
    assert pd.isna(out_df["optional_sample_mass_kg"].iloc[1])
    assert float(out_df["optional_sample_mass_kg"].iloc[2]) == pytest.approx(1.0, rel=1e-12)
    assert pd.isna(out_df["optional_sample_mass_kg"].iloc[3])

    # Required column missing value still blocked downstream by ContractSemanticValidator.
    df_req_na = df.copy()
    df_req_na.loc[df_req_na.index[0], "planned_qty_kg"] = pd.NA
    ctx2, ing_art2 = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df_req_na.to_csv(index=False).encode("utf-8"),
    )
    mapping2 = _approve_with_units(mapper, ctx2, ing_art2, contract, {"planned_qty_kg": "g"})
    res2 = mapper.apply_mapping(
        context=ctx2, artifact=ing_art2, contract=contract, mapping=mapping2
    )
    assert res2.status == ExecutionStatus.SUCCEEDED and res2.output_artifact is not None
    val_res = ContractSemanticValidator(storage).validate(
        context=ctx2, artifact=res2.output_artifact, contract=contract
    )
    assert val_res.status == ExecutionStatus.BLOCKED
    assert val_res.report is not None
    assert any(
        i.code == "MISSING_VALUES_REJECTED" and "planned_qty_kg" in i.columns
        for i in val_res.report.issues
    )


# ---------------------------------------------------------------------------
# 5, 6, 7. Invalid Numeric, Boolean, Infinity, Overflow, and Underflow
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_token",
    [
        "not_a_number",
        "NaN",
        "NA",
        "NULL",
        "   ",
        "True",
        "False",
        "inf",
        "-inf",
        "Infinity",
        "1.7e308",  # overflows float64 when multiplied by 1 / 0.9144
    ],
)
def test_invalid_numeric_boolean_inf_and_overflow_rejected(tmp_path: Path, bad_token: str) -> None:
    """Malformed tokens, booleans, inf, NaN, and overflow raise and publish no mapped artifact."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    df = generate_synthetic_weaving_training_frame(num_orders=1, batches_per_order=2, seed=5).copy()
    df["planned_beam_length_yds"] = df["planned_beam_length_yds"].astype(object)
    df.loc[df.index[0], "planned_beam_length_yds"] = bad_token
    ctx, ing_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        task_id=WEAVING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )
    mapping = _approve_with_units(mapper, ctx, ing_art, contract, {"planned_beam_length_yds": "m"})
    before_files = set((tmp_path / "blobs").rglob("*"))
    mapped = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert mapped.status == ExecutionStatus.FAILED
    assert mapped.error is not None and mapped.error.code == "UNIT_CONVERSION_FAILED"
    assert mapped.output_artifact is None
    after_files = set((tmp_path / "blobs").rglob("*"))
    assert after_files == before_files


def test_native_boolean_and_underflow_rejected(tmp_path: Path) -> None:
    """Native Python/NumPy booleans and float underflow-to-zero are rejected strictly."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    factory_id = uuid4()

    with pytest.raises(InvalidConversionValueError):
        UnitConverter(textile_measurements=True).convert_series(
            pd.Series([True, np.bool_(False)], dtype=object),
            source_unit="g",
            canonical_unit="kg",
        )

    # Underflow to zero: 1e-322 * 0.001 -> 0.0
    df = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=2, seed=5).copy()
    df["planned_qty_kg"] = df["planned_qty_kg"].astype(object)
    df.loc[df.index[0], "planned_qty_kg"] = "1e-322"
    ctx, ing_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )
    mapping = _approve_with_units(mapper, ctx, ing_art, contract, {"planned_qty_kg": "g"})
    mapped = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert mapped.status == ExecutionStatus.FAILED
    assert mapped.error is not None and "underflowed" in mapped.error.message
    assert mapped.output_artifact is None


# ---------------------------------------------------------------------------
# 8 & 9. Unsupported Unit, Identifier Conversion Block, & Pieces-to-Yard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("column_name", "bad_unit"),
    [
        ("planned_beam_length_yds", "kg"),
        ("waste_length_yds", "pieces"),
        ("warp_count_ne", "tex"),
        ("batch_record_id", "m"),
    ],
)
def test_unsupported_units_and_pieces_to_yard_fail_closed(
    tmp_path: Path, column_name: str, bad_unit: str
) -> None:
    """Unsupported conversions, Ne->tex, pieces->yd, and identifier conversions fail closed."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    df = generate_synthetic_weaving_training_frame(num_orders=1, batches_per_order=2, seed=3)
    ctx, ing_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        task_id=WEAVING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )
    mapping = _approve_with_units(mapper, ctx, ing_art, contract, {column_name: bad_unit})
    res = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert res.status == ExecutionStatus.FAILED
    assert res.output_artifact is None
    assert res.error is not None
    assert res.error.code == "UNIT_CONVERSION_FAILED"


# ---------------------------------------------------------------------------
# 10 & 11. Malformed/Duplicate Headers & Bounded Resource Limits
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("csv_bytes", "expected_code"),
    [
        (b"a,a\r\n1,2\r\n", "CSV_DUPLICATE_HEADER"),
        (b"a,\r\n1,2\r\n", "CSV_BLANK_HEADER"),
        (b"a,b\r\n1,2,3\r\n", "CSV_ROW_WIDTH_MISMATCH"),
        (b"a,b\r\n1,\x002\r\n", "CSV_PARSE_ERROR"),
        (b"\xff\xfea,b\r\n1,2\r\n", "CSV_DECODE_ERROR"),
    ],
)
def test_malformed_and_duplicate_csv_rejected_by_safe_reader(
    tmp_path: Path, csv_bytes: bytes, expected_code: str
) -> None:
    """Direct INGESTED artifacts with malformed/duplicate CSV fail closed via SafeCsvReader."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    req_cols = tuple(f.name for f in contract.all_columns if f.required)
    ctx, ing_art = _stage_raw_ingested_bytes(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        task_id=WEAVING_TASK_ID,
        csv_bytes=csv_bytes,
        column_names=req_cols,
        row_count=1,
    )
    entries = tuple(
        ColumnMappingEntry(
            source_column=c,
            canonical_column=c,
            method=MappingMethod.EXACT,
            source_unit=("m" if c == "planned_beam_length_yds" else contract.column_map[c].unit),
            canonical_unit=contract.column_map[c].unit,
            requires_confirmation=False,
        )
        for c in req_cols
    )
    mapping = ApprovedMapping(
        proposal=MappingProposal(
            factory_id=factory_id,
            execution_id=ctx.execution_id,
            dataset_revision_id=ing_art.metadata.revision_id,
            entries=entries,
        ),
        approved_by="tx_b04_test",
        confirmed_source_columns=req_cols,
    )
    res = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert res.status == ExecutionStatus.FAILED
    assert res.output_artifact is None
    assert res.error is not None
    assert res.error.code == expected_code


@pytest.mark.parametrize(
    ("policy", "expected_code"),
    [
        (
            CsvResourcePolicy(max_bytes=50, max_rows=100, max_columns=100, max_cells=1000),
            "CSV_BYTE_LIMIT_EXCEEDED",
        ),
        (
            CsvResourcePolicy(max_bytes=1024 * 1024, max_rows=2, max_columns=100, max_cells=1000),
            "CSV_ROW_LIMIT_EXCEEDED",
        ),
        (
            CsvResourcePolicy(max_bytes=1024 * 1024, max_rows=100, max_columns=3, max_cells=1000),
            "CSV_COLUMN_LIMIT_EXCEEDED",
        ),
        (
            CsvResourcePolicy(max_bytes=1024 * 1024, max_rows=100, max_columns=100, max_cells=10),
            "CSV_CELL_LIMIT_EXCEEDED",
        ),
    ],
)
def test_bounded_resource_policy_limits_enforced(
    tmp_path: Path, policy: CsvResourcePolicy, expected_code: str
) -> None:
    """Small configurable CsvResourcePolicy enforces byte/row/column/cell limits cleanly."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage, resource_policy=policy)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    df = generate_synthetic_weaving_training_frame(num_orders=2, batches_per_order=2, seed=9)
    ctx, ing_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        task_id=WEAVING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )
    mapping = _approve_with_units(mapper, ctx, ing_art, contract, {"planned_beam_length_yds": "m"})
    res = mapper.apply_mapping(context=ctx, artifact=ing_art, contract=contract, mapping=mapping)
    assert res.status == ExecutionStatus.FAILED
    assert res.output_artifact is None
    assert res.error is not None
    assert res.error.code == expected_code


# ---------------------------------------------------------------------------
# 12 & 13. Artifact Content Tamper & Factory Isolation
# ---------------------------------------------------------------------------


def test_artifact_content_mismatch_and_factory_isolation_blocked(tmp_path: Path) -> None:
    """Tampered artifact bytes fail SHA-256 verification; cross-factory access is blocked."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    factory_a = uuid4()
    factory_b = uuid4()

    df = generate_synthetic_knitting_training_frame(num_lots=2, runs_per_lot=2, seed=19)
    ctx_a, ing_art_a = _stage_ingested_via_core(
        storage,
        factory_id=factory_a,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )
    mapping_a = _approve_with_units(mapper, ctx_a, ing_art_a, contract, {"planned_qty_kg": "g"})

    # Cross-factory reference mismatch fails closed with ArtifactScopeError.
    wrong_ref = ing_art_a.reference.model_copy(update={"factory_id": factory_b})
    cross_art = ing_art_a.model_copy(update={"reference": wrong_ref})
    with pytest.raises(ArtifactScopeError):
        mapper.apply_mapping(
            context=ctx_a, artifact=cross_art, contract=contract, mapping=mapping_a
        )

    # Tamper stored blob on disk -> ArtifactIntegrityError on open_verified.
    blob_path = storage.base_dir / ing_art_a.reference.storage_key
    blob_path.write_bytes(blob_path.read_bytes() + b"\r\ntampered")
    with pytest.raises(ArtifactIntegrityError):
        mapper.apply_mapping(
            context=ctx_a, artifact=ing_art_a, contract=contract, mapping=mapping_a
        )


# ---------------------------------------------------------------------------
# 14, 15, 16, 17. Row Alignment, Parity, Target Guards, & Deterministic Provenance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_training_prediction_parity_row_alignment_and_provenance(
    tmp_path: Path, process_id: str
) -> None:
    """Verify row alignment under reordered rows/cols, training/prediction parity, and SHA-256."""
    storage = LocalDatasetArtifactStorage(tmp_path / f"blobs_{process_id}")
    mapper_a = UnitAwareColumnMapperAdapter(storage)
    mapper_b = UnitAwareColumnMapperAdapter(storage)

    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        task_id = WEAVING_TASK_ID
        key_col = "batch_record_id"
        conv_col = "planned_beam_length_yds"
        overrides = {conv_col: "m"}
        factor = 1.0 / 0.9144
        train_df = generate_synthetic_weaving_training_frame(
            num_orders=3, batches_per_order=2, seed=31
        )
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        task_id = KNITTING_TASK_ID
        key_col = "run_id"
        conv_col = "planned_qty_kg"
        overrides = {conv_col: "g", "machine_diameter_in": "cm"}
        factor = 0.001
        train_df = generate_synthetic_knitting_training_frame(num_lots=3, runs_per_lot=2, seed=31)

    # Identical authorized predictor values across TRAINING and PREDICTION (TX-B04-R07).
    pred_df = train_df.drop(columns=[contract.target.feature.name]).copy()
    train_snapshot = train_df.copy(deep=True)

    # Reverse rows & columns in prediction input to prove physical row alignment & canonical cols.
    pred_reordered = pred_df.iloc[::-1].reset_index(drop=True)
    pred_reordered = pred_reordered[list(reversed(pred_reordered.columns))]
    pred_snapshot = pred_reordered.copy(deep=True)

    factory_id = uuid4()
    t_ctx, t_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=process_id,
        task_id=task_id,
        raw_bytes=train_df.to_csv(index=False).encode("utf-8"),
        purpose=DatasetPurpose.TRAINING,
    )
    p_ctx, p_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=process_id,
        task_id=task_id,
        raw_bytes=pred_reordered.to_csv(index=False).encode("utf-8"),
        purpose=DatasetPurpose.PREDICTION,
    )
    with storage.open_verified(factory_id=factory_id, reference=t_art.reference) as s:
        t_in_bytes = s.read()
    with storage.open_verified(factory_id=factory_id, reference=p_art.reference) as s:
        p_in_bytes = s.read()

    t_map = _approve_with_units(mapper_a, t_ctx, t_art, contract, overrides)
    p_map = _approve_with_units(mapper_b, p_ctx, p_art, contract, overrides)

    t_res_1 = mapper_a.apply_mapping(
        context=t_ctx, artifact=t_art, contract=contract, mapping=t_map
    )
    t_res_2 = mapper_b.apply_mapping(
        context=t_ctx, artifact=t_art, contract=contract, mapping=t_map
    )
    p_res = mapper_b.apply_mapping(context=p_ctx, artifact=p_art, contract=contract, mapping=p_map)

    assert t_res_1.status == ExecutionStatus.SUCCEEDED and t_res_1.output_artifact is not None
    assert t_res_2.status == ExecutionStatus.SUCCEEDED and t_res_2.output_artifact is not None
    assert p_res.status == ExecutionStatus.SUCCEEDED and p_res.output_artifact is not None

    # Input DataFrame & original artifact byte-for-byte immutability.
    pd.testing.assert_frame_equal(train_df, train_snapshot)
    pd.testing.assert_frame_equal(pred_reordered, pred_snapshot)
    with storage.open_verified(factory_id=factory_id, reference=t_art.reference) as s:
        assert s.read() == t_in_bytes
    with storage.open_verified(factory_id=factory_id, reference=p_art.reference) as s:
        assert s.read() == p_in_bytes

    # Factory-scoped output artifacts & consistent MAPPED provenance.
    assert t_res_1.output_artifact.metadata.state == DatasetState.MAPPED
    assert p_res.output_artifact.metadata.state == DatasetState.MAPPED
    assert t_res_1.output_artifact.reference.factory_id == factory_id
    assert p_res.output_artifact.reference.factory_id == factory_id
    assert t_res_1.output_artifact.metadata.transformation.implementation_version == "0.4.0"
    assert p_res.output_artifact.metadata.transformation.implementation_version == "0.4.0"

    # Deterministic configuration_sha256 & identical content_sha256 across equivalent instances.
    t_cfg_1 = t_res_1.output_artifact.metadata.transformation.configuration_sha256
    t_cfg_2 = t_res_2.output_artifact.metadata.transformation.configuration_sha256
    assert t_cfg_1 is not None and len(t_cfg_1) == 64
    assert t_cfg_1 == t_cfg_2
    assert t_res_1.output_artifact.reference.content_sha256 == (
        t_res_2.output_artifact.reference.content_sha256
    )

    # UNIT_CONVERSION_APPLIED issue logged.
    assert t_res_1.report is not None
    assert any(i.code == "UNIT_CONVERSION_APPLIED" for i in t_res_1.report.issues)

    # Target present in TRAINING, excluded in PREDICTION, canonical column order enforced.
    out_train = _read_lexical(storage, factory_id, t_res_1.output_artifact)
    out_pred = _read_lexical(storage, factory_id, p_res.output_artifact)
    assert len(out_train) == len(train_df) == len(out_pred)
    assert contract.target.feature.name in out_train.columns
    assert contract.target.feature.name not in out_pred.columns
    expected_train_cols = [f.name for f in contract.all_columns if f.name in out_train.columns]
    expected_pred_cols = [f.name for f in contract.all_columns if f.name in out_pred.columns]
    assert list(out_train.columns) == expected_train_cols
    assert list(out_pred.columns) == expected_pred_cols

    # Exact physical row alignment, no dropped/duplicated records, and equal converted predictors.
    assert out_train[key_col].tolist() == train_df[key_col].astype(str).tolist()
    assert out_pred[key_col].tolist() == pred_reordered[key_col].astype(str).tolist()
    assert len(set(out_pred[key_col].tolist())) == len(out_pred)
    train_by_key = dict(
        zip(
            out_train[key_col].tolist(),
            [float(v) for v in out_train[conv_col].tolist()],
            strict=True,
        )
    )
    for idx in range(len(pred_reordered)):
        k = out_pred[key_col].iloc[idx]
        expected_val = float(pred_reordered[conv_col].iloc[idx]) * factor
        assert float(out_pred[conv_col].iloc[idx]) == pytest.approx(expected_val, rel=1e-10)
        assert float(out_pred[conv_col].iloc[idx]) == pytest.approx(train_by_key[k], rel=1e-12)


# ---------------------------------------------------------------------------
# 18. TX-B04-R01, R02, R03: Integer Unit Conversion Order, Precision & Bounds
# ---------------------------------------------------------------------------


def _build_synthetic_integer_contract(canonical_unit: str) -> DatasetContract:
    base = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    int_feat = FeatureContract(
        name="synthetic_int_mass",
        display_name="Synthetic Integer Mass",
        description="Synthetic integer canonical measurement column for TX-B04-H tests.",
        data_type=DataType.INTEGER,
        unit=canonical_unit,
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.MEASURED,
        required=False,
        nullable=True,
        constraints=FeatureConstraints(),
        missing_policy=MissingValuePolicy.IMPUTE,
    )
    return base.model_copy(update={"features": (*base.features, int_feat)})


def test_integer_unit_conversion_order_exact_fractional_and_rejections(tmp_path: Path) -> None:
    """TX-B04-R01 & R03: Scale before integrality check; reject fractional outputs & bad tokens."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_int")
    mapper = UnitAwareColumnMapperAdapter(storage)
    factory_id = uuid4()

    # 1. Fractional kg -> exact integer g, plus nullable pd.NA -> Int64
    contract_g = _build_synthetic_integer_contract("g")
    df_kg = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=4, seed=2).copy()
    df_kg["synthetic_int_mass"] = pd.Series(["1.5", "0.25", "0.001", pd.NA], dtype="string")
    ctx_g, art_g = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract_g,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df_kg.to_csv(index=False).encode("utf-8"),
    )
    map_g = _approve_with_units(mapper, ctx_g, art_g, contract_g, {"synthetic_int_mass": "kg"})
    res_g = mapper.apply_mapping(context=ctx_g, artifact=art_g, contract=contract_g, mapping=map_g)
    assert res_g.status == ExecutionStatus.SUCCEEDED and res_g.output_artifact is not None
    col_schema = next(
        c for c in res_g.output_artifact.metadata.columns if c.name == "synthetic_int_mass"
    )
    assert col_schema.physical_dtype == "Int64"
    out_g = _read_lexical(storage, factory_id, res_g.output_artifact)
    assert out_g["synthetic_int_mass"].iloc[0] == "1500"
    assert out_g["synthetic_int_mass"].iloc[1] == "250"
    assert out_g["synthetic_int_mass"].iloc[2] == "1"
    assert pd.isna(out_g["synthetic_int_mass"].iloc[3])

    # 2. Exact g -> exact integer kg (1000 g -> 1 kg)
    contract_kg = _build_synthetic_integer_contract("kg")
    df_g = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=2, seed=2).copy()
    df_g["synthetic_int_mass"] = pd.Series(["1000", "0"], dtype="string")
    ctx_kg, art_kg = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract_kg,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df_g.to_csv(index=False).encode("utf-8"),
    )
    map_kg = _approve_with_units(mapper, ctx_kg, art_kg, contract_kg, {"synthetic_int_mass": "g"})
    res_kg = mapper.apply_mapping(
        context=ctx_kg, artifact=art_kg, contract=contract_kg, mapping=map_kg
    )
    assert res_kg.status == ExecutionStatus.SUCCEEDED and res_kg.output_artifact is not None
    out_kg = _read_lexical(storage, factory_id, res_kg.output_artifact)
    assert out_kg["synthetic_int_mass"].tolist() == ["1", "0"]

    # 3. Fractional canonical outputs (1.0005 kg -> 1000.5 g; 1500 g -> 1.5 kg) & bad tokens
    bad_cases = [
        (contract_g, "kg", "1.0005"),
        (contract_kg, "g", "1500"),
        (contract_g, "kg", "True"),
        (contract_g, "kg", "bad_int"),
        (contract_g, "kg", "inf"),
        (contract_g, "kg", "NaN"),
    ]
    for bad_contract, src_unit, bad_val in bad_cases:
        bad_df = generate_synthetic_knitting_training_frame(
            num_lots=1, runs_per_lot=2, seed=3
        ).copy()
        bad_df["synthetic_int_mass"] = [bad_val, "1000"]
        b_ctx, b_art = _stage_ingested_via_core(
            storage,
            factory_id=factory_id,
            contract=bad_contract,
            process_id=KNITTING_PROCESS_ID,
            task_id=KNITTING_TASK_ID,
            raw_bytes=bad_df.to_csv(index=False).encode("utf-8"),
        )
        b_map = _approve_with_units(
            mapper, b_ctx, b_art, bad_contract, {"synthetic_int_mass": src_unit}
        )
        before_files = set((tmp_path / "blobs_int").rglob("*"))
        invalid = mapper.apply_mapping(
            context=b_ctx, artifact=b_art, contract=bad_contract, mapping=b_map
        )
        assert invalid.status == ExecutionStatus.FAILED
        assert invalid.error is not None and invalid.error.code == "UNIT_CONVERSION_FAILED"
        assert invalid.output_artifact is None
        assert set((tmp_path / "blobs_int").rglob("*")) == before_files

    # 4. Unsupported unit on integer column fails closed
    bad_unit_map = _approve_with_units(
        mapper, ctx_g, art_g, contract_g, {"synthetic_int_mass": "yd"}
    )
    bad_unit_res = mapper.apply_mapping(
        context=ctx_g, artifact=art_g, contract=contract_g, mapping=bad_unit_map
    )
    assert bad_unit_res.status == ExecutionStatus.FAILED
    assert bad_unit_res.output_artifact is None
    assert bad_unit_res.error is not None
    assert bad_unit_res.error.code == "UNIT_CONVERSION_FAILED"


def test_integer_precision_int64_bounds_and_float_rejection(tmp_path: Path) -> None:
    """TX-B04-R02: Exact lexical ints through Int64 bounds; reject overflow & imprecise floats."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_i64")
    mapper = UnitAwareColumnMapperAdapter(storage)
    factory_id = uuid4()

    # Exact lexical values: 2**53-1, 2**53, 2**53+1 (via g -> kg)
    contract_kg = _build_synthetic_integer_contract("kg")
    df_53 = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=3, seed=4).copy()
    df_53["synthetic_int_mass"] = [
        str((2**53 - 1) * 1000),
        str((2**53) * 1000),
        str((2**53 + 1) * 1000),
    ]
    ctx_53, art_53 = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract_kg,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df_53.to_csv(index=False).encode("utf-8"),
    )
    map_53 = _approve_with_units(mapper, ctx_53, art_53, contract_kg, {"synthetic_int_mass": "g"})
    res_53 = mapper.apply_mapping(
        context=ctx_53, artifact=art_53, contract=contract_kg, mapping=map_53
    )
    assert res_53.status == ExecutionStatus.SUCCEEDED and res_53.output_artifact is not None
    out_53 = _read_lexical(storage, factory_id, res_53.output_artifact)
    assert out_53["synthetic_int_mass"].tolist() == [
        str(2**53 - 1),
        str(2**53),
        str(2**53 + 1),
    ]

    # Exact signed Int64 min -(2**63) and max (2**63 - 1) via exact decimal kg -> g
    contract_g = _build_synthetic_integer_contract("g")
    df_64 = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=2, seed=4).copy()
    df_64["synthetic_int_mass"] = ["-9223372036854775.808", "9223372036854775.807"]
    ctx_64, art_64 = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract_g,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df_64.to_csv(index=False).encode("utf-8"),
    )
    map_64 = _approve_with_units(mapper, ctx_64, art_64, contract_g, {"synthetic_int_mass": "kg"})
    res_64 = mapper.apply_mapping(
        context=ctx_64, artifact=art_64, contract=contract_g, mapping=map_64
    )
    assert res_64.status == ExecutionStatus.SUCCEEDED and res_64.output_artifact is not None
    out_64 = _read_lexical(storage, factory_id, res_64.output_artifact)
    assert out_64["synthetic_int_mass"].tolist() == [str(-(2**63)), str(2**63 - 1)]

    # Overflow outside signed Int64 (both direct boundary +1 and scaling across boundary)
    for overflow_val in ("9223372036854775.808", "-9223372036854775.809", "9223372036854776"):
        df_ov = generate_synthetic_knitting_training_frame(
            num_lots=1, runs_per_lot=2, seed=4
        ).copy()
        df_ov["synthetic_int_mass"] = [overflow_val, "1"]
        o_ctx, o_art = _stage_ingested_via_core(
            storage,
            factory_id=factory_id,
            contract=contract_g,
            process_id=KNITTING_PROCESS_ID,
            task_id=KNITTING_TASK_ID,
            raw_bytes=df_ov.to_csv(index=False).encode("utf-8"),
        )
        o_map = _approve_with_units(mapper, o_ctx, o_art, contract_g, {"synthetic_int_mass": "kg"})
        invalid = mapper.apply_mapping(
            context=o_ctx, artifact=o_art, contract=contract_g, mapping=o_map
        )
        assert invalid.status == ExecutionStatus.FAILED
        assert invalid.error is not None and "signed 64-bit bounds" in invalid.error.message
        assert invalid.output_artifact is None

    # Native float64 >= 2**53 rejected because upstream float precision cannot be verified
    with pytest.raises(InvalidConversionValueError, match="float precision"):
        UnitConverter(textile_measurements=True).convert_integer_series(
            pd.Series([float(2**53)], dtype="float64"),
            source_unit="kg",
            canonical_unit="g",
        )


# ---------------------------------------------------------------------------
# 19. TX-B04-R04: Transformation Fingerprint Sensitivity
# ---------------------------------------------------------------------------


def test_transformation_fingerprint_sensitivity_and_version_provenance(tmp_path: Path) -> None:
    """TX-B04-R04: Fingerprints react to source_unit, policy, version, and conversion semantics."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_fp")
    contract = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    factory_id = uuid4()

    df = generate_synthetic_knitting_training_frame(num_lots=2, runs_per_lot=2, seed=8)
    ctx, art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )

    m_base = UnitAwareColumnMapperAdapter(storage, implementation_version="0.2.1")
    m_same = UnitAwareColumnMapperAdapter(storage, implementation_version="0.2.1")
    m_ver = UnitAwareColumnMapperAdapter(storage, implementation_version="0.2.2")
    m_pol = UnitAwareColumnMapperAdapter(
        storage,
        resource_policy=CsvResourcePolicy(
            max_bytes=2 * 1024 * 1024, max_rows=5000, max_columns=100, max_cells=50000
        ),
    )

    map_g = _approve_with_units(m_base, ctx, art, contract, {"planned_qty_kg": "g"})
    map_cm = _approve_with_units(m_base, ctx, art, contract, {"machine_diameter_in": "cm"})

    r_base = m_base.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=map_g)
    r_same = m_same.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=map_g)
    r_unit = m_base.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=map_cm)
    r_ver = m_ver.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=map_g)
    r_pol = m_pol.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=map_g)

    fp_base = r_base.output_artifact.metadata.transformation.configuration_sha256
    fp_same = r_same.output_artifact.metadata.transformation.configuration_sha256
    fp_unit = r_unit.output_artifact.metadata.transformation.configuration_sha256
    fp_ver = r_ver.output_artifact.metadata.transformation.configuration_sha256
    fp_pol = r_pol.output_artifact.metadata.transformation.configuration_sha256

    assert fp_base == fp_same
    assert fp_base != fp_unit
    assert fp_base != fp_ver
    assert fp_base != fp_pol
    assert r_ver.output_artifact.metadata.transformation.implementation_version == "0.2.2"


# ---------------------------------------------------------------------------
# 20. TX-B04-R05: Mapping Integrity & Metadata Mismatch
# ---------------------------------------------------------------------------


def test_mapping_integrity_duplicates_aliases_target_and_schema_mismatch(tmp_path: Path) -> None:
    """TX-B04-R05: Validate duplicates, aliases, units, timestamps, target, and schema mismatch."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_intg")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_knitting_dataset_contract(confirmation=build_synthetic_knitting_confirmation())
    factory_id = uuid4()

    # 1. Duplicate source and duplicate canonical destinations blocked by MappingProposal
    e1 = ColumnMappingEntry(
        source_column="run_id",
        canonical_column="run_id",
        method=MappingMethod.EXACT,
        requires_confirmation=False,
    )
    e2_dup_src = ColumnMappingEntry(
        source_column="run_id",
        canonical_column="lot_id",
        method=MappingMethod.MANUAL,
        requires_confirmation=False,
    )
    e2_dup_dst = ColumnMappingEntry(
        source_column="lot_id",
        canonical_column="run_id",
        method=MappingMethod.MANUAL,
        requires_confirmation=False,
    )
    with pytest.raises(ValueError, match="Source columns must be unique"):
        MappingProposal(
            factory_id=factory_id,
            execution_id=uuid4(),
            dataset_revision_id=uuid4(),
            entries=(e1, e2_dup_src),
        )
    with pytest.raises(ValueError, match="Canonical columns must be unique"):
        MappingProposal(
            factory_id=factory_id,
            execution_id=uuid4(),
            dataset_revision_id=uuid4(),
            entries=(e1, e2_dup_dst),
        )

    # 2. Conflicting aliases deterministically map first column and leave second unmapped
    df_alias = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=2, seed=6).copy()
    df_alias["stitch_1"] = df_alias["stitch_length_mm"]
    df_alias["stitch"] = df_alias["stitch_length_mm"]
    df_alias = df_alias.drop(columns=["stitch_length_mm"])
    a_ctx, a_art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df_alias.to_csv(index=False).encode("utf-8"),
    )
    alias_prop = mapper.propose_mapping(context=a_ctx, artifact=a_art, contract=contract)
    stitch_entries = [e for e in alias_prop.entries if e.canonical_column == "stitch_length_mm"]
    assert len(stitch_entries) == 1
    assert stitch_entries[0].source_column == "stitch_1"
    assert "stitch" in alias_prop.unmapped_columns

    # 3. Canonical unit mismatch, missing source unit, and prediction target mapping rejected
    df = generate_synthetic_knitting_training_frame(num_lots=1, runs_per_lot=2, seed=6)
    ctx, art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=KNITTING_PROCESS_ID,
        task_id=KNITTING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
    )
    prop = mapper.propose_mapping(context=ctx, artifact=art, contract=contract)

    bad_canon_entries = tuple(
        e.model_copy(update={"source_unit": "g", "canonical_unit": "g"})
        if e.canonical_column == "planned_qty_kg"
        else (
            e.model_copy(update={"source_unit": e.canonical_unit})
            if e.canonical_unit is not None
            else e
        )
        for e in prop.entries
    )
    with pytest.raises(ValueError, match="Canonical unit mismatch"):
        mapper.apply_mapping(
            context=ctx,
            artifact=art,
            contract=contract,
            mapping=ApprovedMapping(
                proposal=prop.model_copy(update={"entries": bad_canon_entries}),
                approved_by="test",
                confirmed_source_columns=tuple(e.source_column for e in bad_canon_entries),
            ),
        )

    missing_src_entries = tuple(
        e.model_copy(update={"source_unit": None})
        if e.canonical_column == "planned_qty_kg"
        else (
            e.model_copy(update={"source_unit": "g"})
            if e.canonical_column == "waste_qty_kg"
            else (
                e.model_copy(update={"source_unit": e.canonical_unit})
                if e.canonical_unit is not None
                else e
            )
        )
        for e in prop.entries
    )
    with pytest.raises(ValueError, match="Unknown source unit"):
        mapper.apply_mapping(
            context=ctx,
            artifact=art,
            contract=contract,
            mapping=ApprovedMapping(
                proposal=prop.model_copy(update={"entries": missing_src_entries}),
                approved_by="test",
                confirmed_source_columns=tuple(e.source_column for e in missing_src_entries),
            ),
        )

    # Timestamp conversion blocked
    ts_map = _approve_with_units(mapper, ctx, art, contract, {"production_date": "h"})
    ts_res = mapper.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=ts_map)
    assert ts_res.status == ExecutionStatus.FAILED
    assert ts_res.error is not None and ts_res.error.code == "UNIT_CONVERSION_FAILED"

    # Prediction mapping containing explicitly mapped target rejected
    pred_ctx = ctx.model_copy(
        update={"purpose": DatasetPurpose.PREDICTION, "model_version_id": uuid4()}
    )
    pred_map_with_target = _approve_with_units(mapper, ctx, art, contract, {"planned_qty_kg": "g"})
    with pytest.raises(ValueError, match="Prediction mapping cannot include the target"):
        mapper.apply_mapping(
            context=pred_ctx, artifact=art, contract=contract, mapping=pred_map_with_target
        )

    # 4. Input artifact row-count mismatch & column metadata mismatch -> MAPPING_SCHEMA_MISMATCH
    valid_map = _approve_with_units(mapper, ctx, art, contract, {"planned_qty_kg": "g"})
    bad_rows_art = art.model_copy(
        update={"metadata": art.metadata.model_copy(update={"row_count": 999})}
    )
    row_res = mapper.apply_mapping(
        context=ctx, artifact=bad_rows_art, contract=contract, mapping=valid_map
    )
    assert row_res.status == ExecutionStatus.FAILED
    assert row_res.error is not None and row_res.error.code == "MAPPING_SCHEMA_MISMATCH"

    reordered_cols = tuple(reversed(art.metadata.columns))
    bad_cols_art = art.model_copy(
        update={"metadata": art.metadata.model_copy(update={"columns": reordered_cols})}
    )
    col_res = mapper.apply_mapping(
        context=ctx, artifact=bad_cols_art, contract=contract, mapping=valid_map
    )
    assert col_res.status == ExecutionStatus.FAILED
    assert col_res.error is not None and col_res.error.code == "MAPPING_SCHEMA_MISMATCH"


# ---------------------------------------------------------------------------
# 21. TX-B04-R06: Missing-Value Normalization Parity (Conversion vs No-Conversion)
# ---------------------------------------------------------------------------


def test_missing_value_normalization_parity_conversion_and_no_conversion(tmp_path: Path) -> None:
    """TX-B04-R06: Whitespace-only numeric rejected on BOTH paths; literal NA preserved in text."""
    storage = LocalDatasetArtifactStorage(tmp_path / "blobs_mv")
    mapper = UnitAwareColumnMapperAdapter(storage)
    validator = ContractSemanticValidator(storage)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    # No-conversion path: whitespace-only numeric fails downstream ContractSemanticValidator
    # with INVALID_DATA_TYPE (matching Core normalize_text_missing + ContractTypeConverter),
    # while literal "NA" in text identifier is preserved verbatim.
    df = generate_synthetic_weaving_prediction_frame(num_batches=2, seed=12).copy()
    df["batch_record_id"] = ["NA", "00042"]
    df["planned_beam_length_yds"] = df["planned_beam_length_yds"].astype(object)
    df.loc[df.index[0], "planned_beam_length_yds"] = "   "

    ctx, art = _stage_ingested_via_core(
        storage,
        factory_id=factory_id,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        task_id=WEAVING_TASK_ID,
        raw_bytes=df.to_csv(index=False).encode("utf-8"),
        purpose=DatasetPurpose.PREDICTION,
    )

    # No-conversion path (delegates to Core DeterministicColumnMapper)
    no_conv_map = _approve_with_units(mapper, ctx, art, contract, {})
    no_conv_res = mapper.apply_mapping(
        context=ctx, artifact=art, contract=contract, mapping=no_conv_map
    )
    assert no_conv_res.status == ExecutionStatus.SUCCEEDED
    assert no_conv_res.output_artifact is not None
    out_nc = _read_lexical(storage, factory_id, no_conv_res.output_artifact)
    assert out_nc["batch_record_id"].tolist() == ["NA", "00042"]

    val_res = validator.validate(
        context=ctx, artifact=no_conv_res.output_artifact, contract=contract
    )
    assert val_res.status == ExecutionStatus.BLOCKED
    assert val_res.report is not None
    assert any(
        i.code == "INVALID_DATA_TYPE" and "planned_beam_length_yds" in i.columns
        for i in val_res.report.issues
    )

    # Conversion path also rejects whitespace-only numeric token consistently
    conv_map = _approve_with_units(mapper, ctx, art, contract, {"planned_beam_length_yds": "m"})
    invalid = mapper.apply_mapping(context=ctx, artifact=art, contract=contract, mapping=conv_map)
    assert invalid.status == ExecutionStatus.FAILED
    assert invalid.error is not None and invalid.error.code == "UNIT_CONVERSION_FAILED"
    assert invalid.output_artifact is None
    assert len(generate_synthetic_knitting_prediction_frame(num_runs=2, seed=12)) == 2
