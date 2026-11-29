"""REM-01 regression suite — unified v3 fingerprinting, metadata, and legacy migration safety.

Covers:
  1. Golden fingerprint vectors (historical v1, both verified historical v2 formats, authoritative
     v3 literal UTF-8 JSON vectors, cross-API parity, and unsupported version rejection).
  2. Numerical precision, semantic type distinctions, and derived feature stability.
  3. RecordIdentity business key fingerprint metadata and backward-compatible historical JSON.
  4. Legacy migration safety (Float BKs, v1, v2 typed-dict, v2 token-pair, mixed v2/v1,
     unversioned JSON, cross-identity_version guard, explicit v1 handling, inventory consistency).
  5. Canonical duplicate business key detection consistency with invalid rows & custom indices.
  6. Scope/contract preflight hardening (target_version, conflicting purpose, undeclared columns,
     unverified identity review blocking, and zero filesystem/SQLite side effects on failure).
  7. Authoritative v3 performance benchmarks.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pandas as pd
import pytest
from pydantic import ValidationError

from taqamind.core.contracts.dataset import DatasetContract, PredictionContext
from taqamind.core.contracts.domain import IndustrialTaskContract
from taqamind.core.contracts.enums import (
    ConfirmationStatus,
    DatasetPurpose,
    DataType,
    FeatureAvailability,
    FeatureOrigin,
    FeatureRole,
    MissingValuePolicy,
    PipelineStage,
    PlatformModule,
    TargetKind,
    TaskType,
)
from taqamind.core.contracts.feature import FeatureConstraints, FeatureContract
from taqamind.core.contracts.target import (
    TargetConfirmation,
    TargetContract,
    TargetDefinition,
)
from taqamind.core.interfaces import (
    FINGERPRINT_VERSION_V1,
    FINGERPRINT_VERSION_V2,
    FINGERPRINT_VERSION_V3,
    ArtifactFormat,
    ArtifactReference,
    CanonicalTypeTag,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMetadata,
    DatasetState,
    ExecutionStatus,
    FingerprintField,
    FingerprintFormat,
    PipelineContext,
    PredictionIdentityStatus,
    PredictionObservation,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchResult,
    RecordMatchStatus,
    RecordScope,
    RecordVersion,
    TransformationRecord,
    calculate_record_fingerprint,
    encode_canonical_v3_value,
    hash_canonical_v3_row,
    serialize_canonical_v3_payload,
)
from taqamind.core.lineage import (
    CanonicalizationError,
    LocalRecordLineageRegistry,
    RecordMembershipBuilder,
    ScopeLineageInventory,
    canonicalize_column,
    find_duplicate_canonical_business_keys,
    hash_canonical_v2_row,
)
from taqamind.core.preprocessing import ContractDataCleaner
from taqamind.core.registry import LocalDatasetArtifactStorage, LocalDatasetRegistry
from taqamind.core.validation import ContractSemanticValidator

# Runtime-verified historical v2 digests recorded in D:\TaqaMind_Audit\WP02_WP04_Independent_Review
VERIFIED_HISTORICAL_V2_TYPED_DICT_B001 = (
    "b8ed8dc889452ab96cd1d1eb2eb921c2de5e13a3349955d9d4a54c440b9c0044"
)
VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001 = (
    "e87c0eb1305a838005ff57f7224c2f6ed0312d19d9afac23fe588f6ad9f634d9"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_feature(
    name: str,
    *,
    dtype: DataType = DataType.STRING,
    role: FeatureRole = FeatureRole.PREDICTOR,
    availability: FeatureAvailability = FeatureAvailability.PRE_PRODUCTION,
    origin: FeatureOrigin = FeatureOrigin.RECORDED,
    required: bool = True,
    nullable: bool = False,
    missing_policy: MissingValuePolicy = MissingValuePolicy.REJECT,
    constraints: FeatureConstraints | None = None,
    allowed_values: tuple[str, ...] | None = None,
    derived_from: tuple[str, ...] = (),
) -> FeatureContract:
    resolved_constraints = constraints
    if allowed_values is not None:
        resolved_constraints = FeatureConstraints(allowed_values=allowed_values)
    return FeatureContract(
        name=name,
        display_name=name.replace("_", " ").title(),
        description=f"REM-01 test feature {name}",
        data_type=dtype,
        role=role,
        availability=availability,
        origin=origin,
        required=required,
        nullable=nullable,
        missing_policy=missing_policy,
        constraints=resolved_constraints or FeatureConstraints(),
        derived_from=derived_from,
    )


def _make_target(*, version: str = "1.0.0") -> TargetContract:
    feat = FeatureContract(
        name="waste",
        display_name="Waste",
        description="Target waste quantity",
        data_type=DataType.FLOAT,
        role=FeatureRole.TARGET,
        availability=FeatureAvailability.POST_PRODUCTION,
        origin=FeatureOrigin.MEASURED,
        unit="kg",
        constraints=FeatureConstraints(minimum=0.0),
        missing_policy=MissingValuePolicy.REJECT,
    )
    return TargetContract(
        target_id="waste_target",
        version=version,
        feature=feat,
        task_type=TaskType.REGRESSION,
        target_kind=TargetKind.QUANTITY,
        definition=TargetDefinition(definition="Industrial waste", granularity="batch"),
        confirmation=TargetConfirmation(
            status=ConfirmationStatus.CONFIRMED,
            confirmed_by="rem01_test",
            confirmed_at=datetime(2026, 1, 1, tzinfo=UTC),
        ),
    )


def _make_contract(
    *,
    dataset_id: str = "rem01_ds",
    domain: str = "textile",
    process: str = "weaving",
    bk_name: str = "batch_id",
    bk_dtype: DataType = DataType.STRING,
    bk_nullable: bool = False,
    business_keys: tuple[str, ...] | None = None,
    extra_features: tuple[FeatureContract, ...] = (),
    target_version: str = "1.0.0",
) -> DatasetContract:
    bk_policy = MissingValuePolicy.ALLOW if bk_nullable else MissingValuePolicy.REJECT
    bk_constraints = (
        FeatureConstraints(minimum=0.0, minimum_inclusive=False)
        if bk_dtype == DataType.FLOAT
        else FeatureConstraints()
    )
    bk_feat = _make_feature(
        bk_name,
        dtype=bk_dtype,
        role=FeatureRole.IDENTIFIER,
        nullable=bk_nullable,
        missing_policy=bk_policy,
        constraints=bk_constraints,
    )
    qty_feat = _make_feature(
        "qty",
        dtype=DataType.FLOAT,
        constraints=FeatureConstraints(minimum=0.0, minimum_inclusive=False),
        missing_policy=MissingValuePolicy.REJECT,
    )
    return DatasetContract(
        dataset_id=dataset_id,
        version="1.0.0",
        domain=domain,
        process=process,
        description="REM-01 test contract",
        granularity="batch",
        features=(bk_feat, qty_feat) + extra_features,
        target=_make_target(version=target_version),
        prediction_context=PredictionContext(description="Pre-production inference"),
        business_keys=business_keys if business_keys is not None else (bk_name,),
    )


def _make_scope(
    *,
    factory_id: UUID,
    dataset_id: str = "rem01_ds",
    domain: str = "textile",
    process: str = "weaving",
    identity_namespace: str = "production_record",
    identity_version: str = "1.0.0",
) -> RecordScope:
    return RecordScope(
        factory_id=factory_id,
        domain=domain,
        process=process,
        dataset_id=dataset_id,
        identity_namespace=identity_namespace,
        identity_version=identity_version,
    )


def _make_context(
    *,
    factory_id: UUID,
    dataset_id: str = "rem01_ds",
    purpose: DatasetPurpose = DatasetPurpose.TRAINING,
    target_version: str = "1.0.0",
) -> PipelineContext:
    return PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id=dataset_id,
        contract_version="1.0.0",
        task_id="waste_regression",
        task_version="1.0.0",
        target_version=target_version,
        purpose=purpose,
        model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
    )


def _make_artifact(
    storage: LocalDatasetArtifactStorage,
    *,
    factory_id: UUID,
    csv_bytes: bytes,
    columns: tuple[DatasetColumnSchema, ...],
    dataset_id: str = "rem01_ds",
    state: DatasetState = DatasetState.MAPPED,
    target_version: str = "1.0.0",
    task_id: str = "waste_regression",
    task_version: str = "1.0.0",
    dataset_registry: LocalDatasetRegistry | None = None,
) -> DatasetArtifact:
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=sha256(csv_bytes).hexdigest(),
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(csv_bytes))
    root_id = uuid4()
    stage_by_state = {
        DatasetState.MAPPED: PipelineStage.COLUMN_MAPPING,
        DatasetState.CLEANED: PipelineStage.CLEANING,
        DatasetState.ENGINEERED: PipelineStage.FEATURE_ENGINEERING,
    }
    row_count = len(csv_bytes.decode("utf-8").strip().splitlines()) - 1
    if dataset_registry is not None:
        raw_art = DatasetArtifact(
            metadata=DatasetMetadata(
                revision_id=root_id,
                root_revision_id=root_id,
                factory_id=factory_id,
                domain="textile",
                process="weaving",
                dataset_id=dataset_id,
                contract_version="1.0.0",
                task_id=task_id,
                task_version=task_version,
                target_version=target_version,
                source_file_sha256=ref.content_sha256,
                state=DatasetState.RAW,
            ),
            reference=ref,
        )
        dataset_registry.register(factory_id=factory_id, artifact=raw_art)
        parent_id = root_id
        last_art = raw_art
        for step_state, step_stage in (
            (DatasetState.INGESTED, PipelineStage.INGESTION),
            (DatasetState.MAPPED, PipelineStage.COLUMN_MAPPING),
            (DatasetState.CLEANED, PipelineStage.CLEANING),
            (DatasetState.ENGINEERED, PipelineStage.FEATURE_ENGINEERING),
        ):
            step_ref = ArtifactReference(
                factory_id=factory_id,
                format=ArtifactFormat.CSV,
                content_sha256=ref.content_sha256,
                size_bytes=ref.size_bytes,
            )
            storage.put(factory_id=factory_id, reference=step_ref, stream=BytesIO(csv_bytes))
            step_rev = uuid4()
            last_art = DatasetArtifact(
                metadata=DatasetMetadata(
                    revision_id=step_rev,
                    root_revision_id=root_id,
                    factory_id=factory_id,
                    domain="textile",
                    process="weaving",
                    dataset_id=dataset_id,
                    contract_version="1.0.0",
                    task_id=task_id,
                    task_version=task_version,
                    target_version=target_version,
                    source_file_sha256=ref.content_sha256,
                    state=step_state,
                    row_count=row_count,
                    columns=columns,
                    transformation=TransformationRecord(
                        execution_id=uuid4(),
                        parent_revision_id=parent_id,
                        stage=step_stage,
                        operation="rem01_test_stage",
                        implementation_version="1.0.0",
                        description="REM-01 test artifact",
                    ),
                ),
                reference=step_ref,
            )
            dataset_registry.register(factory_id=factory_id, artifact=last_art)
            parent_id = step_rev
            if step_state == state:
                return last_art
        return last_art

    metadata = DatasetMetadata(
        revision_id=uuid4(),
        root_revision_id=root_id,
        factory_id=factory_id,
        domain="textile",
        process="weaving",
        dataset_id=dataset_id,
        contract_version="1.0.0",
        task_id=task_id,
        task_version=task_version,
        target_version=target_version,
        source_file_sha256=ref.content_sha256,
        state=state,
        row_count=row_count,
        columns=columns,
        transformation=TransformationRecord(
            execution_id=uuid4(),
            parent_revision_id=root_id,
            stage=stage_by_state[state],
            operation="rem01_test_stage",
            implementation_version="1.0.0",
            description="REM-01 test artifact",
        ),
    )
    return DatasetArtifact(metadata=metadata, reference=ref)


BASIC_COLS = (
    DatasetColumnSchema(name="batch_id", physical_dtype="object"),
    DatasetColumnSchema(name="qty", physical_dtype="float64"),
    DatasetColumnSchema(name="waste", physical_dtype="float64"),
)


# ---------------------------------------------------------------------------
# 1. Golden vectors, cross-API parity, and version dispatch
# ---------------------------------------------------------------------------


class TestGoldenFingerprintVectors:
    """Verify exact golden SHA-256 vectors for v1, both historical v2 variants, and v3."""

    def test_historical_v2_typed_dict_exact_verified_digest(self) -> None:
        digest = calculate_record_fingerprint(
            (FingerprintField(name="batch_id", value="B001"),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V2,
        )
        assert digest == VERIFIED_HISTORICAL_V2_TYPED_DICT_B001

    def test_historical_v2_token_pair_exact_verified_digest(self) -> None:
        digest = hash_canonical_v2_row(
            namespace="business_key",
            field_pairs=[("batch_id", "str:B001")],
            version=FINGERPRINT_VERSION_V2,
        )
        assert digest == VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001
        assert VERIFIED_HISTORICAL_V2_TYPED_DICT_B001 != VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001

    def test_historical_v1_golden_vector_from_literal_spec_bytes(self) -> None:
        expected_bytes = (
            b'{"fields":{"batch_id":"B001"},"namespace":"business_key","version":"1.0.0"}'
        )
        expected_digest = sha256(expected_bytes).hexdigest()
        actual = calculate_record_fingerprint(
            (FingerprintField(name="batch_id", value="B001"),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V1,
        )
        assert actual == expected_digest

    def test_v3_single_field_golden_vector_and_cross_api_parity(self) -> None:
        expected_bytes = (
            b'{"fields":{"batch_id":{"t":"str","v":"B001"}},'
            b'"namespace":"business_key","version":"3.0.0"}'
        )
        expected_digest = sha256(expected_bytes).hexdigest()

        raw_payload = serialize_canonical_v3_payload(
            namespace="business_key",
            fields=[("batch_id", {"t": "str", "v": "B001"})],
        )
        assert raw_payload == expected_bytes

        via_row_hasher = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("B001", data_type=DataType.STRING))],
        )
        via_interface_api = calculate_record_fingerprint(
            (FingerprintField(name="batch_id", value="B001", data_type=DataType.STRING),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V3,
        )
        via_interface_untyped = calculate_record_fingerprint(
            (FingerprintField(name="batch_id", value="B001"),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V3,
        )

        assert via_row_hasher == expected_digest
        assert via_interface_api == expected_digest
        assert via_interface_untyped == expected_digest
        assert expected_digest != VERIFIED_HISTORICAL_V2_TYPED_DICT_B001
        assert expected_digest != VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001

    def test_v3_composite_multi_type_with_schema_provenance_golden_vector(self) -> None:
        expected_bytes = (
            b'{"fields":{'
            b'"active":{"t":"bool","v":true},'
            b'"batch_id":{"t":"str","v":"B001"},'
            b'"count":{"t":"int","v":"9007199254740993"},'
            b'"note":{"t":"null","v":null},'
            b'"qty":{"t":"float","v":"0x1.0000000000000p+0"},'
            b'"shift":{"t":"cat","v":"A"}'
            b"},"
            b'"namespace":"record_content",'
            b'"schema":['
            b'["active","boolean"],'
            b'["batch_id","string"],'
            b'["count","integer"],'
            b'["note","string"],'
            b'["qty","float"],'
            b'["shift","category"]'
            b"],"
            b'"version":"3.0.0"}'
        )
        expected_digest = sha256(expected_bytes).hexdigest()

        # Deliberately pass unsorted field order and unsorted schema_provenance order.
        fields_unsorted = (
            FingerprintField(name="shift", value="A", data_type=DataType.CATEGORY),
            FingerprintField(name="qty", value=1.0, data_type=DataType.FLOAT),
            FingerprintField(name="note", value=None, data_type=DataType.STRING),
            FingerprintField(name="count", value=9_007_199_254_740_993, data_type=DataType.INTEGER),
            FingerprintField(name="batch_id", value="B001", data_type=DataType.STRING),
            FingerprintField(name="active", value=True, data_type=DataType.BOOLEAN),
        )
        schema_unsorted = [
            ["shift", "category"],
            ["qty", "float"],
            ["note", "string"],
            ["count", "integer"],
            ["batch_id", "string"],
            ["active", "boolean"],
        ]

        h_interface = calculate_record_fingerprint(
            fields_unsorted,
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
            schema_provenance=schema_unsorted,
        )
        h_row = hash_canonical_v3_row(
            namespace="record_content",
            fields=[
                (f.name, encode_canonical_v3_value(f.value, data_type=f.data_type))
                for f in reversed(fields_unsorted)
            ],
            schema_provenance=list(reversed(schema_unsorted)),
            version=FINGERPRINT_VERSION_V3,
        )

        assert h_interface == expected_digest
        assert h_row == expected_digest

    @pytest.mark.parametrize("bad_version", ["2.1.0", "4.0.0", "0.9.0", "unknown"])
    def test_unsupported_versions_raise_explicitly(self, bad_version: str) -> None:
        field = (FingerprintField(name="batch_id", value="B001"),)
        with pytest.raises(ValueError, match="UNSUPPORTED_FINGERPRINT_VERSION"):
            calculate_record_fingerprint(field, namespace="business_key", version=bad_version)
        with pytest.raises(ValueError, match="UNSUPPORTED_FINGERPRINT_VERSION"):
            hash_canonical_v3_row(
                namespace="business_key",
                fields=[("batch_id", {"t": "str", "v": "B001"})],
                version=bad_version,
            )
        with pytest.raises(ValueError, match="UNSUPPORTED_FINGERPRINT_VERSION"):
            hash_canonical_v2_row(
                namespace="business_key",
                field_pairs=[("batch_id", "str:B001")],
                version=bad_version,
            )

    def test_no_implicit_string_inference_for_date_datetime_category(self) -> None:
        as_bare_str = calculate_record_fingerprint(
            (FingerprintField(name="d", value="2026-01-01"),),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
        )
        as_explicit_str = calculate_record_fingerprint(
            (FingerprintField(name="d", value="2026-01-01", data_type=DataType.STRING),),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
        )
        as_explicit_date = calculate_record_fingerprint(
            (FingerprintField(name="d", value="2026-01-01", data_type=DataType.DATE),),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
        )
        as_explicit_cat = calculate_record_fingerprint(
            (FingerprintField(name="d", value="2026-01-01", data_type=DataType.CATEGORY),),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
        )
        assert as_bare_str == as_explicit_str
        assert as_bare_str != as_explicit_date
        assert as_bare_str != as_explicit_cat
        assert as_explicit_date != as_explicit_cat

    def test_fingerprint_field_rejects_mismatched_python_type_for_data_type(self) -> None:
        with pytest.raises(ValidationError):
            FingerprintField(name="x", value=True, data_type=DataType.INTEGER)
        with pytest.raises(ValidationError):
            FingerprintField(name="x", value=1, data_type=DataType.FLOAT)
        with pytest.raises(ValidationError):
            FingerprintField(name="x", value=2**63, data_type=DataType.INTEGER)


# ---------------------------------------------------------------------------
# 2. Numerical, semantic distinctions, and derived feature stability
# ---------------------------------------------------------------------------


class TestV3CanonicalizationAndTypeDistinctions:
    """Verify lossless v3 encoding, cross-type isolation, and derived feature exclusion."""

    def test_cross_type_values_never_collide_in_v3(self) -> None:
        candidates = [
            FingerprintField(name="v", value="1", data_type=DataType.STRING),
            FingerprintField(name="v", value="1", data_type=DataType.CATEGORY),
            FingerprintField(name="v", value=1, data_type=DataType.INTEGER),
            FingerprintField(name="v", value=1.0, data_type=DataType.FLOAT),
            FingerprintField(name="v", value=True, data_type=DataType.BOOLEAN),
            FingerprintField(name="v", value=None, data_type=DataType.STRING),
            FingerprintField(name="v", value="null", data_type=DataType.STRING),
            FingerprintField(name="v", value="NA", data_type=DataType.STRING),
        ]
        digests = [
            calculate_record_fingerprint((f,), namespace="ns", version=FINGERPRINT_VERSION_V3)
            for f in candidates
        ]
        assert len(set(digests)) == len(candidates)

    def test_string_preserves_leading_zeros_case_internal_spaces_and_na_literals(self) -> None:
        feat = _make_feature("code", dtype=DataType.STRING)
        series = pd.Series([" 001 ", "01", "1", "ABC", "abc", "A B", "A  B", "NA", "NULL", "NaN"])
        canon = canonicalize_column(series, feat)
        assert canon.values == ["001", "01", "1", "ABC", "abc", "A B", "A  B", "NA", "NULL", "NaN"]
        digests = [
            hash_canonical_v3_row(namespace="business_key", fields=[("code", enc)])
            for enc in canon.v3_encoded
        ]
        assert len(set(digests)) == len(series)

    def test_int64_and_float64_and_nanosecond_datetime_exactness(self) -> None:
        int_feat = _make_feature("i", dtype=DataType.INTEGER)
        int_s = pd.Series([2**53, 2**53 + 1, 2**63 - 1, -(2**63)], dtype="Int64")
        int_canon = canonicalize_column(int_s, int_feat)
        assert [e["v"] for e in int_canon.v3_encoded] == [
            str(2**53),
            str(2**53 + 1),
            str(2**63 - 1),
            str(-(2**63)),
        ]

        flt_feat = _make_feature("f", dtype=DataType.FLOAT)
        flt_s = pd.Series([-0.0, 0.0, 1.0000000001, 1.0000000002])
        flt_canon = canonicalize_column(flt_s, flt_feat)
        assert flt_canon.v3_encoded[0] == flt_canon.v3_encoded[1]
        assert flt_canon.v3_encoded[2] != flt_canon.v3_encoded[3]

        dt_feat = _make_feature("ts", dtype=DataType.DATETIME)
        dt_s = pd.Series(
            [
                "2026-01-01T00:00:00.123456789Z",
                "2026-01-01T00:00:00.123456788Z",
                "2026-01-01T02:00:00.123456789+02:00",
            ]
        )
        dt_canon = canonicalize_column(dt_s, dt_feat)
        assert dt_canon.v3_encoded[0]["t"] == CanonicalTypeTag.DATETIME.value
        assert dt_canon.v3_encoded[0] != dt_canon.v3_encoded[1]
        assert dt_canon.v3_encoded[0] == dt_canon.v3_encoded[2]

    def test_derived_feature_changes_do_not_trigger_content_changed(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)

        derived_feat = _make_feature(
            "qty_scaled",
            dtype=DataType.FLOAT,
            origin=FeatureOrigin.DERIVED,
            required=False,
            nullable=True,
            missing_policy=MissingValuePolicy.IMPUTE,
            derived_from=("qty",),
        )
        contract = _make_contract(extra_features=(derived_feat,))
        scope = _make_scope(factory_id=factory_id)

        art_cleaned = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
            state=DatasetState.CLEANED,
        )
        s1 = builder.build_and_register(scope=scope, artifact=art_cleaned, contract=contract)
        assert s1.new_records == 1

        # Re-register as ENGINEERED with derived feature added and modified values.
        eng_cols = BASIC_COLS + (DatasetColumnSchema(name="qty_scaled", physical_dtype="float64"),)
        art_eng = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste,qty_scaled\n001,100.0,2.0,999.5\n",
            columns=eng_cols,
            state=DatasetState.ENGINEERED,
        )
        s2 = builder.build_and_register(scope=scope, artifact=art_eng, contract=contract)
        assert s2.exact_matches == 1
        assert s2.content_changed == 0
        assert (
            s2.manifest.memberships[0].record_version_id
            == s1.manifest.memberships[0].record_version_id
        )


# ---------------------------------------------------------------------------
# 3. RecordIdentity metadata & backward-compatible historical JSON
# ---------------------------------------------------------------------------


class TestRecordIdentityMetadataCompatibility:
    """Verify business key fingerprint metadata validation and pre-REM-01 JSON loading."""

    def test_pre_rem01_historical_json_loads_with_unknown_format(self) -> None:
        scope = _make_scope(factory_id=uuid4())
        rec_id = uuid4()
        ver_id = uuid4()
        rev_id = uuid4()
        ts = datetime(2026, 1, 1, tzinfo=UTC).isoformat()

        legacy_identity_payload = {
            "record_id": str(rec_id),
            "scope": scope.model_dump(mode="json"),
            "business_key_sha256": VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001,
            "status": "confirmed",
            "created_at": ts,
        }
        restored_id = RecordIdentity.model_validate_json(json.dumps(legacy_identity_payload))
        assert restored_id.business_key_fingerprint_version is None
        assert restored_id.business_key_fingerprint_format is None
        assert restored_id.resolved_business_key_fingerprint_format == FingerprintFormat.UNKNOWN

        legacy_version_payload = {
            "record_version_id": str(ver_id),
            "identity": legacy_identity_payload,
            "content_sha256": "b" * 64,
            "content_fingerprint_version": "2.0.0",
            "source_dataset_revision_id": str(rev_id),
            "version_number": 1,
            "previous_version_id": None,
            "revision_reason": None,
            "confirmed_by": None,
            "created_at": ts,
        }
        restored_ver = RecordVersion.model_validate_json(json.dumps(legacy_version_payload))
        assert restored_ver.identity == restored_id
        assert (
            restored_ver.identity.resolved_business_key_fingerprint_format
            == FingerprintFormat.UNKNOWN
        )

    def test_v3_identity_requires_canonical_v3_format(self) -> None:
        scope = _make_scope(factory_id=uuid4())
        valid = RecordIdentity(
            scope=scope,
            business_key_sha256="a" * 64,
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        assert valid.resolved_business_key_fingerprint_format == FingerprintFormat.CANONICAL_V3

        with pytest.raises(ValidationError):
            RecordIdentity(
                scope=scope,
                business_key_sha256="a" * 64,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=None,
                status=RecordIdentityStatus.CONFIRMED,
            )
        with pytest.raises(ValidationError):
            RecordIdentity(
                scope=scope,
                business_key_sha256="a" * 64,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.LEGACY_V2_TOKEN_PAIR,
                status=RecordIdentityStatus.CONFIRMED,
            )
        with pytest.raises(ValidationError):
            RecordIdentity(
                scope=scope,
                business_key_sha256=None,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.UNVERIFIED,
            )


# ---------------------------------------------------------------------------
# 4. Legacy migration safety, cross-identity_version & inventory consistency
# ---------------------------------------------------------------------------


class TestLegacyMigrationAndInventorySafety:
    """Verify fail-closed blocking across all legacy, mixed, unknown, and sibling-version cases."""

    def test_legacy_v1_float_bk_blocks_v3_and_creates_zero_duplicates(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract(
            dataset_id="float_ds", bk_name="measure_id", bk_dtype=DataType.FLOAT
        )
        scope = _make_scope(factory_id=factory_id, dataset_id="float_ds")

        bk_v1 = calculate_record_fingerprint(
            (FingerprintField(name="measure_id", value=round(1.1234567891, 9)),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V1,
        )
        content_v1 = calculate_record_fingerprint(
            (
                FingerprintField(name="measure_id", value=round(1.1234567891, 9)),
                FingerprintField(name="qty", value=100.0),
                FingerprintField(name="waste", value=2.0),
            ),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V1,
        )
        ident = lin_reg.register_identity(
            scope=scope,
            identity=RecordIdentity(
                scope=scope,
                business_key_sha256=bk_v1,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V1,
                business_key_fingerprint_format=FingerprintFormat.LEGACY_V1,
                status=RecordIdentityStatus.CONFIRMED,
            ),
        )
        lin_reg.register_version(
            scope=scope,
            version=RecordVersion(
                identity=ident,
                content_sha256=content_v1,
                content_fingerprint_version=FINGERPRINT_VERSION_V1,
                source_dataset_revision_id=uuid4(),
            ),
        )

        cols = (
            DatasetColumnSchema(name="measure_id", physical_dtype="float64"),
            DatasetColumnSchema(name="qty", physical_dtype="float64"),
            DatasetColumnSchema(name="waste", physical_dtype="float64"),
        )
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="float_ds",
            csv_bytes=b"measure_id,qty,waste\n1.1234567891,100.0,2.0\n",
            columns=cols,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(scope=scope, artifact=art, contract=contract)
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(
                scope=scope,
                artifact=art,
                contract=contract,
                confirm_updates_by="operator",
                update_reason="Try override",
            )

        inv = lin_reg.inspect_scope_inventory(scope=scope)
        assert inv.identity_count == 1
        assert inv.version_count == 1
        assert inv.index_identity_count == 1
        assert inv.index_version_count == 1

    @pytest.mark.parametrize(
        "bk_ver,bk_fmt,content_ver,bk_sha",
        [
            (
                FINGERPRINT_VERSION_V1,
                FingerprintFormat.LEGACY_V1,
                FINGERPRINT_VERSION_V1,
                sha256(
                    b'{"fields":{"batch_id":"001"},"namespace":"business_key","version":"1.0.0"}'
                ).hexdigest(),
            ),
            (
                FINGERPRINT_VERSION_V2,
                FingerprintFormat.LEGACY_V2_TYPED_DICT,
                FINGERPRINT_VERSION_V2,
                VERIFIED_HISTORICAL_V2_TYPED_DICT_B001,
            ),
            (
                FINGERPRINT_VERSION_V2,
                FingerprintFormat.LEGACY_V2_TOKEN_PAIR,
                FINGERPRINT_VERSION_V2,
                VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001,
            ),
            (
                FINGERPRINT_VERSION_V2,
                FingerprintFormat.LEGACY_V2_TOKEN_PAIR,
                FINGERPRINT_VERSION_V1,
                VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001,
            ),
            (
                None,
                None,
                FINGERPRINT_VERSION_V2,
                VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001,
            ),
        ],
    )
    def test_legacy_mixed_and_unversioned_scopes_block_v3(
        self,
        tmp_path: Path,
        bk_ver: str | None,
        bk_fmt: FingerprintFormat | None,
        content_ver: str,
        bk_sha: str,
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        ident = lin_reg.register_identity(
            scope=scope,
            identity=RecordIdentity(
                scope=scope,
                business_key_sha256=bk_sha,
                business_key_fingerprint_version=bk_ver,
                business_key_fingerprint_format=bk_fmt,
                status=RecordIdentityStatus.CONFIRMED,
            ),
        )
        lin_reg.register_version(
            scope=scope,
            version=RecordVersion(
                identity=ident,
                content_sha256="c" * 64,
                content_fingerprint_version=content_ver,
                source_dataset_revision_id=uuid4(),
            ),
        )
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(scope=scope, artifact=art, contract=contract)

        inv = lin_reg.inspect_scope_inventory(scope=scope)
        assert inv.identity_count == 1
        assert inv.version_count == 1

    def test_cross_identity_version_bump_cannot_bypass_legacy_migration(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        contract = _make_contract()

        scope_v1 = _make_scope(factory_id=factory_id, identity_version="1.0.0")
        builder_v1 = RecordMembershipBuilder(storage, lin_reg, identity_version="1.0.0")
        art1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        builder_v1.build_and_register(
            scope=scope_v1,
            artifact=art1,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )

        # Attempt to bypass legacy scope by switching identity_version to 2.0.0.
        scope_v2 = _make_scope(factory_id=factory_id, identity_version="2.0.0")
        builder_v2 = RecordMembershipBuilder(storage, lin_reg, identity_version="2.0.0")
        art2 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder_v2.build_and_register(scope=scope_v2, artifact=art2, contract=contract)

        inv_v2 = lin_reg.inspect_scope_inventory(scope=scope_v2)
        assert inv_v2.is_empty
        assert inv_v2.sibling_identity_versions == ("1.0.0",)

    def test_explicit_v1_writes_true_v1_business_key_and_rejects_float_bk(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)

        # Explicit v1 on string BK succeeds with truthful v1 business_key_sha256 & metadata.
        str_contract = _make_contract(dataset_id="v1_str")
        str_scope = _make_scope(factory_id=factory_id, dataset_id="v1_str")
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="v1_str",
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        summary = builder.build_and_register(
            scope=str_scope,
            artifact=art,
            contract=str_contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        assert summary.new_records == 1
        stored_id = lin_reg.get_identity(
            scope=str_scope, record_id=summary.manifest.memberships[0].record_id
        )
        expected_v1_bk = calculate_record_fingerprint(
            (FingerprintField(name="batch_id", value="001"),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V1,
        )
        assert stored_id.business_key_sha256 == expected_v1_bk
        assert stored_id.business_key_fingerprint_version == FINGERPRINT_VERSION_V1
        assert stored_id.business_key_fingerprint_format == FingerprintFormat.LEGACY_V1

        # Re-upload in explicit v1 produces exact match.
        art_repeat = _make_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="v1_str",
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        s2 = builder.build_and_register(
            scope=str_scope,
            artifact=art_repeat,
            contract=str_contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        assert s2.exact_matches == 1

        # Explicit v1 on FLOAT business key is rejected fail-closed.
        flt_contract = _make_contract(
            dataset_id="v1_flt", bk_name="measure_id", bk_dtype=DataType.FLOAT
        )
        flt_scope = _make_scope(factory_id=factory_id, dataset_id="v1_flt")
        flt_art = _make_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="v1_flt",
            csv_bytes=b"measure_id,qty,waste\n1.5,100.0,2.0\n",
            columns=(
                DatasetColumnSchema(name="measure_id", physical_dtype="float64"),
                DatasetColumnSchema(name="qty", physical_dtype="float64"),
                DatasetColumnSchema(name="waste", physical_dtype="float64"),
            ),
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(
                scope=flt_scope,
                artifact=flt_art,
                contract=flt_contract,
                content_fingerprint_version=FINGERPRINT_VERSION_V1,
            )

    def test_deprecated_v2_registration_rejected_even_on_empty_scope(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(
                scope=scope,
                artifact=art,
                contract=contract,
                content_fingerprint_version=FINGERPRINT_VERSION_V2,
            )
        assert lin_reg.inspect_scope_inventory(scope=scope).is_empty

    def test_registry_match_returns_migration_required_on_bk_metadata_mismatch(
        self, tmp_path: Path
    ) -> None:
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        scope = _make_scope(factory_id=uuid4())
        ident = lin_reg.register_identity(
            scope=scope,
            identity=RecordIdentity(
                scope=scope,
                business_key_sha256="a" * 64,
                status=RecordIdentityStatus.CONFIRMED,
            ),
        )
        lin_reg.register_version(
            scope=scope,
            version=RecordVersion(
                identity=ident,
                content_sha256="b" * 64,
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
                source_dataset_revision_id=uuid4(),
            ),
        )
        res = lin_reg.match(
            scope=scope,
            business_key_sha256="a" * 64,
            content_sha256="b" * 64,
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
        )
        assert res.status == RecordMatchStatus.MIGRATION_REQUIRED

    def test_inconsistent_sqlite_vs_json_inventory_fails_closed(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        builder.build_and_register(scope=scope, artifact=art1, contract=contract)

        # Simulate SQLite drift relative to authoritative JSON files.
        db_path = (
            tmp_path
            / "reg"
            / "lineage"
            / str(factory_id)
            / "textile"
            / "weaving"
            / "rem01_ds"
            / "production_record"
            / "1.0.0"
            / "index.sqlite3"
        )
        with closing(sqlite3.connect(str(db_path))) as conn:
            conn.execute("DELETE FROM identities")
            conn.commit()

        art2 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n002,150.0,3.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="REGISTRY_INVENTORY_INCONSISTENT"):
            builder.build_and_register(scope=scope, artifact=art2, contract=contract)

    def test_prediction_observation_on_legacy_scope_returns_migration_required(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art_v1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
            dataset_registry=ds_reg,
        )
        builder.build_and_register(
            scope=scope,
            artifact=art_v1,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )

        ctx = _make_context(factory_id=factory_id, purpose=DatasetPurpose.PREDICTION)
        pred_art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\n001,100.0\n",
            columns=(
                DatasetColumnSchema(name="batch_id", physical_dtype="object"),
                DatasetColumnSchema(name="qty", physical_dtype="float64"),
            ),
            dataset_registry=ds_reg,
        )
        batch = builder.resolve_prediction_observations(
            scope=scope,
            artifact=pred_art,
            contract=contract,
            context=ctx,
        )
        assert len(batch.observations) == 1
        obs = batch.observations[0]
        assert obs.resolution_status == PredictionIdentityStatus.MIGRATION_REQUIRED
        assert obs.known_record_id is None
        assert obs.prediction_fingerprint_version == FINGERPRINT_VERSION_V3


# ---------------------------------------------------------------------------
# 5. Canonical duplicate business key detection consistency
# ---------------------------------------------------------------------------


class TestCanonicalDuplicateDetectionConsistency:
    """Ensure invalid rows never suppress valid duplicate keys across all stages."""

    def test_invalid_row_does_not_hide_valid_duplicates_with_non_default_index(self) -> None:
        contract = _make_contract(bk_name="batch_num", bk_dtype=DataType.INTEGER)
        df = pd.DataFrame(
            {
                "batch_num": ["not_an_int", "01", "1", "2"],
                "qty": [10.0, 20.0, 30.0, 40.0],
                "waste": [1.0, 2.0, 3.0, 4.0],
            },
            index=[100, 200, 300, 400],
        )
        dup_positions = find_duplicate_canonical_business_keys(df, contract)
        assert dup_positions == (2,)

    def test_semantic_validator_and_cleaner_both_detect_canonical_duplicates_with_invalid_row(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        contract = _make_contract(bk_name="batch_num", bk_dtype=DataType.INTEGER)
        ctx = _make_context(factory_id=factory_id, purpose=DatasetPurpose.TRAINING)

        csv_bytes = b"batch_num,qty,waste\nbad_int,10.0,1.0\n01,20.0,2.0\n1,30.0,3.0\n"
        cols = (
            DatasetColumnSchema(name="batch_num", physical_dtype="object"),
            DatasetColumnSchema(name="qty", physical_dtype="float64"),
            DatasetColumnSchema(name="waste", physical_dtype="float64"),
        )
        art = _make_artifact(storage, factory_id=factory_id, csv_bytes=csv_bytes, columns=cols)

        val_res = ContractSemanticValidator(storage).validate(
            context=ctx, artifact=art, contract=contract
        )
        assert val_res.status == ExecutionStatus.BLOCKED
        assert val_res.report is not None
        val_codes = {issue.code for issue in val_res.report.issues}
        assert "DUPLICATE_BUSINESS_KEY" in val_codes

        clean_res = ContractDataCleaner(storage).clean(context=ctx, artifact=art, contract=contract)
        assert clean_res.status == ExecutionStatus.BLOCKED
        assert clean_res.report is not None
        clean_codes = {issue.code for issue in clean_res.report.issues}
        assert "CLEANING_INVALID_INTEGER" in clean_codes
        assert "WHITESPACE_NORMALIZATION_KEY_COLLISION" in clean_codes

    def test_cleaner_detects_preexisting_lexical_duplicates(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        contract = _make_contract()
        ctx = _make_context(factory_id=factory_id, purpose=DatasetPurpose.TRAINING)
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,10.0,1.0\n001,20.0,2.0\n",
            columns=BASIC_COLS,
        )
        clean_res = ContractDataCleaner(storage).clean(context=ctx, artifact=art, contract=contract)
        assert clean_res.status == ExecutionStatus.BLOCKED
        assert clean_res.report is not None
        assert any(
            issue.code == "CLEANING_DUPLICATE_BUSINESS_KEY" for issue in clean_res.report.issues
        )


# ---------------------------------------------------------------------------
# 6. Scope, contract, undeclared columns, unverified review, zero-mutation preflight
# ---------------------------------------------------------------------------


class TestPreflightAndScopeHardening:
    """Verify WP02-F07 scope/contract checks and strict zero-mutation preflight."""

    def test_target_version_mismatch_rejected_when_context_is_none(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract(target_version="1.0.0")
        scope = _make_scope(factory_id=factory_id)
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
            target_version="2.0.0",
        )
        with pytest.raises(ValueError, match="target_version"):
            builder.build_and_register(scope=scope, artifact=art, contract=contract)
        assert not (tmp_path / "reg" / "lineage").exists()

    def test_conflicting_context_and_explicit_purpose_rejected(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        ctx = _make_context(factory_id=factory_id, purpose=DatasetPurpose.TRAINING)
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="CONFLICTING_DATASET_PURPOSE"):
            builder.build_and_register(
                scope=scope,
                artifact=art,
                contract=contract,
                context=ctx,
                purpose=DatasetPurpose.PREDICTION,
            )
        assert not (tmp_path / "reg" / "lineage").exists()

    def test_undeclared_columns_rejected_in_historical_and_prediction(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        extra_cols = BASIC_COLS + (DatasetColumnSchema(name="rogue_col", physical_dtype="object"),)
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste,rogue_col\n001,100.0,2.0,secret\n",
            columns=extra_cols,
            dataset_registry=ds_reg,
        )
        with pytest.raises(ValueError, match="UNDECLARED_COLUMNS"):
            builder.build_and_register(scope=scope, artifact=art, contract=contract)

        pred_ctx = _make_context(factory_id=factory_id, purpose=DatasetPurpose.PREDICTION)
        pred_art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,rogue_col\n001,100.0,secret\n",
            columns=(
                DatasetColumnSchema(name="batch_id", physical_dtype="object"),
                DatasetColumnSchema(name="qty", physical_dtype="float64"),
                DatasetColumnSchema(name="rogue_col", physical_dtype="object"),
            ),
            dataset_registry=ds_reg,
        )
        with pytest.raises(ValueError, match="UNDECLARED_COLUMNS"):
            builder.resolve_prediction_observations(
                scope=scope,
                artifact=pred_art,
                contract=contract,
                context=pred_ctx,
            )
        assert not (tmp_path / "reg" / "lineage").exists()

    def test_existing_unverified_identity_with_key_blocks_repeated_creation(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        biz_sha_v3 = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("001", data_type=DataType.STRING))],
        )
        lin_reg.register_identity(
            scope=scope,
            identity=RecordIdentity(
                scope=scope,
                business_key_sha256=biz_sha_v3,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.UNVERIFIED,
            ),
        )
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="UNVERIFIED_IDENTITY_REVIEW_REQUIRED"):
            builder.build_and_register(scope=scope, artifact=art, contract=contract)

        inv = lin_reg.inspect_scope_inventory(scope=scope)
        assert inv.identity_count == 1
        assert inv.version_count == 0

    def test_nullable_business_key_contract_is_rejected(self) -> None:
        with pytest.raises(
            ValidationError,
            match="business_keys column 'batch_id' must be required and non-nullable",
        ):
            _make_contract(bk_nullable=True)

    def test_seeded_unverified_identity_without_key_preserves_inventory_and_migration_safety(
        self, tmp_path: Path
    ) -> None:
        """ADR007: key-less UNVERIFIED v3 record does not poison v3; legacy v1 still blocks."""
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()

        # Part A: Seed a key-less UNVERIFIED identity with a v3 version directly in storage.
        v3_scope = _make_scope(factory_id=factory_id, dataset_id="rem01_ds")
        seeded_v3_id = lin_reg.register_identity(
            scope=v3_scope,
            identity=RecordIdentity(
                scope=v3_scope,
                business_key_sha256=None,
                business_key_fingerprint_version=None,
                business_key_fingerprint_format=None,
                status=RecordIdentityStatus.UNVERIFIED,
            ),
        )
        lin_reg.register_version(
            scope=v3_scope,
            version=RecordVersion(
                identity=seeded_v3_id,
                content_sha256="a" * 64,
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
                source_dataset_revision_id=uuid4(),
            ),
        )
        inv_before = lin_reg.inspect_scope_inventory(scope=v3_scope)
        assert inv_before.is_consistent
        assert inv_before.identity_count == 1
        assert not inv_before.has_unversioned_identities
        assert not inv_before.has_unknown_business_key_formats
        assert not inv_before.has_non_v3_state

        art_v3 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,150.0,3.0\n",
            columns=BASIC_COLS,
        )
        summary = builder.build_and_register(scope=v3_scope, artifact=art_v3, contract=contract)
        assert summary.new_records == 1
        inv_after = lin_reg.inspect_scope_inventory(scope=v3_scope)
        assert inv_after.identity_count == 2
        assert inv_after.version_count == 2
        assert (
            lin_reg.get_identity(scope=v3_scope, record_id=seeded_v3_id.record_id) == seeded_v3_id
        )

        # Part B: Key-less UNVERIFIED identity with a legacy v1 version MUST still fail closed.
        legacy_contract = _make_contract(dataset_id="legacy_unverified_ds")
        legacy_scope = _make_scope(factory_id=factory_id, dataset_id="legacy_unverified_ds")
        seeded_v1_id = lin_reg.register_identity(
            scope=legacy_scope,
            identity=RecordIdentity(
                scope=legacy_scope,
                business_key_sha256=None,
                business_key_fingerprint_version=None,
                business_key_fingerprint_format=None,
                status=RecordIdentityStatus.UNVERIFIED,
            ),
        )
        lin_reg.register_version(
            scope=legacy_scope,
            version=RecordVersion(
                identity=seeded_v1_id,
                content_sha256="b" * 64,
                content_fingerprint_version=FINGERPRINT_VERSION_V1,
                source_dataset_revision_id=uuid4(),
            ),
        )
        legacy_inv = lin_reg.inspect_scope_inventory(scope=legacy_scope)
        assert legacy_inv.has_non_v3_state

        art_legacy_block = _make_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="legacy_unverified_ds",
            csv_bytes=b"batch_id,qty,waste\n001,150.0,3.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(
                scope=legacy_scope, artifact=art_legacy_block, contract=legacy_contract
            )
        assert lin_reg.inspect_scope_inventory(scope=legacy_scope).identity_count == 1

    def test_failed_preflight_on_final_row_creates_zero_files_or_sqlite(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n002,bad_float,3.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(CanonicalizationError, match="INVALID_FINGERPRINT_INPUT"):
            builder.build_and_register(scope=scope, artifact=art, contract=contract)

        assert not (tmp_path / "reg" / "lineage").exists()

    def test_explicit_v1_exact_reupload_and_subsequent_new_records_same_scope(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        s1 = builder.build_and_register(
            scope=scope,
            artifact=art1,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        assert s1.new_records == 1

        art2 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        s2 = builder.build_and_register(
            scope=scope,
            artifact=art2,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        assert s2.exact_matches == 1
        assert s2.new_records == 0
        assert s2.manifest.memberships[0].record_id == s1.manifest.memberships[0].record_id
        assert (
            s2.manifest.memberships[0].record_version_id
            == s1.manifest.memberships[0].record_version_id
        )

        art3 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n002,150.0,3.5\n",
            columns=BASIC_COLS,
        )
        s3 = builder.build_and_register(
            scope=scope,
            artifact=art3,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        assert s3.exact_matches == 1
        assert s3.new_records == 1
        new_rec_id = s3.manifest.memberships[1].record_id
        new_ident = lin_reg.get_identity(scope=scope, record_id=new_rec_id)
        expected_v1_002 = calculate_record_fingerprint(
            (FingerprintField(name="batch_id", value="002"),),
            namespace="business_key",
            version=FINGERPRINT_VERSION_V1,
        )
        assert new_ident.business_key_sha256 == expected_v1_002
        assert new_ident.business_key_fingerprint_version == FINGERPRINT_VERSION_V1
        assert new_ident.business_key_fingerprint_format == FingerprintFormat.LEGACY_V1
        new_ver = lin_reg.get_version(
            scope=scope, record_version_id=s3.manifest.memberships[1].record_version_id
        )
        assert new_ver.content_fingerprint_version == FINGERPRINT_VERSION_V1

    def test_registry_without_inventory_or_version_aware_match_cannot_bypass_migration(
        self, tmp_path: Path
    ) -> None:
        class _NoInventoryRegistry:
            def __init__(self) -> None:
                self.writes = 0

            def match(
                self,
                *,
                scope: RecordScope,
                business_key_sha256: str | None,
                content_sha256: str,
                content_fingerprint_version: str,
                business_key_fingerprint_version: str | None = None,
                business_key_fingerprint_format: FingerprintFormat | None = None,
            ) -> RecordMatchResult:
                return RecordMatchResult(status=RecordMatchStatus.NEW_RECORD)

            def register_identity(self, *, scope: RecordScope, identity: RecordIdentity):
                self.writes += 1
                return identity

            def register_version(self, *, scope: RecordScope, version: RecordVersion):
                self.writes += 1
                return version

            def register_membership(self, *, scope: RecordScope, manifest) -> None:
                self.writes += 1

        class _NoVersionAwareMatchRegistry:
            def __init__(self) -> None:
                self.writes = 0

            def inspect_scope_inventory(self, *, scope: RecordScope) -> ScopeLineageInventory:
                return ScopeLineageInventory(
                    identity_count=0,
                    version_count=0,
                    business_key_versions=frozenset(),
                    business_key_formats=frozenset(),
                    content_fingerprint_versions=frozenset(),
                    has_unversioned_identities=False,
                    has_unknown_business_key_formats=False,
                    sibling_identity_versions=(),
                    index_present=False,
                    index_identity_count=None,
                    index_version_count=None,
                )

            def match(
                self,
                *,
                scope: RecordScope,
                business_key_sha256: str | None,
                content_sha256: str,
                content_fingerprint_version: str,
            ) -> RecordMatchResult:
                return RecordMatchResult(status=RecordMatchStatus.NEW_RECORD)

            def register_identity(self, *, scope: RecordScope, identity: RecordIdentity):
                self.writes += 1
                return identity

            def register_version(self, *, scope: RecordScope, version: RecordVersion):
                self.writes += 1
                return version

            def register_membership(self, *, scope: RecordScope, manifest) -> None:
                self.writes += 1

        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        pred_ctx = _make_context(factory_id=factory_id, purpose=DatasetPurpose.PREDICTION)
        pred_art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\n001,100.0\n",
            columns=(
                DatasetColumnSchema(name="batch_id", physical_dtype="object"),
                DatasetColumnSchema(name="qty", physical_dtype="float64"),
            ),
            dataset_registry=ds_reg,
        )

        for stub_reg in (_NoInventoryRegistry(), _NoVersionAwareMatchRegistry()):
            builder = RecordMembershipBuilder(
                storage,
                stub_reg,  # type: ignore[arg-type]
                dataset_registry=ds_reg,
            )
            with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
                builder.build_and_register(scope=scope, artifact=art, contract=contract)
            assert stub_reg.writes == 0

            with pytest.raises(ValueError, match="UNSUPPORTED_OBSERVATION_REGISTRY"):
                builder.resolve_prediction_observations(
                    scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
                )

            pred_batch = builder.resolve_prediction_observations_standalone(
                scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
            )
            assert len(pred_batch.observations) == 1
            assert (
                pred_batch.observations[0].resolution_status
                == PredictionIdentityStatus.MIGRATION_REQUIRED
            )
            assert pred_batch.observations[0].known_record_id is None

    def test_inventory_inconsistency_equal_counts_different_id_and_different_metadata(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        contract = _make_contract()

        def _scope_db(reg_root: Path, ds_id: str) -> Path:
            return (
                reg_root
                / "lineage"
                / str(factory_id)
                / "textile"
                / "weaving"
                / ds_id
                / "production_record"
                / "1.0.0"
                / "index.sqlite3"
            )

        # Case A: Equal record counts (1 vs 1), DIFFERENT record_id in SQLite.
        reg_a = LocalRecordLineageRegistry(tmp_path / "reg_a")
        builder_a = RecordMembershipBuilder(storage, reg_a)
        scope_a = _make_scope(factory_id=factory_id, dataset_id="rem01_ds")
        art_a1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        builder_a.build_and_register(scope=scope_a, artifact=art_a1, contract=contract)
        fake_id = RecordIdentity(
            scope=scope_a,
            business_key_sha256="f" * 64,
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        with closing(sqlite3.connect(str(_scope_db(tmp_path / "reg_a", "rem01_ds")))) as conn:
            conn.execute("DELETE FROM identities")
            conn.execute(
                "INSERT INTO identities (record_id, business_key_sha256, status, identity_json) "
                "VALUES (?, ?, ?, ?)",
                (
                    str(fake_id.record_id),
                    fake_id.business_key_sha256,
                    fake_id.status.value,
                    fake_id.model_dump_json(),
                ),
            )
            conn.commit()
        inv_a = reg_a.inspect_scope_inventory(scope=scope_a)
        assert inv_a.identity_count == 1
        assert inv_a.index_identity_count == 1
        assert not inv_a.is_consistent
        art_a2 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n002,150.0,3.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="REGISTRY_INVENTORY_INCONSISTENT"):
            builder_a.build_and_register(scope=scope_a, artifact=art_a2, contract=contract)

        # Case B: Equal counts (1 vs 1), SAME record_id, DIFFERENT identity metadata in SQLite.
        reg_b = LocalRecordLineageRegistry(tmp_path / "reg_b")
        builder_b = RecordMembershipBuilder(storage, reg_b)
        scope_b = _make_scope(factory_id=factory_id, dataset_id="rem01_ds")
        art_b1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        s_b1 = builder_b.build_and_register(scope=scope_b, artifact=art_b1, contract=contract)
        orig_id = reg_b.get_identity(
            scope=scope_b, record_id=s_b1.manifest.memberships[0].record_id
        )
        drifted_id = orig_id.model_copy(update={"business_key_sha256": "e" * 64})
        with closing(sqlite3.connect(str(_scope_db(tmp_path / "reg_b", "rem01_ds")))) as conn:
            conn.execute(
                "UPDATE identities SET business_key_sha256 = ?, identity_json = ? "
                "WHERE record_id = ?",
                (
                    drifted_id.business_key_sha256,
                    drifted_id.model_dump_json(),
                    str(orig_id.record_id),
                ),
            )
            conn.commit()
        inv_b = reg_b.inspect_scope_inventory(scope=scope_b)
        assert inv_b.identity_count == 1
        assert inv_b.index_identity_count == 1
        assert not inv_b.is_consistent
        art_b2 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n002,150.0,3.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="REGISTRY_INVENTORY_INCONSISTENT"):
            builder_b.build_and_register(scope=scope_b, artifact=art_b2, contract=contract)

        # Case C: Equal counts (1 vs 1), SAME record_version_id, DIFFERENT version metadata.
        reg_c = LocalRecordLineageRegistry(tmp_path / "reg_c")
        builder_c = RecordMembershipBuilder(storage, reg_c)
        scope_c = _make_scope(factory_id=factory_id, dataset_id="rem01_ds")
        art_c1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        s_c1 = builder_c.build_and_register(scope=scope_c, artifact=art_c1, contract=contract)
        orig_ver = reg_c.get_version(
            scope=scope_c, record_version_id=s_c1.manifest.memberships[0].record_version_id
        )
        drifted_ver = orig_ver.model_copy(update={"content_sha256": "d" * 64})
        with closing(sqlite3.connect(str(_scope_db(tmp_path / "reg_c", "rem01_ds")))) as conn:
            conn.execute(
                "UPDATE versions SET content_sha256 = ?, version_json = ? "
                "WHERE record_version_id = ?",
                (
                    drifted_ver.content_sha256,
                    drifted_ver.model_dump_json(),
                    str(orig_ver.record_version_id),
                ),
            )
            conn.commit()
        inv_c = reg_c.inspect_scope_inventory(scope=scope_c)
        assert inv_c.version_count == 1
        assert inv_c.index_version_count == 1
        assert not inv_c.is_consistent
        with pytest.raises(ValueError, match="REGISTRY_INVENTORY_INCONSISTENT"):
            builder_c.build_and_register(scope=scope_c, artifact=art_b2, contract=contract)

    def test_historical_identity_and_version_chain_preserved(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope_v1 = _make_scope(factory_id=factory_id, dataset_id="rem01_ds")

        # Build a 2-version legacy v1 chain and snapshot exact JSON bytes on disk.
        art1 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
        )
        s1 = builder.build_and_register(
            scope=scope_v1,
            artifact=art1,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        art2 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,4.5\n",
            columns=BASIC_COLS,
        )
        s2 = builder.build_and_register(
            scope=scope_v1,
            artifact=art2,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
            confirm_updates_by="qa_lead",
            update_reason="Scale recalibration",
        )
        assert s2.content_changed == 1
        rec_id = s1.manifest.memberships[0].record_id

        scope_dir = (
            tmp_path
            / "reg"
            / "lineage"
            / str(factory_id)
            / "textile"
            / "weaving"
            / "rem01_ds"
            / "production_record"
            / "1.0.0"
        )
        before_hashes = {
            str(p.relative_to(scope_dir)): sha256(p.read_bytes()).hexdigest()
            for p in sorted(scope_dir.rglob("*.json"))
        }

        art3 = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,6.0\n",
            columns=BASIC_COLS,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            builder.build_and_register(
                scope=scope_v1,
                artifact=art3,
                contract=contract,
                confirm_updates_by="qa_lead",
                update_reason="Blocked migration attempt",
            )

        after_hashes = {
            str(p.relative_to(scope_dir)): sha256(p.read_bytes()).hexdigest()
            for p in sorted(scope_dir.rglob("*.json"))
        }
        assert after_hashes == before_hashes
        versions = lin_reg.get_versions(scope=scope_v1, record_id=rec_id)
        assert len(versions) == 2
        assert versions[0].version_number == 1
        assert versions[1].version_number == 2
        assert versions[1].previous_version_id == versions[0].record_version_id
        assert versions[1].confirmed_by == "qa_lead"

    def test_task_id_and_task_version_mismatch_rejected_when_context_is_none(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        task_contract = IndustrialTaskContract(
            task_id="waste_regression",
            version="1.0.0",
            display_name="Weaving Waste Regression",
            description="Predict weaving waste quantity.",
            module=PlatformModule.WASTE_MANAGEMENT,
            task_type=TaskType.REGRESSION,
            dataset_contract=contract,
        )

        bad_task_art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
            task_id="wrong_task_id",
        )
        with pytest.raises(ValueError, match="TASK_ID_MISMATCH"):
            builder.build_and_register(
                scope=scope,
                artifact=bad_task_art,
                contract=contract,
                context=None,
                task_contract=task_contract,
            )
        assert not (tmp_path / "reg" / "lineage").exists()

        bad_ver_art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
            task_version="2.0.0",
        )
        with pytest.raises(ValueError, match="TASK_VERSION_MISMATCH"):
            builder.build_and_register(
                scope=scope,
                artifact=bad_ver_art,
                contract=contract,
                context=None,
                task_contract=task_contract,
            )
        assert not (tmp_path / "reg" / "lineage").exists()

        good_art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\n001,100.0,2.0\n",
            columns=BASIC_COLS,
            task_id="waste_regression",
            task_version="1.0.0",
        )
        summary = builder.build_and_register(
            scope=scope,
            artifact=good_art,
            contract=contract,
            context=None,
            task_contract=task_contract,
        )
        assert summary.new_records == 1

    def test_legacy_prediction_observation_json_without_version_is_not_coerced_to_v3(
        self,
    ) -> None:
        scope = _make_scope(factory_id=uuid4())
        base_payload = {
            "observation_id": str(uuid4()),
            "scope": scope.model_dump(mode="json"),
            "prediction_dataset_revision_id": str(uuid4()),
            "row_position": 0,
            "business_key_sha256": VERIFIED_HISTORICAL_V2_TOKEN_PAIR_B001,
            "prediction_input_sha256": "c" * 64,
            "resolution_status": "new_observation_candidate",
            "known_record_id": None,
            "reason": None,
        }

        # Omitted prediction_fingerprint_version must NOT silently become "3.0.0".
        omitted = PredictionObservation.model_validate_json(json.dumps(base_payload))
        assert omitted.prediction_fingerprint_version is None
        assert omitted.resolved_prediction_fingerprint_format == FingerprintFormat.UNKNOWN

        # Explicit historical v2 must preserve "2.0.0" and never be coerced to CANONICAL_V3.
        v2_payload = dict(base_payload, prediction_fingerprint_version=FINGERPRINT_VERSION_V2)
        legacy_v2 = PredictionObservation.model_validate_json(json.dumps(v2_payload))
        assert legacy_v2.prediction_fingerprint_version == FINGERPRINT_VERSION_V2
        assert legacy_v2.resolved_prediction_fingerprint_format == FingerprintFormat.UNKNOWN

        # Explicit v3 resolves to CANONICAL_V3.
        v3_payload = dict(base_payload, prediction_fingerprint_version=FINGERPRINT_VERSION_V3)
        explicit_v3 = PredictionObservation.model_validate_json(json.dumps(v3_payload))
        assert explicit_v3.prediction_fingerprint_version == FINGERPRINT_VERSION_V3
        assert explicit_v3.resolved_prediction_fingerprint_format == FingerprintFormat.CANONICAL_V3

    def test_scope_inventory_inspected_once_per_build_not_per_row(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "art")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        call_count = 0
        original_inspect = lin_reg.inspect_scope_inventory

        def _counting_inspect(*, scope: RecordScope) -> ScopeLineageInventory:
            nonlocal call_count
            call_count += 1
            return original_inspect(scope=scope)

        lin_reg.inspect_scope_inventory = _counting_inspect  # type: ignore[method-assign]
        builder = RecordMembershipBuilder(storage, lin_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        rows = ["batch_id,qty,waste"] + [f"B{i:03d},{100.0 + i},{1.0 + i * 0.1}" for i in range(25)]
        csv_bytes = ("\n".join(rows) + "\n").encode("utf-8")
        art = _make_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=csv_bytes,
            columns=BASIC_COLS,
        )
        summary = builder.build_and_register(scope=scope, artifact=art, contract=contract)
        assert summary.new_records == 25
        assert call_count == 1


# ---------------------------------------------------------------------------
# 7. V3 Serializer Hardening (REM01-F01, REM01-F02, REM01-F03)
# ---------------------------------------------------------------------------


class TestV3SerializerHardening:
    """Strict canonical validation for encoded entries, schema provenance, and dates/datetimes."""

    # --- REM01-F01: Encoded entry semantic validation ---

    @pytest.mark.parametrize(
        "valid_int",
        ["0", "1", "-1", "42", str(2**63 - 1), str(-(2**63))],
    )
    def test_encoded_int_accepts_canonical_int64_decimal(self, valid_int: str) -> None:
        digest = hash_canonical_v3_row(
            namespace="record_content",
            fields=[("count", {"t": "int", "v": valid_int})],
        )
        assert len(digest) == 64

    @pytest.mark.parametrize(
        "bad_int",
        [
            "",
            "abc",
            " 1",
            "1 ",
            "+1",
            "+0",
            "-0",
            "00",
            "01",
            "-01",
            "1.0",
            "1e3",
            str(2**63),
            str(-(2**63) - 1),
            "\u0661",  # Arabic-Indic digit 1
        ],
    )
    def test_encoded_int_rejects_noncanonical_and_overflow_values(self, bad_int: str) -> None:
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("count", {"t": "int", "v": bad_int})],
            )

    @pytest.mark.parametrize(
        "valid_float_hex",
        [
            "0x0.0p+0",
            (1.0).hex(),
            (-1.25).hex(),
            (1.0 / 3.0).hex(),
            float.fromhex("0x0.0000000000001p-1022").hex(),
            float.fromhex("0x1.fffffffffffffp+1023").hex(),
        ],
    )
    def test_encoded_float_accepts_canonical_finite_binary64_hex(
        self, valid_float_hex: str
    ) -> None:
        digest = hash_canonical_v3_row(
            namespace="record_content",
            fields=[("qty", {"t": "float", "v": valid_float_hex})],
        )
        assert len(digest) == 64

    @pytest.mark.parametrize(
        "bad_float_hex",
        [
            "",
            "nan",
            "NaN",
            "inf",
            "-inf",
            "1.5",
            "0xZZZ",
            "-0x0.0p+0",
            "+0x0.0p+0",
            "+0x1.0000000000000p+0",
            "0x1p+0",
            "0X1.0000000000000P+0",
            "0x2.0000000000000p-1",
            "0x1.0000000000000p0",
            " 0x0.0p+0 ",
        ],
    )
    def test_encoded_float_rejects_malformed_noncanonical_and_negative_zero(
        self, bad_float_hex: str
    ) -> None:
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("qty", {"t": "float", "v": bad_float_hex})],
            )

    @pytest.mark.parametrize("valid_date", ["2026-01-01", "2024-02-29", "1999-12-31"])
    def test_encoded_date_accepts_canonical_calendar_dates(self, valid_date: str) -> None:
        digest = hash_canonical_v3_row(
            namespace="record_content",
            fields=[("prod_date", {"t": "date", "v": valid_date})],
        )
        assert len(digest) == 64

    @pytest.mark.parametrize(
        "bad_date",
        [
            "",
            "not-a-date",
            "2026-02-29",
            "2026-02-30",
            "2026-04-31",
            "2026-13-01",
            "2026-00-10",
            "0000-01-01",
            "2026-1-5",
            "20260105",
            " 2026-01-01 ",
            "2026-01-01T00:00:00Z",
        ],
    )
    def test_encoded_date_rejects_invalid_and_noncanonical_dates(self, bad_date: str) -> None:
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("prod_date", {"t": "date", "v": bad_date})],
            )

    @pytest.mark.parametrize(
        "valid_dt",
        [
            "2026-01-01T00:00:00Z",
            "2024-02-29T23:59:59Z",
            "2026-01-01T00:00:00.123000Z",
            "2026-01-01T00:00:00.123456Z",
            "2026-01-01T00:00:00.123456789Z",
            "2026-01-01T00:00:00.123456788Z",
            "2026-01-01T00:00:00.000000001Z",
            "2026-01-01T00:00:00.123456700Z",
        ],
    )
    def test_encoded_datetime_accepts_canonical_utc_nanosecond_timestamps(
        self, valid_dt: str
    ) -> None:
        digest = hash_canonical_v3_row(
            namespace="record_content",
            fields=[("event_ts", {"t": "datetime", "v": valid_dt})],
        )
        assert len(digest) == 64

    @pytest.mark.parametrize(
        "bad_dt",
        [
            "",
            "not-a-timestamp",
            "2026-02-29T00:00:00Z",
            "2026-04-31T00:00:00Z",
            "2026-13-01T00:00:00Z",
            "2026-01-01T24:00:00Z",
            "2026-01-01T25:00:00Z",
            "2026-01-01T00:60:00Z",
            "2026-01-01T00:00:60Z",
            "2026-01-01T00:00:00",
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:00-00:00",
            "2026-01-01T02:00:00+02:00",
            "2026-01-01 00:00:00Z",
            "2026-01-01t00:00:00z",
            " 2026-01-01T00:00:00Z ",
            "2026-01-01T00:00:00.Z",
            "2026-01-01T00:00:00.000000Z",
            "2026-01-01T00:00:00.000000000Z",
            "2026-01-01T00:00:00.123456000Z",
            "2026-01-01T00:00:00.123Z",
            "2026-01-01T00:00:00.1234567890Z",
        ],
    )
    def test_encoded_datetime_rejects_invalid_and_noncanonical_timestamps(
        self, bad_dt: str
    ) -> None:
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("event_ts", {"t": "datetime", "v": bad_dt})],
            )

    def test_encoded_bool_null_and_text_rules(self) -> None:
        # Bool must be actual bool, null must be None.
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("flag", {"t": "bool", "v": 1})],
            )
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("flag", {"t": "bool", "v": "true"})],
            )
        with pytest.raises(ValueError):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("note", {"t": "null", "v": "null"})],
            )

        # String/category preserve case, internal spaces, leading zeros, and literal NA/NULL/NaN.
        for tag in ("str", "cat"):
            for valid_text in ("001", "ABC", "abc", "A B", "A  B", "NA", "NULL", "NaN"):
                digest = hash_canonical_v3_row(
                    namespace="record_content",
                    fields=[("code", {"t": tag, "v": valid_text})],
                )
                assert len(digest) == 64
            for bad_text in ("", "   ", " B001", "B001 ", "\tB001\n"):
                with pytest.raises(ValueError):
                    serialize_canonical_v3_payload(
                        namespace="record_content",
                        fields=[("code", {"t": tag, "v": bad_text})],
                    )

    # --- REM01-F02: Schema provenance consistency ---

    def test_schema_provenance_rejects_nonexistent_field_reference(self) -> None:
        with pytest.raises(ValueError, match="SCHEMA_PROVENANCE_MISMATCH"):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("batch_id", {"t": "str", "v": "B001"})],
                schema_provenance=[["batch_id", "string"], ["ghost_col", "float"]],
            )

    def test_schema_provenance_rejects_missing_payload_field(self) -> None:
        with pytest.raises(ValueError, match="SCHEMA_PROVENANCE_MISMATCH"):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[
                    ("batch_id", {"t": "str", "v": "B001"}),
                    ("qty", {"t": "float", "v": (1.0).hex()}),
                ],
                schema_provenance=[["batch_id", "string"]],
            )

    @pytest.mark.parametrize(
        "declared_dtype,encoded_entry",
        [
            ("integer", {"t": "str", "v": "1"}),
            ("string", {"t": "cat", "v": "A"}),
            ("category", {"t": "str", "v": "A"}),
            ("float", {"t": "int", "v": "1"}),
            ("date", {"t": "datetime", "v": "2026-01-01T00:00:00Z"}),
            ("datetime", {"t": "date", "v": "2026-01-01"}),
            ("boolean", {"t": "int", "v": "1"}),
        ],
    )
    def test_schema_provenance_rejects_incompatible_declared_dtype_and_tag(
        self, declared_dtype: str, encoded_entry: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match="SCHEMA_PROVENANCE_MISMATCH"):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("col", encoded_entry)],
                schema_provenance=[["col", declared_dtype]],
            )

    def test_schema_provenance_rejects_duplicate_entries(self) -> None:
        with pytest.raises(ValueError, match="Duplicate column"):
            serialize_canonical_v3_payload(
                namespace="record_content",
                fields=[("batch_id", {"t": "str", "v": "B001"})],
                schema_provenance=[["batch_id", "string"], ["batch_id", "string"]],
            )

    def test_schema_provenance_allows_genuine_null_for_every_data_type(self) -> None:
        fields = [(f"c_{dt.value}", {"t": "null", "v": None}) for dt in DataType]
        schema = [[f"c_{dt.value}", dt.value] for dt in DataType]
        digest = hash_canonical_v3_row(
            namespace="record_content",
            fields=fields,
            schema_provenance=schema,
        )
        assert len(digest) == 64

    def test_schema_provenance_does_not_infer_contract_category_allowed_values(self) -> None:
        digest = hash_canonical_v3_row(
            namespace="record_content",
            fields=[("shift", {"t": "cat", "v": "UNLISTED_SHIFT"})],
            schema_provenance=[["shift", "category"]],
        )
        assert len(digest) == 64

    # --- REM01-F03: Scalar encode_canonical_v3_value & FingerprintField validation ---

    @pytest.mark.parametrize(
        "bad_date",
        ["2026-02-29", "2026-04-31", "2026-13-01", "not-a-date", "2026-1-1", " 2026-01-01 "],
    )
    def test_encode_v3_date_rejects_invalid_and_noncanonical_dates(self, bad_date: str) -> None:
        with pytest.raises(ValueError):
            encode_canonical_v3_value(bad_date, data_type=DataType.DATE)
        with pytest.raises(ValidationError):
            FingerprintField(name="prod_date", value=bad_date, data_type=DataType.DATE)

    @pytest.mark.parametrize(
        "bad_dt",
        [
            "2026-02-29T00:00:00Z",
            "2026-01-01T24:00:00Z",
            "2026-01-01T00:60:00Z",
            "2026-01-01T00:00:60Z",
            "2026-01-01T00:00:00",
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T02:00:00+02:00",
            "2026-01-01 00:00:00Z",
            "2026-01-01T00:00:00.000000Z",
            "2026-01-01T00:00:00.123456000Z",
            "2026-01-01T00:00:00.123Z",
            "malformed",
        ],
    )
    def test_encode_v3_datetime_rejects_invalid_and_noncanonical_values(self, bad_dt: str) -> None:
        with pytest.raises(ValueError):
            encode_canonical_v3_value(bad_dt, data_type=DataType.DATETIME)
        with pytest.raises(ValidationError):
            FingerprintField(name="event_ts", value=bad_dt, data_type=DataType.DATETIME)

    def test_encode_v3_datetime_preserves_distinct_nanoseconds_without_truncation(self) -> None:
        ts_a = "2026-01-01T00:00:00.123456789Z"
        ts_b = "2026-01-01T00:00:00.123456788Z"
        ts_c = "2026-01-01T00:00:00.000000001Z"

        enc_a = encode_canonical_v3_value(ts_a, data_type=DataType.DATETIME)
        enc_b = encode_canonical_v3_value(ts_b, data_type=DataType.DATETIME)
        enc_c = encode_canonical_v3_value(ts_c, data_type=DataType.DATETIME)
        assert enc_a == {"t": "datetime", "v": ts_a}
        assert enc_b == {"t": "datetime", "v": ts_b}
        assert enc_c == {"t": "datetime", "v": ts_c}

        h_a = calculate_record_fingerprint(
            (FingerprintField(name="ts", value=ts_a, data_type=DataType.DATETIME),),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
            schema_provenance=[["ts", "datetime"]],
        )
        h_b = calculate_record_fingerprint(
            (FingerprintField(name="ts", value=ts_b, data_type=DataType.DATETIME),),
            namespace="record_content",
            version=FINGERPRINT_VERSION_V3,
            schema_provenance=[["ts", "datetime"]],
        )
        h_row_a = hash_canonical_v3_row(
            namespace="record_content",
            fields=[("ts", enc_a)],
            schema_provenance=[["ts", "datetime"]],
        )
        assert h_a == h_row_a
        assert h_a != h_b

    def test_encode_v3_scalar_boundary_normalizes_neg_zero_and_rejects_untrimmed_text(
        self,
    ) -> None:
        # Scalar float boundary normalizes -0.0 -> +0.0 ("0x0.0p+0").
        assert encode_canonical_v3_value(-0.0, data_type=DataType.FLOAT) == {
            "t": "float",
            "v": "0x0.0p+0",
        }
        assert encode_canonical_v3_value(-0.0) == {"t": "float", "v": "0x0.0p+0"}

        # Untrimmed or blank strings are rejected at scalar boundary too.
        for bad_text in ("", "   ", " B001", "B001 "):
            with pytest.raises(ValueError):
                encode_canonical_v3_value(bad_text, data_type=DataType.STRING)
            with pytest.raises(ValueError):
                encode_canonical_v3_value(bad_text, data_type=DataType.CATEGORY)
            with pytest.raises(ValueError):
                encode_canonical_v3_value(bad_text)


# ---------------------------------------------------------------------------
# 8. V3 Performance Benchmarks
# ---------------------------------------------------------------------------


class TestV3FingerprintPerformance:
    """Measure v3 hashing throughput against WP02 baseline."""

    def test_hash_canonical_v3_row_throughput_10k(self) -> None:
        n = 10_000
        start = time.perf_counter()
        for i in range(n):
            hash_canonical_v3_row(
                namespace="business_key",
                fields=[
                    ("batch_id", {"t": "str", "v": f"BATCH-{i:08d}"}),
                    ("qty", {"t": "float", "v": "0x0.0p+0"}),
                ],
                version=FINGERPRINT_VERSION_V3,
            )
        elapsed = time.perf_counter() - start
        print(f"\n[BENCH] hash_canonical_v3_row {n:,} rows: {elapsed:.3f}s")
        assert elapsed < 10.0, f"v3 hashing {n:,} rows took {elapsed:.3f}s (limit: 10s)"
