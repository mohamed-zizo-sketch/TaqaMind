"""REM-02 regression suite — prediction observation integrity, idempotency, and provenance.

Covers:
  Group A — Retry idempotency & immutable historical resolution snapshots (WP02-F04).
  Group B — Deterministic UUIDv5 observation identity & scope/model isolation (REM02-A).
  Group C — PredictionObservationBatch structural & artifact invariants (REM02-C).
  Group D — Cached observation provenance verification (REM02-D, WP02-F05).
  Group E — Historical identity resolution mapping & MIGRATION_REQUIRED safety (REM02-E).
  Group F — CorePredictionEngine physical row_position alignment (REM02-F, WP02-F05).
  Group G — Prediction execution boundaries, model promotion reuse & REM-01 compat (REM02-G).
  Group H — Sealed verified frame provenance boundary (REM02-F01).
  Group I — Cached & initial historical identity reference integrity (REM02-F02).
  Group J — Authoritative DatasetRegistry & standalone non-persistent boundary (REM02-F03).
  Group K — Direct registry observation boundary & legacy read preservation (REM02-F04).
"""

from __future__ import annotations

import json
import pickle
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import numpy as np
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
    RateDefinition,
    TargetConfirmation,
    TargetContract,
    TargetDefinition,
)
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    FINGERPRINT_VERSION_V1,
    FINGERPRINT_VERSION_V2,
    FINGERPRINT_VERSION_V3,
    PREDICTION_OBSERVATION_ID_VERSION,
    PREDICTION_OBSERVATION_NAMESPACE_UUID,
    ArtifactFormat,
    ArtifactIntegrityError,
    ArtifactReference,
    CandidateConfiguration,
    CandidateModelReference,
    CandidateRole,
    DataAccessDeniedError,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMetadata,
    DatasetState,
    FingerprintField,
    FingerprintFormat,
    ModelFeatureSpecification,
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PipelineContext,
    PredictionIdentityStatus,
    PredictionModelIdentity,
    PredictionObservation,
    PredictionObservationBatch,
    PredictionStatus,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchResult,
    RecordMatchStatus,
    RecordScope,
    RecordVersion,
    RegistryConflictError,
    RegistryNotFoundError,
    TransformationRecord,
    calculate_bytes_sha256,
    calculate_prediction_observation_id,
    calculate_record_fingerprint,
    encode_canonical_v3_value,
    hash_canonical_v3_row,
)
from taqamind.core.interfaces.model_registry import ModelRegistryEntry
from taqamind.core.lineage import (
    LocalRecordLineageRegistry,
    RecordMembershipBuilder,
    VerifiedObservationRegistration,
    VerifiedPredictionFrame,
    hash_canonical_v2_row,
)
from taqamind.core.prediction import CorePredictionEngine, LocalActiveModelProvider
from taqamind.core.registry import (
    LocalDatasetArtifactStorage,
    LocalDatasetRegistry,
    LocalModelArtifactStorage,
    LocalModelRegistry,
)

# ---------------------------------------------------------------------------
# Deterministic mock preprocessor / estimator for row-alignment verification
# ---------------------------------------------------------------------------


class _QtyExtractorPreprocessor:
    """Extract numeric 'qty' column without fitting."""

    def fit(self, df: pd.DataFrame) -> _QtyExtractorPreprocessor:
        raise AssertionError("Preprocessor.fit must never run during prediction!")

    def transform(self, df: pd.DataFrame) -> np.ndarray:
        return pd.to_numeric(df["qty"], errors="raise").to_numpy(dtype=float).reshape(-1, 1)


class _DeterministicLinearEstimator:
    """Predict distinguishable values: multiplier * qty + offset."""

    def __init__(self, *, multiplier: float = 0.1, offset: float = 0.0) -> None:
        self.multiplier = multiplier
        self.offset = offset

    def fit(self, X: np.ndarray, y: np.ndarray) -> _DeterministicLinearEstimator:
        raise AssertionError("Estimator.fit must never run during prediction!")

    def predict(self, X: np.ndarray) -> np.ndarray:
        return (X[:, 0] * self.multiplier) + self.offset


class _BadLengthEstimator:
    """Return wrong number of predictions to test output-length enforcement."""

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.array([1.0, 2.0], dtype=float)


class _Bad2DEstimator:
    """Return 2-D array to test 1-D estimator output shape enforcement."""

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.ones((len(X), 2), dtype=float)


class _CustomIndexCsvReader(SafeCsvReader):
    """SafeCsvReader subclass returning a DataFrame with non-default index labels."""

    def __init__(self, custom_index: list[int]) -> None:
        super().__init__()
        self._custom_index = custom_index

    def read_stream(self, stream) -> pd.DataFrame:
        df = super().read_stream(stream)
        df.index = pd.Index(self._custom_index[: len(df)])
        return df


# ---------------------------------------------------------------------------
# Shared test builders
# ---------------------------------------------------------------------------


def _make_contract(*, dataset_id: str = "rem02_ds") -> DatasetContract:
    batch_id = FeatureContract(
        name="batch_id",
        display_name="Batch ID",
        description="Unique production batch identifier",
        data_type=DataType.STRING,
        role=FeatureRole.IDENTIFIER,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        missing_policy=MissingValuePolicy.REJECT,
    )
    qty = FeatureContract(
        name="qty",
        display_name="Planned Quantity",
        description="Planned batch quantity",
        data_type=DataType.FLOAT,
        unit="kg",
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        constraints=FeatureConstraints(minimum=0.0, minimum_inclusive=False),
        missing_policy=MissingValuePolicy.REJECT,
    )
    waste = FeatureContract(
        name="waste",
        display_name="Waste",
        description="Measured production waste",
        data_type=DataType.FLOAT,
        unit="kg",
        role=FeatureRole.TARGET,
        availability=FeatureAvailability.POST_PRODUCTION,
        origin=FeatureOrigin.MEASURED,
        constraints=FeatureConstraints(minimum=0.0),
        missing_policy=MissingValuePolicy.REJECT,
    )
    target = TargetContract(
        target_id="waste_target",
        version="1.0.0",
        feature=waste,
        task_type=TaskType.REGRESSION,
        target_kind=TargetKind.QUANTITY,
        definition=TargetDefinition(definition="Batch waste quantity", granularity="batch"),
        derived_rate=RateDefinition(
            name="waste_rate_pct",
            numerator="waste",
            denominator="qty",
            granularity="batch",
            multiplier=100.0,
            output_unit="%",
        ),
        confirmation=TargetConfirmation(
            status=ConfirmationStatus.CONFIRMED,
            confirmed_by="rem02_test",
            confirmed_at=datetime(2026, 1, 1, tzinfo=UTC),
        ),
    )
    return DatasetContract(
        dataset_id=dataset_id,
        version="1.0.0",
        domain="textile",
        process="weaving",
        description="REM-02 test contract",
        granularity="batch",
        features=(batch_id, qty),
        target=target,
        prediction_context=PredictionContext(description="Pre-production prediction"),
        business_keys=("batch_id",),
    )


def _make_scope(
    *,
    factory_id: UUID,
    dataset_id: str = "rem02_ds",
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
    dataset_revision_id: UUID | None = None,
    dataset_id: str = "rem02_ds",
    purpose: DatasetPurpose = DatasetPurpose.PREDICTION,
    model_version_id: UUID | None = None,
    task_id: str = "waste_regression",
    created_at: datetime | None = None,
) -> PipelineContext:
    return PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=dataset_revision_id or uuid4(),
        domain="textile",
        process="weaving",
        dataset_id=dataset_id,
        contract_version="1.0.0",
        task_id=task_id,
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=purpose,
        model_version_id=(
            model_version_id
            if model_version_id is not None
            else (uuid4() if purpose == DatasetPurpose.PREDICTION else None)
        ),
        created_at=created_at or (datetime.now(UTC) - timedelta(minutes=5)),
    )


PRED_COLS = (
    DatasetColumnSchema(name="batch_id", physical_dtype="object"),
    DatasetColumnSchema(name="qty", physical_dtype="float64"),
)
HIST_COLS = (
    DatasetColumnSchema(name="batch_id", physical_dtype="object"),
    DatasetColumnSchema(name="qty", physical_dtype="float64"),
    DatasetColumnSchema(name="waste", physical_dtype="float64"),
)


def _store_artifact(
    storage: LocalDatasetArtifactStorage,
    *,
    factory_id: UUID,
    csv_bytes: bytes,
    columns: tuple[DatasetColumnSchema, ...],
    dataset_id: str = "rem02_ds",
    state: DatasetState = DatasetState.ENGINEERED,
    revision_id: UUID | None = None,
    dataset_registry: LocalDatasetRegistry | None = None,
    task_id: str = "waste_regression",
) -> DatasetArtifact:
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(csv_bytes),
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(csv_bytes))
    root_id = uuid4()
    rev_id = revision_id or uuid4()

    stage_by_state = {
        DatasetState.MAPPED: PipelineStage.COLUMN_MAPPING,
        DatasetState.CLEANED: PipelineStage.CLEANING,
        DatasetState.ENGINEERED: PipelineStage.FEATURE_ENGINEERING,
    }

    if dataset_registry is not None:
        # Register full valid RAW -> INGESTED -> MAPPED -> CLEANED -> ENGINEERED chain.
        raw_meta = DatasetMetadata(
            revision_id=root_id,
            root_revision_id=root_id,
            factory_id=factory_id,
            domain="textile",
            process="weaving",
            dataset_id=dataset_id,
            contract_version="1.0.0",
            task_id=task_id,
            task_version="1.0.0",
            target_version="1.0.0",
            source_file_sha256=ref.content_sha256,
            state=DatasetState.RAW,
        )
        raw_art = DatasetArtifact(metadata=raw_meta, reference=ref)
        dataset_registry.register(factory_id=factory_id, artifact=raw_art)

        parent_id = root_id
        row_count = len(csv_bytes.decode("utf-8").strip().splitlines()) - 1
        chain = [
            (DatasetState.INGESTED, PipelineStage.INGESTION),
            (DatasetState.MAPPED, PipelineStage.COLUMN_MAPPING),
            (DatasetState.CLEANED, PipelineStage.CLEANING),
            (DatasetState.ENGINEERED, PipelineStage.FEATURE_ENGINEERING),
        ]
        last_art = raw_art
        for step_state, step_stage in chain:
            is_final = step_state == state
            step_rev = rev_id if is_final else uuid4()
            step_ref = ArtifactReference(
                factory_id=factory_id,
                format=ArtifactFormat.CSV,
                content_sha256=ref.content_sha256,
                size_bytes=ref.size_bytes,
            )
            storage.put(factory_id=factory_id, reference=step_ref, stream=BytesIO(csv_bytes))
            meta = DatasetMetadata(
                revision_id=step_rev,
                root_revision_id=root_id,
                factory_id=factory_id,
                domain="textile",
                process="weaving",
                dataset_id=dataset_id,
                contract_version="1.0.0",
                task_id=task_id,
                task_version="1.0.0",
                target_version="1.0.0",
                source_file_sha256=ref.content_sha256,
                state=step_state,
                row_count=row_count,
                columns=columns,
                transformation=TransformationRecord(
                    execution_id=uuid4(),
                    parent_revision_id=parent_id,
                    stage=step_stage,
                    operation="rem02_step",
                    implementation_version="1.0.0",
                    description=f"REM-02 {step_state.value}",
                ),
            )
            last_art = DatasetArtifact(metadata=meta, reference=step_ref)
            dataset_registry.register(factory_id=factory_id, artifact=last_art)
            parent_id = step_rev
            if is_final:
                return last_art
        return last_art

    metadata = DatasetMetadata(
        revision_id=rev_id,
        root_revision_id=root_id,
        factory_id=factory_id,
        domain="textile",
        process="weaving",
        dataset_id=dataset_id,
        contract_version="1.0.0",
        task_id=task_id,
        task_version="1.0.0",
        target_version="1.0.0",
        source_file_sha256=ref.content_sha256,
        state=state,
        row_count=len(csv_bytes.decode("utf-8").strip().splitlines()) - 1,
        columns=columns,
        transformation=TransformationRecord(
            execution_id=uuid4(),
            parent_revision_id=root_id,
            stage=stage_by_state[state],
            operation="rem02_test",
            implementation_version="1.0.0",
            description="REM-02 artifact",
        ),
    )
    return DatasetArtifact(metadata=metadata, reference=ref)


def _make_rem02_model_registry(
    *, root_dir: Path, model_storage: LocalModelArtifactStorage
) -> LocalModelRegistry:
    from tests.core._lifecycle_test_doubles import create_test_model_registry

    reg, _ = create_test_model_registry(root_dir=root_dir, model_storage=model_storage)
    return reg


def _register_active_model(
    *,
    model_storage: LocalModelArtifactStorage,
    model_registry: LocalModelRegistry,
    factory_id: UUID,
    contract: DatasetContract,
    estimator: object,
    version_number: int = 1,
    previous_model_version_id: UUID | None = None,
    task_id: str = "waste_regression",
) -> ModelRegistryEntry:
    from tests.core._lifecycle_test_doubles import (
        FileBackedAuthorityDouble,
        promotion_comparison,
        register_and_validate_with_double,
    )

    bundle = {
        "predictor_names": tuple(contract.predictor_names),
        "preprocessor": _QtyExtractorPreprocessor(),
        "estimator": estimator,
        "must_be_non_negative": False,
    }
    payload = pickle.dumps(bundle)
    cand = CandidateConfiguration(family="ridge", role=CandidateRole.CHALLENGER)
    ref = CandidateModelReference(
        factory_id=factory_id,
        execution_id=uuid4(),
        candidate_id=cand.candidate_id,
        content_sha256=calculate_bytes_sha256(payload),
        size_bytes=len(payload),
    )
    model_storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
    model_identity = PredictionModelIdentity(
        model_version_id=uuid4(),
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=task_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version=contract.target.version,
    )
    version = ModelVersion(
        identity=model_identity,
        version_number=version_number,
        training_run_id=uuid4(),
        selection_id=uuid4(),
        training_dataset_revision_id=uuid4(),
        split_id=uuid4(),
        candidate=cand,
        artifact=ref,
        feature_specification=ModelFeatureSpecification(
            feature_names=tuple(contract.predictor_names),
            target_name=contract.target.feature.name,
            target_unit=contract.target.feature.unit,
        ),
        contract_sha256=calculate_bytes_sha256(contract.model_dump_json().encode("utf-8")),
        implementation_sha256=calculate_bytes_sha256(b"rem02-test-impl"),
        previous_model_version_id=previous_model_version_id,
    )
    m_scope = ModelScope.from_identity(model_identity)
    auth = model_registry._evaluation_registry
    assert isinstance(auth, FileBackedAuthorityDouble)
    if previous_model_version_id is None:
        register_and_validate_with_double(
            reg=model_registry,
            auth=auth,
            scope=m_scope,
            version=version,
        )
        return model_registry.transition(
            request=ModelTransitionRequest(
                scope=m_scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=version.model_version_id,
                expected_active_model_version_id=None,
                requested_by="rem02_test",
                reason="Activate v1",
            )
        )
    active_snap = model_registry.get_active_snapshot(scope=m_scope)
    assert active_snap.entry is not None
    challenger_entry, eval_res = register_and_validate_with_double(
        reg=model_registry,
        auth=auth,
        scope=m_scope,
        version=version,
        active_entry=active_snap.entry,
        active_generation=active_snap.active_generation,
        active_mae=2.0,
        challenger_mae=1.0,
    )
    return model_registry.transition(
        request=ModelTransitionRequest(
            scope=m_scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=version.model_version_id,
            expected_active_model_version_id=previous_model_version_id,
            requested_by="rem02_test",
            reason="Promote v2",
            comparison=promotion_comparison(
                scope=m_scope,
                active_entry=active_snap.entry,
                challenger_entry=challenger_entry,
                evaluation=eval_res,
            ),
        )
    )


# ---------------------------------------------------------------------------
# Group A — Retry Idempotency (WP02-F04)
# ---------------------------------------------------------------------------


class TestPredictionObservationRetryIdempotency:
    """Exact retries must be idempotent, preserve resolution snapshots, and reject conflicts."""

    def test_exact_retry_is_idempotent_with_identical_ids_and_zero_historical_writes(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        csv_bytes = b"batch_id,qty\nB001,100.0\nB002,200.0\n"
        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=csv_bytes,
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=art.metadata.revision_id)

        first = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        obs_dir = lin_reg._scope_dir(scope) / "prediction_observations"
        obs_files_before = list(obs_dir.glob("*.json"))
        assert len(obs_files_before) == 1
        persisted_sha_before = sha256(obs_files_before[0].read_bytes()).hexdigest()

        second = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        assert second == first
        assert [o.observation_id for o in second.observations] == [
            o.observation_id for o in first.observations
        ]
        assert all(o.has_verified_deterministic_observation_id for o in second.observations)
        assert len(list(obs_dir.glob("*.json"))) == 1
        assert sha256(obs_files_before[0].read_bytes()).hexdigest() == persisted_sha_before

        # Historical lineage must remain completely untouched.
        scope_dir = lin_reg._scope_dir(scope)
        assert not (scope_dir / "identities").exists()
        assert not (scope_dir / "versions").exists()
        assert not (scope_dir / "memberships").exists()

    def test_exact_retry_preserves_original_resolution_snapshot_after_history_evolves(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        # t=1: Resolve prediction observation before B001 exists in historical lineage.
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id, dataset_revision_id=pred_art.metadata.revision_id
        )
        initial = builder.resolve_prediction_observations(
            scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
        )
        assert (
            initial.observations[0].resolution_status
            == PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE
        )
        assert initial.observations[0].known_record_id is None
        obs_path = lin_reg._prediction_observation_path(scope, pred_art.metadata.revision_id)
        initial_bytes_sha = sha256(obs_path.read_bytes()).hexdigest()

        # t=2: Register B001 into historical training lineage.
        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.5\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        builder.build_and_register(scope=scope, artifact=hist_art, contract=contract)

        # t=3: Exact retry on pred_art must succeed and preserve the original snapshot!
        retried = builder.resolve_prediction_observations(
            scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
        )
        assert retried == initial
        assert (
            retried.observations[0].resolution_status
            == PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE
        )
        assert retried.observations[0].known_record_id is None
        assert sha256(obs_path.read_bytes()).hexdigest() == initial_bytes_sha

    def test_shuffled_equivalent_batch_registration_is_idempotent(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\nB002,200.0\nB003,300.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=art.metadata.revision_id)
        original = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx
        )

        # Persist existing batch in shuffled row order (2, 0, 1) and verify exact retry reuses it.
        obs_path = lin_reg._prediction_observation_path(scope, art.metadata.revision_id)
        shuffled = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(
                original.observations[2],
                original.observations[0],
                original.observations[1],
            ),
        )
        obs_path.write_text(shuffled.model_dump_json(indent=2), encoding="utf-8")

        reused = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        assert reused == shuffled
        assert reused.ordered_observations == original.ordered_observations

    def test_conflicting_inputs_for_same_immutable_revision_rejected(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        shared_rev = uuid4()

        art1 = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            revision_id=shared_rev,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=shared_rev)
        original = builder.resolve_prediction_observations(
            scope=scope, artifact=art1, contract=contract, context=ctx
        )

        # Different qty under the same immutable revision_id fails provenance check.
        art_conflict = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,999.0\n",
            columns=PRED_COLS,
            revision_id=shared_rev,
        )
        with pytest.raises(ValueError, match="ARTIFACT_REFERENCE_MISMATCH"):
            builder.resolve_prediction_observations(
                scope=scope, artifact=art_conflict, contract=contract, context=ctx
            )
        assert lin_reg.get_prediction_observations(scope=scope, dataset_revision_id=shared_rev) == (
            original
        )


# ---------------------------------------------------------------------------
# Group B — Observation Identity Isolation (REM02-A)
# ---------------------------------------------------------------------------


class TestPredictionObservationIdentityIsolation:
    """Verify deterministic UUIDv5 specification and strict scope/revision/row isolation."""

    def test_deterministic_uuidv5_matches_canonical_json_spec(self) -> None:
        factory_id = UUID("11111111-1111-4111-8111-111111111111")
        rev_id = UUID("22222222-2222-4222-8222-222222222222")
        scope = _make_scope(factory_id=factory_id)
        input_sha = "a" * 64

        expected_payload = (
            '{"dataset_id":"rem02_ds","domain":"textile",'
            '"factory_id":"11111111-1111-4111-8111-111111111111",'
            '"identity_namespace":"production_record","identity_version":"1.0.0",'
            f'"observation_id_version":"{PREDICTION_OBSERVATION_ID_VERSION}",'
            '"prediction_dataset_revision_id":"22222222-2222-4222-8222-222222222222",'
            '"prediction_fingerprint_version":"3.0.0",'
            f'"prediction_input_sha256":"{input_sha}",'
            '"process":"weaving","row_position":0}'
        )
        expected_uuid = uuid5(PREDICTION_OBSERVATION_NAMESPACE_UUID, expected_payload)

        actual = calculate_prediction_observation_id(
            scope=scope,
            prediction_dataset_revision_id=rev_id,
            row_position=0,
            prediction_input_sha256=input_sha,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        assert actual == expected_uuid
        assert actual.version == 5

    def test_observation_identity_changes_across_revision_factory_scope_and_row_position(
        self,
    ) -> None:
        f1, f2 = uuid4(), uuid4()
        r1, r2 = uuid4(), uuid4()
        sha_in = "b" * 64

        base_scope = _make_scope(factory_id=f1)
        id_base = calculate_prediction_observation_id(
            scope=base_scope,
            prediction_dataset_revision_id=r1,
            row_position=0,
            prediction_input_sha256=sha_in,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        id_diff_rev = calculate_prediction_observation_id(
            scope=base_scope,
            prediction_dataset_revision_id=r2,
            row_position=0,
            prediction_input_sha256=sha_in,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        id_diff_factory = calculate_prediction_observation_id(
            scope=_make_scope(factory_id=f2),
            prediction_dataset_revision_id=r1,
            row_position=0,
            prediction_input_sha256=sha_in,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        id_diff_scope = calculate_prediction_observation_id(
            scope=_make_scope(factory_id=f1, identity_version="2.0.0"),
            prediction_dataset_revision_id=r1,
            row_position=0,
            prediction_input_sha256=sha_in,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        id_diff_row = calculate_prediction_observation_id(
            scope=base_scope,
            prediction_dataset_revision_id=r1,
            row_position=1,
            prediction_input_sha256=sha_in,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        assert len({id_base, id_diff_rev, id_diff_factory, id_diff_scope, id_diff_row}) == 5

    def test_different_model_versions_do_not_change_observation_identity(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )

        ctx_m1 = _make_context(
            factory_id=factory_id,
            dataset_revision_id=art.metadata.revision_id,
            model_version_id=uuid4(),
        )
        ctx_m2 = _make_context(
            factory_id=factory_id,
            dataset_revision_id=art.metadata.revision_id,
            model_version_id=uuid4(),
        )
        b1 = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx_m1
        )
        b2 = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx_m2
        )
        assert b1.observations[0].observation_id == b2.observations[0].observation_id


# ---------------------------------------------------------------------------
# Group C — Batch Integrity (REM02-C)
# ---------------------------------------------------------------------------


class TestPredictionObservationBatchIntegrity:
    """Enforce contract-level and artifact-level invariants on PredictionObservationBatch."""

    def _make_obs(
        self,
        *,
        scope: RecordScope,
        rev_id: UUID,
        row_position: int,
        input_sha: str,
        observation_id: UUID | None = None,
    ) -> PredictionObservation:
        kwargs: dict[str, object] = {
            "scope": scope,
            "prediction_dataset_revision_id": rev_id,
            "row_position": row_position,
            "business_key_sha256": sha256(f"bk-{row_position}".encode()).hexdigest(),
            "prediction_input_sha256": input_sha,
            "prediction_fingerprint_version": FINGERPRINT_VERSION_V3,
            "resolution_status": PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
            "known_record_id": None,
        }
        if observation_id is not None:
            kwargs["observation_id"] = observation_id
        return PredictionObservation(**kwargs)  # type: ignore[arg-type]

    def test_structural_batch_invariants_reject_duplicates_gaps_and_scope_mismatches(self) -> None:
        f1, f2 = uuid4(), uuid4()
        scope1 = _make_scope(factory_id=f1)
        scope2 = _make_scope(factory_id=f2)
        rev1, rev2 = uuid4(), uuid4()
        sha0, sha1 = "a" * 64, "b" * 64

        # Duplicate observation_id
        shared_oid = uuid4()
        o0 = self._make_obs(
            scope=scope1, rev_id=rev1, row_position=0, input_sha=sha0, observation_id=shared_oid
        )
        o1 = self._make_obs(
            scope=scope1, rev_id=rev1, row_position=1, input_sha=sha1, observation_id=shared_oid
        )
        with pytest.raises(ValidationError, match="Observation IDs must be unique"):
            PredictionObservationBatch(
                scope=scope1, prediction_dataset_revision_id=rev1, observations=(o0, o1)
            )

        # Duplicate row_position
        d0 = self._make_obs(scope=scope1, rev_id=rev1, row_position=0, input_sha=sha0)
        d1 = self._make_obs(scope=scope1, rev_id=rev1, row_position=0, input_sha=sha1)
        with pytest.raises(ValidationError, match="row positions must be unique"):
            PredictionObservationBatch(
                scope=scope1, prediction_dataset_revision_id=rev1, observations=(d0, d1)
            )

        # Missing row_position / gap (0 and 2, missing 1)
        g0 = self._make_obs(scope=scope1, rev_id=rev1, row_position=0, input_sha=sha0)
        g2 = self._make_obs(scope=scope1, rev_id=rev1, row_position=2, input_sha=sha1)
        with pytest.raises(ValidationError, match="contiguous sequence"):
            PredictionObservationBatch(
                scope=scope1, prediction_dataset_revision_id=rev1, observations=(g0, g2)
            )

        # Out-of-range row_position (only position 1)
        oor = self._make_obs(scope=scope1, rev_id=rev1, row_position=1, input_sha=sha0)
        with pytest.raises(ValidationError, match="contiguous sequence"):
            PredictionObservationBatch(
                scope=scope1, prediction_dataset_revision_id=rev1, observations=(oor,)
            )

        # Wrong revision inside observation
        wrong_rev = self._make_obs(scope=scope1, rev_id=rev2, row_position=0, input_sha=sha0)
        with pytest.raises(ValidationError, match="revision does not match"):
            PredictionObservationBatch(
                scope=scope1, prediction_dataset_revision_id=rev1, observations=(wrong_rev,)
            )

        # Wrong factory / scope inside observation
        wrong_scope = self._make_obs(scope=scope2, rev_id=rev1, row_position=0, input_sha=sha0)
        with pytest.raises(ValidationError, match="scope does not match"):
            PredictionObservationBatch(
                scope=scope1, prediction_dataset_revision_id=rev1, observations=(wrong_scope,)
            )

    def test_artifact_validation_rejects_empty_batch_wrong_count_and_wrong_scope(
        self, tmp_path: Path
    ) -> None:
        f1, f2 = uuid4(), uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg")
        scope1 = _make_scope(factory_id=f1)
        scope2 = _make_scope(factory_id=f2)

        art = _store_artifact(
            storage,
            factory_id=f1,
            csv_bytes=b"batch_id,qty\nB001,100.0\nB002,200.0\n",
            columns=PRED_COLS,
        )

        # Empty batch rejected against non-empty artifact and by registry.
        empty_batch = PredictionObservationBatch(
            scope=scope1,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(),
        )
        with pytest.raises(ValueError, match="Empty prediction observation batch"):
            empty_batch.validate_artifact(art)
        with pytest.raises(RegistryConflictError, match="empty prediction observation batch"):
            lin_reg.register_prediction_observations(scope=scope1, batch=empty_batch)

        # Wrong observation count (1 obs for 2-row artifact).
        one_obs = PredictionObservationBatch(
            scope=scope1,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(
                self._make_obs(
                    scope=scope1,
                    rev_id=art.metadata.revision_id,
                    row_position=0,
                    input_sha="a" * 64,
                ),
            ),
        )
        with pytest.raises(ValueError, match="Observation count does not match"):
            one_obs.validate_artifact(art)

        # Wrong factory scope against artifact.
        wrong_factory_batch = PredictionObservationBatch(
            scope=scope2,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(
                self._make_obs(
                    scope=scope2,
                    rev_id=art.metadata.revision_id,
                    row_position=0,
                    input_sha="a" * 64,
                ),
                self._make_obs(
                    scope=scope2,
                    rev_id=art.metadata.revision_id,
                    row_position=1,
                    input_sha="b" * 64,
                ),
            ),
        )
        with pytest.raises(ValueError, match="factory_id"):
            wrong_factory_batch.validate_artifact(art)

        # Shuffled contiguous batch is structurally valid and ordered_observations restores 0..1.
        o0 = self._make_obs(
            scope=scope1, rev_id=art.metadata.revision_id, row_position=0, input_sha="a" * 64
        )
        o1 = self._make_obs(
            scope=scope1, rev_id=art.metadata.revision_id, row_position=1, input_sha="b" * 64
        )
        shuffled = PredictionObservationBatch(
            scope=scope1,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(o1, o0),
        )
        shuffled.validate_artifact(art)
        assert [o.row_position for o in shuffled.ordered_observations] == [0, 1]


# ---------------------------------------------------------------------------
# Group D — Cached Observation Provenance (REM02-D)
# ---------------------------------------------------------------------------


class TestCachedObservationProvenance:
    """Verify fail-closed cached observation provenance verification without double CSV reads."""

    def test_cached_provenance_rejects_tampered_hashes_versions_and_legacy_batches(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=art.metadata.revision_id)
        valid_batch = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        valid_obs = valid_batch.observations[0]

        # Valid cached batch passes without rewriting persisted file.
        obs_path = lin_reg._prediction_observation_path(scope, art.metadata.revision_id)
        sha_before = sha256(obs_path.read_bytes()).hexdigest()
        verified = builder.verify_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx, batch=valid_batch
        )
        assert verified == valid_batch
        assert sha256(obs_path.read_bytes()).hexdigest() == sha_before

        # 1. Mismatched prediction_input_sha256
        bad_input = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(valid_obs.model_copy(update={"prediction_input_sha256": "f" * 64}),),
        )
        with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=bad_input
            )

        # 2. Mismatched business_key_sha256
        bad_bk = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(valid_obs.model_copy(update={"business_key_sha256": "e" * 64}),),
        )
        with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=bad_bk
            )

        # 3. Wrong fingerprint version (2.0.0)
        bad_ver = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(
                valid_obs.model_copy(update={"prediction_fingerprint_version": "2.0.0"}),
            ),
        )
        with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=bad_ver
            )

        # 4. Legacy observation without version metadata (None)
        legacy_no_ver = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(valid_obs.model_copy(update={"prediction_fingerprint_version": None}),),
        )
        with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=legacy_no_ver
            )

        # 5. Non-deterministic random UUIDv4 observation_id
        random_oid = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=art.metadata.revision_id,
            observations=(valid_obs.model_copy(update={"observation_id": uuid4()}),),
        )
        with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=random_oid
            )

        # 6. Wrong task provenance via IndustrialTaskContract
        wrong_task = IndustrialTaskContract(
            task_id="other_task",
            version="1.0.0",
            display_name="Other Task",
            description="Different task",
            module=PlatformModule.WASTE_MANAGEMENT,
            task_type=TaskType.REGRESSION,
            dataset_contract=contract,
        )
        with pytest.raises(ValueError, match="TASK_ID_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope,
                artifact=art,
                contract=contract,
                context=ctx,
                batch=valid_batch,
                task_contract=wrong_task,
            )

        # 7. Unregistered / tampered artifact against DatasetRegistry
        fake_art = art.model_copy(
            update={"metadata": art.metadata.model_copy(update={"row_count": 2})}
        )
        with pytest.raises(ValueError, match="ARTIFACT_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=fake_art, contract=contract, context=ctx, batch=valid_batch
            )

    def test_corrupted_artifact_and_tampered_cache_blocked_in_prediction_engine(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.1),
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )

        # First call resolves observations and scores cleanly.
        res1 = engine.predict(
            context=ctx, artifact=art, contract=contract, model=active.version.identity
        )
        assert res1.successful_count == 1

        # Tamper persisted cached observation prediction_input_sha256 on disk.
        obs_path = lin_reg._prediction_observation_path(scope, art.metadata.revision_id)
        payload = json.loads(obs_path.read_text(encoding="utf-8"))
        payload["observations"][0]["prediction_input_sha256"] = "0" * 64
        obs_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        with pytest.raises(DataAccessDeniedError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            engine.predict(
                context=ctx, artifact=art, contract=contract, model=active.version.identity
            )

        # Corrupt stored CSV artifact bytes on disk -> storage integrity check rejects.
        blob_files = list((tmp_path / "blobs").rglob("*"))
        csv_blobs = [
            p for p in blob_files if p.is_file() and p.read_bytes().startswith(b"batch_id")
        ]
        assert csv_blobs
        for blob in csv_blobs:
            blob.write_bytes(b"CORRUPTED_BYTES")
        with pytest.raises(ArtifactIntegrityError):
            engine.predict(
                context=ctx, artifact=art, contract=contract, model=active.version.identity
            )


# ---------------------------------------------------------------------------
# Group E — Historical Identity Resolution (REM02-E)
# ---------------------------------------------------------------------------


class TestPredictionHistoricalIdentityResolution:
    """Verify exact RecordMatchStatus -> PredictionIdentityStatus mapping without history writes."""

    def test_all_resolution_statuses_and_migration_required_never_exposes_record_id(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        # Seed: B_KNOWN (confirmed v3), B_UNVERIFIED (unverified v3), B_AMBIG (ambiguous v3).
        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB_KNOWN,100.0,2.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        s_hist = builder.build_and_register(scope=scope, artifact=hist_art, contract=contract)
        known_rec_id = s_hist.manifest.memberships[0].record_id

        bk_unver = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("B_UNVER", data_type=DataType.STRING))],
        )
        lin_reg.register_identity(
            scope=scope,
            identity=RecordIdentity(
                scope=scope,
                business_key_sha256=bk_unver,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.UNVERIFIED,
            ),
        )
        bk_ambig = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("B_AMBIG", data_type=DataType.STRING))],
        )
        lin_reg.register_identity(
            scope=scope,
            identity=RecordIdentity(
                scope=scope,
                business_key_sha256=bk_ambig,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.AMBIGUOUS,
            ),
        )

        inv_before = lin_reg.inspect_scope_inventory(scope=scope)

        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB_KNOWN,100.0\nB_NEW,150.0\nB_UNVER,200.0\nB_AMBIG,250.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id, dataset_revision_id=pred_art.metadata.revision_id
        )
        batch = builder.resolve_prediction_observations(
            scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
        )
        obs = batch.ordered_observations
        assert obs[0].resolution_status == PredictionIdentityStatus.KNOWN_HISTORICAL
        assert obs[0].known_record_id == known_rec_id

        assert obs[1].resolution_status == PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE
        assert obs[1].known_record_id is None

        assert obs[2].resolution_status == PredictionIdentityStatus.UNVERIFIED
        assert obs[2].known_record_id is None
        assert obs[2].reason is not None

        assert obs[3].resolution_status == PredictionIdentityStatus.AMBIGUOUS
        assert obs[3].known_record_id is None
        assert obs[3].reason is not None

        # Historical inventory must be completely unchanged.
        inv_after = lin_reg.inspect_scope_inventory(scope=scope)
        assert inv_after.identity_count == inv_before.identity_count
        assert inv_after.version_count == inv_before.version_count

        # Separate legacy v1 scope -> MIGRATION_REQUIRED with known_record_id=None.
        legacy_contract = _make_contract(dataset_id="legacy_pred_ds")
        legacy_scope = _make_scope(factory_id=factory_id, dataset_id="legacy_pred_ds")
        legacy_hist = _store_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="legacy_pred_ds",
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        builder.build_and_register(
            scope=legacy_scope,
            artifact=legacy_hist,
            contract=legacy_contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )
        legacy_pred = _store_artifact(
            storage,
            factory_id=factory_id,
            dataset_id="legacy_pred_ds",
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        legacy_ctx = _make_context(
            factory_id=factory_id,
            dataset_id="legacy_pred_ds",
            dataset_revision_id=legacy_pred.metadata.revision_id,
        )
        mig_batch = builder.resolve_prediction_observations(
            scope=legacy_scope,
            artifact=legacy_pred,
            contract=legacy_contract,
            context=legacy_ctx,
        )
        assert (
            mig_batch.observations[0].resolution_status
            == PredictionIdentityStatus.MIGRATION_REQUIRED
        )
        assert mig_batch.observations[0].known_record_id is None
        assert mig_batch.observations[0].reason is not None


# ---------------------------------------------------------------------------
# Group F — Physical Row Alignment (REM02-F, WP02-F05)
# ---------------------------------------------------------------------------


class TestPredictionPhysicalRowAlignment:
    """Verify exact physical row alignment under shuffled caches, custom indices, and bad shapes."""

    def test_shuffled_persisted_observations_align_predictions_and_rates_by_row_position(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        # Register B_ROW0 and B_ROW2 as historical so record_ids are distinguishable per row.
        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB_ROW0,100.0,1.0\nB_ROW2,500.0,5.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        s_hist = builder.build_and_register(scope=scope, artifact=hist_art, contract=contract)
        rec_row0 = s_hist.manifest.memberships[0].record_id
        rec_row2 = s_hist.manifest.memberships[1].record_id

        # Estimator outputs: 0.05 * qty + 5.0
        # Row 0 (qty=100): pred=10.0, rate=(10/100)*100 = 10.0%
        # Row 1 (qty=200): pred=15.0, rate=(15/200)*100 = 7.5%
        # Row 2 (qty=500): pred=30.0, rate=(30/500)*100 = 6.0%
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.05, offset=5.0),
        )
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB_ROW0,100.0\nB_ROW1,200.0\nB_ROW2,500.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        resolved = builder.resolve_prediction_observations(
            scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
        )

        # Persist the observation batch in deliberately SHUFFLED order (2, 0, 1) on disk!
        obs_path = lin_reg._prediction_observation_path(scope, pred_art.metadata.revision_id)
        shuffled = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=pred_art.metadata.revision_id,
            observations=(
                resolved.observations[2],
                resolved.observations[0],
                resolved.observations[1],
            ),
        )
        obs_path.write_text(shuffled.model_dump_json(indent=2), encoding="utf-8")

        # Spy on storage.open_verified to verify the CSV artifact is read ONLY ONCE!
        read_count = 0
        orig_open = storage.open_verified

        def _counting_open(*args, **kwargs):
            nonlocal read_count
            read_count += 1
            return orig_open(*args, **kwargs)

        storage.open_verified = _counting_open  # type: ignore[method-assign]

        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        result = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        assert read_count == 1
        assert len(result.predictions) == 3

        p0, p1, p2 = result.predictions
        assert p0.row_position == 0
        assert p0.observation_id == resolved.observations[0].observation_id
        assert p0.record_id == rec_row0
        assert p0.predicted_value == pytest.approx(10.0)
        assert p0.derived_rate is not None
        assert p0.derived_rate.denominator_value == pytest.approx(100.0)
        assert p0.derived_rate.value == pytest.approx(10.0)

        assert p1.row_position == 1
        assert p1.observation_id == resolved.observations[1].observation_id
        assert p1.record_id is None
        assert p1.predicted_value == pytest.approx(15.0)
        assert p1.derived_rate is not None
        assert p1.derived_rate.denominator_value == pytest.approx(200.0)
        assert p1.derived_rate.value == pytest.approx(7.5)

        assert p2.row_position == 2
        assert p2.observation_id == resolved.observations[2].observation_id
        assert p2.record_id == rec_row2
        assert p2.predicted_value == pytest.approx(30.0)
        assert p2.derived_rate is not None
        assert p2.derived_rate.denominator_value == pytest.approx(500.0)
        assert p2.derived_rate.value == pytest.approx(6.0)

    def test_non_default_dataframe_index_aligns_by_physical_row_position(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()

        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.2, offset=0.0),
        )
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB0,100.0\nB1,300.0\nB2,500.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )

        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
            csv_reader=_CustomIndexCsvReader([500, 10, 999]),
        )
        result = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        assert [p.row_position for p in result.predictions] == [0, 1, 2]
        assert [p.predicted_value for p in result.predictions] == [
            pytest.approx(20.0),
            pytest.approx(60.0),
            pytest.approx(100.0),
        ]
        assert [p.derived_rate.denominator_value for p in result.predictions if p.derived_rate] == [
            pytest.approx(100.0),
            pytest.approx(300.0),
            pytest.approx(500.0),
        ]

    def test_row_alignment_rejects_bad_estimator_lengths_and_bad_observation_positions(
        self, tmp_path: Path
    ) -> None:
        # Direct checks on _index_observations_by_row_position
        scope = _make_scope(factory_id=uuid4())
        rev_id = uuid4()
        o0 = PredictionObservation(
            scope=scope,
            prediction_dataset_revision_id=rev_id,
            row_position=0,
            business_key_sha256="a" * 64,
            prediction_input_sha256="b" * 64,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
            resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
        )
        o2 = PredictionObservation(
            scope=scope,
            prediction_dataset_revision_id=rev_id,
            row_position=2,
            business_key_sha256="c" * 64,
            prediction_input_sha256="d" * 64,
            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
            resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
        )
        with pytest.raises(DataAccessDeniedError, match="Duplicate"):
            CorePredictionEngine._index_observations_by_row_position((o0, o0), expected_row_count=2)
        with pytest.raises(DataAccessDeniedError, match="missing positions"):
            CorePredictionEngine._index_observations_by_row_position((o0,), expected_row_count=2)
        with pytest.raises(DataAccessDeniedError, match="out of range"):
            CorePredictionEngine._index_observations_by_row_position((o0, o2), expected_row_count=2)

        # Bad estimator output length (2 outputs for 3 rows) and bad 2-D shape
        for bad_est in (_BadLengthEstimator(), _Bad2DEstimator()):
            sub = tmp_path / type(bad_est).__name__
            factory_id = uuid4()
            storage = LocalDatasetArtifactStorage(sub / "blobs")
            model_storage = LocalModelArtifactStorage(sub / "models")
            ds_reg = LocalDatasetRegistry(sub / "ds_reg", storage)
            lin_reg = LocalRecordLineageRegistry(sub / "lin_reg", dataset_registry=ds_reg)
            model_reg = _make_rem02_model_registry(
                root_dir=sub / "model_reg", model_storage=model_storage
            )
            contract = _make_contract()
            active = _register_active_model(
                model_storage=model_storage,
                model_registry=model_reg,
                factory_id=factory_id,
                contract=contract,
                estimator=bad_est,
            )
            pred_art = _store_artifact(
                storage,
                factory_id=factory_id,
                csv_bytes=b"batch_id,qty\nB0,100.0\nB1,200.0\nB2,300.0\n",
                columns=PRED_COLS,
                dataset_registry=ds_reg,
            )
            pred_ctx = _make_context(
                factory_id=factory_id,
                dataset_revision_id=pred_art.metadata.revision_id,
                model_version_id=active.version.model_version_id,
            )
            provider = LocalActiveModelProvider(
                model_registry=model_reg, model_storage=model_storage
            )
            engine = CorePredictionEngine(
                active_model_provider=provider,
                dataset_storage=storage,
                lineage_registry=lin_reg,
                dataset_registry=ds_reg,
            )
            with pytest.raises(DataAccessDeniedError, match="Estimator output shape"):
                engine.predict(
                    context=pred_ctx,
                    artifact=pred_art,
                    contract=contract,
                    model=active.version.identity,
                )


# ---------------------------------------------------------------------------
# Group G — Execution Boundaries, Model Promotion Reuse & REM-01 Compat
# ---------------------------------------------------------------------------


class TestPredictionExecutionBoundariesAndCompat:
    """Verify observation reuse across active model promotions, warnings, and REM-01 vectors."""

    def test_new_active_model_reuses_observations_without_reusing_results_or_retraining(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        m1 = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.1, offset=0.0),
            version_number=1,
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )

        # Score with active model v1.
        ctx1 = _make_context(
            factory_id=factory_id,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=m1.version.model_version_id,
        )
        res1 = engine.predict(
            context=ctx1, artifact=pred_art, contract=contract, model=m1.version.identity
        )
        assert res1.predictions[0].predicted_value == pytest.approx(10.0)
        obs_path = lin_reg._prediction_observation_path(scope, pred_art.metadata.revision_id)
        obs_sha_after_m1 = sha256(obs_path.read_bytes()).hexdigest()

        # Promote active model v2 (different multiplier -> distinct result!).
        m2 = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.25, offset=0.0),
            version_number=2,
            previous_model_version_id=m1.version.model_version_id,
        )
        ctx2 = _make_context(
            factory_id=factory_id,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=m2.version.model_version_id,
        )
        res2 = engine.predict(
            context=ctx2, artifact=pred_art, contract=contract, model=m2.version.identity
        )

        # Same observation identity, untouched persisted file, distinct model & prediction result!
        assert res2.predictions[0].observation_id == res1.predictions[0].observation_id
        assert res2.model.model_version_id == m2.version.model_version_id
        assert res2.model.model_version_id != res1.model.model_version_id
        assert res2.predictions[0].predicted_value == pytest.approx(25.0)
        assert sha256(obs_path.read_bytes()).hexdigest() == obs_sha_after_m1

        # Archived v1 is still denied active-model execution.
        with pytest.raises(DataAccessDeniedError, match="not the currently active model"):
            engine.predict(
                context=ctx1, artifact=pred_art, contract=contract, model=m1.version.identity
            )

    def test_prediction_emits_structured_warning_for_migration_required_observation(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        # Seed legacy v1 historical record so prediction observation resolves MIGRATION_REQUIRED.
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        builder.build_and_register(
            scope=scope,
            artifact=hist_art,
            contract=contract,
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
        )

        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.1),
        )
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        result = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        pred = result.predictions[0]
        assert pred.status == PredictionStatus.SUCCEEDED
        assert pred.record_id is None
        assert any("OBSERVATION_IDENTITY_MIGRATION_REQUIRED" in w for w in pred.warnings)

    def test_rem01_historical_v2_and_v3_golden_vectors_unchanged(self) -> None:
        assert (
            calculate_record_fingerprint(
                (FingerprintField(name="batch_id", value="B001"),),
                namespace="business_key",
                version=FINGERPRINT_VERSION_V2,
            )
            == "b8ed8dc889452ab96cd1d1eb2eb921c2de5e13a3349955d9d4a54c440b9c0044"
        )
        assert (
            hash_canonical_v2_row(
                namespace="business_key",
                field_pairs=[("batch_id", "str:B001")],
                version=FINGERPRINT_VERSION_V2,
            )
            == "e87c0eb1305a838005ff57f7224c2f6ed0312d19d9afac23fe588f6ad9f634d9"
        )
        expected_v3 = sha256(
            b'{"fields":{"batch_id":{"t":"str","v":"B001"}},'
            b'"namespace":"business_key","version":"3.0.0"}'
        ).hexdigest()
        assert (
            calculate_record_fingerprint(
                (FingerprintField(name="batch_id", value="B001", data_type=DataType.STRING),),
                namespace="business_key",
                version=FINGERPRINT_VERSION_V3,
            )
            == expected_v3
        )


# ---------------------------------------------------------------------------
# Group H — Sealed Verified Frame Provenance Boundary (REM02-F01)
# ---------------------------------------------------------------------------


class _CountingLinearEstimator(_DeterministicLinearEstimator):
    """Linear estimator tracking predict() calls across pickle round-trips via a class map."""

    _call_counts: dict[str, int] = {}

    def __init__(self, *, multiplier: float = 0.1, offset: float = 0.0) -> None:
        super().__init__(multiplier=multiplier, offset=offset)
        self._tag = str(uuid4())
        _CountingLinearEstimator._call_counts[self._tag] = 0

    @property
    def predict_calls(self) -> int:
        return _CountingLinearEstimator._call_counts.get(self._tag, 0)

    def predict(self, X: np.ndarray) -> np.ndarray:
        _CountingLinearEstimator._call_counts[self._tag] = (
            _CountingLinearEstimator._call_counts.get(self._tag, 0) + 1
        )
        return super().predict(X)


class TestVerifiedFrameProvenanceBoundary:
    """Prevent caller-supplied or mutated DataFrames from bypassing artifact integrity."""

    def test_public_methods_reject_caller_supplied_dataframes_and_frame_forgery(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)
        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=art.metadata.revision_id)
        forged_df = pd.DataFrame({"batch_id": ["B999"], "qty": [999.0]})

        with pytest.raises(TypeError):
            builder.resolve_prediction_observations(  # type: ignore[call-arg]
                scope=scope,
                artifact=art,
                contract=contract,
                context=ctx,
                df=forged_df,
            )

        valid_batch = builder.resolve_prediction_observations(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        with pytest.raises(TypeError):
            builder.verify_prediction_observations(  # type: ignore[call-arg]
                scope=scope,
                artifact=art,
                contract=contract,
                context=ctx,
                batch=valid_batch,
                df=forged_df,
            )

        with pytest.raises(TypeError, match="cannot be instantiated directly"):
            VerifiedPredictionFrame(
                _token=object(),
                scope=scope,
                artifact=art,
                contract=contract,
                _storage=storage,
                _df=forged_df,
                row_count=1,
                columns=("batch_id", "qty"),
            )

        with pytest.raises(ValueError, match="UNVERIFIED_PREDICTION_FRAME"):
            builder._verify_prediction_observations_from_frame(
                verified_frame=forged_df,  # type: ignore[arg-type]
                context=ctx,
                batch=valid_batch,
            )

    def test_mutated_predictors_keys_and_reordered_rows_cannot_bypass_verified_artifact(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\nB002,200.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        est = _CountingLinearEstimator(multiplier=0.1)
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=est,
        )
        ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )

        # Mutating exported DataFrame (predictor, business key, row order) never mutates snapshot.
        verified_frame = builder.load_verified_prediction_frame(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        mutated = verified_frame.to_dataframe()
        mutated.loc[0, "qty"] = "999.0"
        mutated.loc[0, "batch_id"] = "B_FORGED"
        mutated = mutated.iloc[::-1].reset_index(drop=True)
        fresh = verified_frame.to_dataframe()
        assert list(fresh["batch_id"]) == ["B001", "B002"]
        assert list(fresh["qty"]) == ["100.0", "200.0"]

        resolved = builder._resolve_prediction_observations_from_frame(
            verified_frame=verified_frame, context=ctx, expected_artifact=art
        )

        # Build tampered caches with same schema/row count for:
        # 1) modified predictor value, 2) modified business key, 3) reordered rows.
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        obs_path = lin_reg._prediction_observation_path(scope, art.metadata.revision_id)

        tampered_csvs = [
            b"batch_id,qty\nB001,999.0\nB002,200.0\n",  # modified predictor
            b"batch_id,qty\nB999,100.0\nB002,200.0\n",  # modified business key
            b"batch_id,qty\nB002,200.0\nB001,100.0\n",  # reordered rows
        ]
        for idx, bad_csv in enumerate(tampered_csvs):
            alt_art = _store_artifact(
                storage,
                factory_id=factory_id,
                csv_bytes=bad_csv,
                columns=PRED_COLS,
                revision_id=uuid4(),
            )
            alt_ctx = _make_context(
                factory_id=factory_id, dataset_revision_id=alt_art.metadata.revision_id
            )
            alt_batch = builder.resolve_prediction_observations_standalone(
                scope=scope, artifact=alt_art, contract=contract, context=alt_ctx
            )
            # Rebind revision_id to art to simulate a forged cache with matching schema/count.
            rebound = PredictionObservationBatch(
                scope=scope,
                prediction_dataset_revision_id=art.metadata.revision_id,
                observations=tuple(
                    PredictionObservation(
                        scope=scope,
                        prediction_dataset_revision_id=art.metadata.revision_id,
                        row_position=o.row_position,
                        business_key_sha256=o.business_key_sha256,
                        prediction_input_sha256=o.prediction_input_sha256,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=o.resolution_status,
                        known_record_id=None,
                    )
                    for o in alt_batch.observations
                ),
            )
            obs_path.write_text(rebound.model_dump_json(indent=2), encoding="utf-8")

            with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
                builder.verify_prediction_observations(
                    scope=scope,
                    artifact=art,
                    contract=contract,
                    context=ctx,
                    batch=rebound,
                )
            with pytest.raises(
                DataAccessDeniedError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"
            ):
                engine.predict(
                    context=ctx, artifact=art, contract=contract, model=active.version.identity
                )
            assert est.predict_calls == 0, f"Estimator must not execute for case {idx}"

        # Restore genuine batch and confirm clean verification passes.
        obs_path.write_text(resolved.model_dump_json(indent=2), encoding="utf-8")
        assert (
            builder.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=resolved
            )
            == resolved
        )

    def test_frame_from_artifact_a_rejected_for_artifact_b(self, tmp_path: Path) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art_a = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        art_b = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,999.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx_a = _make_context(factory_id=factory_id, dataset_revision_id=art_a.metadata.revision_id)
        ctx_b = _make_context(factory_id=factory_id, dataset_revision_id=art_b.metadata.revision_id)

        frame_a = builder.load_verified_prediction_frame(
            scope=scope, artifact=art_a, contract=contract, context=ctx_a
        )
        batch_b = builder.resolve_prediction_observations(
            scope=scope, artifact=art_b, contract=contract, context=ctx_b
        )

        with pytest.raises(ValueError, match="ARTIFACT_FRAME_MISMATCH"):
            builder._resolve_prediction_observations_from_frame(
                verified_frame=frame_a, context=ctx_b, expected_artifact=art_b
            )
        with pytest.raises(ValueError, match="ARTIFACT_FRAME_MISMATCH"):
            builder._verify_prediction_observations_from_frame(
                verified_frame=frame_a, context=ctx_b, batch=batch_b, expected_artifact=art_b
            )
        assert (
            lin_reg.get_prediction_observations(
                scope=scope, dataset_revision_id=art_b.metadata.revision_id
            )
            == batch_b
        )

    def test_corrupted_artifact_cannot_be_bypassed_and_engine_reads_csv_once(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        est = _CountingLinearEstimator(multiplier=0.1)
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=est,
        )
        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )

        read_count = 0
        orig_open = storage.open_verified

        def _counting_open(*args, **kwargs):
            nonlocal read_count
            read_count += 1
            return orig_open(*args, **kwargs)

        storage.open_verified = _counting_open  # type: ignore[method-assign]

        # Cold run: exactly 1 verified CSV read.
        res1 = engine.predict(
            context=ctx, artifact=art, contract=contract, model=active.version.identity
        )
        assert res1.successful_count == 1
        assert read_count == 1
        assert est.predict_calls == 1

        # Warm cached run: still exactly 1 verified CSV read.
        res2 = engine.predict(
            context=ctx, artifact=art, contract=contract, model=active.version.identity
        )
        assert res2.successful_count == 1
        assert read_count == 2
        assert est.predict_calls == 2

        # Corrupt stored CSV bytes: engine and builder must fail closed without scoring.
        for blob in (tmp_path / "blobs").rglob("*"):
            if blob.is_file() and blob.read_bytes().startswith(b"batch_id"):
                blob.write_bytes(b"CORRUPTED_BYTES")

        with pytest.raises(ArtifactIntegrityError):
            engine.predict(
                context=ctx, artifact=art, contract=contract, model=active.version.identity
            )
        assert est.predict_calls == 2

        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        with pytest.raises(ArtifactIntegrityError):
            builder.load_verified_prediction_frame(
                scope=scope, artifact=art, contract=contract, context=ctx
            )


# ---------------------------------------------------------------------------
# Group I — Cached & Initial Historical Identity Reference Integrity (REM02-F02)
# ---------------------------------------------------------------------------


class _MalformedMatchRegistry(LocalRecordLineageRegistry):
    """Test double returning an inconsistent match response to verify fail-closed guards."""

    def __init__(
        self,
        registry_dir: Path,
        *,
        dataset_registry: LocalDatasetRegistry,
        forced_version: RecordVersion,
    ) -> None:
        super().__init__(registry_dir, dataset_registry=dataset_registry)
        self._forced_version = forced_version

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
        return RecordMatchResult(
            status=RecordMatchStatus.EXACT_MATCH,
            matched_version=self._forced_version,
        )


class TestCachedHistoricalReferenceIntegrity:
    """Verify KNOWN_HISTORICAL referential integrity without re-resolving immutable snapshots."""

    def test_tampered_cached_known_historical_references_rejected_before_scoring(
        self, tmp_path: Path
    ) -> None:
        f1, f2 = uuid4(), uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope1 = _make_scope(factory_id=f1)
        scope2 = _make_scope(factory_id=f2)

        # Register two confirmed V3 historical records in factory 1 (B001 -> rec1, B002 -> rec2).
        hist1 = _store_artifact(
            storage,
            factory_id=f1,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.0\nB002,200.0,4.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        s1 = builder.build_and_register(scope=scope1, artifact=hist1, contract=contract)
        rec1_id = s1.manifest.memberships[0].record_id
        rec2_id = s1.manifest.memberships[1].record_id

        # Register a confirmed V3 historical record in factory 2 with the same business key B001.
        hist2 = _store_artifact(
            storage,
            factory_id=f2,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        s2 = builder.build_and_register(scope=scope2, artifact=hist2, contract=contract)
        other_factory_rec_id = s2.manifest.memberships[0].record_id

        # Register active model and run initial valid prediction for B001 -> KNOWN_HISTORICAL(rec1).
        est = _CountingLinearEstimator(multiplier=0.1)
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=f1,
            contract=contract,
            estimator=est,
        )
        pred_art = _store_artifact(
            storage,
            factory_id=f1,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=f1,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        res_ok = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        assert res_ok.predictions[0].record_id == rec1_id
        assert est.predict_calls == 1

        # Register an UNVERIFIED identity in scope1 with the same B001 business key hash.
        bk_b001 = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("B001", data_type=DataType.STRING))],
        )
        unver_id = lin_reg.register_identity(
            scope=scope1,
            identity=RecordIdentity(
                scope=scope1,
                business_key_sha256=bk_b001,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.UNVERIFIED,
            ),
        )

        obs_path = lin_reg._prediction_observation_path(scope1, pred_art.metadata.revision_id)
        original_json = obs_path.read_text(encoding="utf-8")

        def _tamper_known_id(target_record_id: UUID) -> PredictionObservationBatch:
            payload = json.loads(original_json)
            payload["observations"][0]["known_record_id"] = str(target_record_id)
            obs_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return PredictionObservationBatch.model_validate(payload)

        # Cases: different confirmed record (same factory/scope, different BK), other factory,
        # nonexistent record ID, and unverified historical identity.
        for label, bad_id in (
            ("different_confirmed_same_factory_different_bk", rec2_id),
            ("other_factory_record", other_factory_rec_id),
            ("nonexistent_record", uuid4()),
            ("unverified_identity", unver_id.record_id),
        ):
            tampered_batch = _tamper_known_id(bad_id)
            with pytest.raises(ValueError, match="CACHED_OBSERVATION_HISTORICAL_REFERENCE_INVALID"):
                builder.verify_prediction_observations(
                    scope=scope1,
                    artifact=pred_art,
                    contract=contract,
                    context=pred_ctx,
                    batch=tampered_batch,
                )
            with pytest.raises(
                DataAccessDeniedError, match="CACHED_OBSERVATION_HISTORICAL_REFERENCE_INVALID"
            ):
                engine.predict(
                    context=pred_ctx,
                    artifact=pred_art,
                    contract=contract,
                    model=active.version.identity,
                )
            assert est.predict_calls == 1, f"Estimator must not execute for tampered case {label}"

        # Legacy historical fingerprint metadata on the referenced identity -> rejected.
        obs_path.write_text(original_json, encoding="utf-8")
        id_path = lin_reg._identity_path(scope1, rec1_id)
        id_backup = id_path.read_text(encoding="utf-8")
        id_payload = json.loads(id_backup)
        id_payload["business_key_fingerprint_version"] = FINGERPRINT_VERSION_V1
        id_payload["business_key_fingerprint_format"] = FingerprintFormat.LEGACY_V1.value
        id_path.write_text(json.dumps(id_payload, indent=2), encoding="utf-8")

        with pytest.raises(
            DataAccessDeniedError, match="CACHED_OBSERVATION_HISTORICAL_REFERENCE_INVALID"
        ):
            engine.predict(
                context=pred_ctx,
                artifact=pred_art,
                contract=contract,
                model=active.version.identity,
            )
        assert est.predict_calls == 1

        # Restore genuine V3 identity -> valid cached reference accepted again.
        id_path.write_text(id_backup, encoding="utf-8")
        res_restored = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        assert res_restored.predictions[0].record_id == rec1_id
        assert est.predict_calls == 2

    def test_malformed_custom_registry_match_response_fails_closed_before_scoring(
        self, tmp_path: Path
    ) -> None:
        f1, f2 = uuid4(), uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        contract = _make_contract()
        scope1 = _make_scope(factory_id=f1)
        scope2 = _make_scope(factory_id=f2)

        est = _CountingLinearEstimator(multiplier=0.1)
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=f1,
            contract=contract,
            estimator=est,
        )
        pred_art = _store_artifact(
            storage,
            factory_id=f1,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=f1,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )

        # Case 1: Registry returns confirmed V3 version with a DIFFERENT business_key_sha256.
        bk_wrong = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("B_WRONG", data_type=DataType.STRING))],
        )
        wrong_bk_identity = RecordIdentity(
            scope=scope1,
            business_key_sha256=bk_wrong,
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        wrong_bk_ver = RecordVersion(
            identity=wrong_bk_identity,
            content_sha256="c" * 64,
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            source_dataset_revision_id=uuid4(),
        )
        # Case 2: Registry returns confirmed V3 version from another factory/scope.
        wrong_scope_identity = RecordIdentity(
            scope=scope2,
            business_key_sha256=hash_canonical_v3_row(
                namespace="business_key",
                fields=[("batch_id", encode_canonical_v3_value("B001", data_type=DataType.STRING))],
            ),
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        wrong_scope_ver = RecordVersion(
            identity=wrong_scope_identity,
            content_sha256="d" * 64,
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            source_dataset_revision_id=uuid4(),
        )

        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        for idx, forced in enumerate((wrong_bk_ver, wrong_scope_ver)):
            bad_reg = _MalformedMatchRegistry(
                tmp_path / f"bad_reg_{idx}",
                dataset_registry=ds_reg,
                forced_version=forced,
            )
            builder = RecordMembershipBuilder(storage, bad_reg, dataset_registry=ds_reg)
            with pytest.raises(ValueError, match="MALFORMED_REGISTRY_MATCH"):
                builder.resolve_prediction_observations(
                    scope=scope1, artifact=pred_art, contract=contract, context=pred_ctx
                )
            engine = CorePredictionEngine(
                active_model_provider=provider,
                dataset_storage=storage,
                lineage_registry=bad_reg,
                dataset_registry=ds_reg,
            )
            with pytest.raises(DataAccessDeniedError, match="MALFORMED_REGISTRY_MATCH"):
                engine.predict(
                    context=pred_ctx,
                    artifact=pred_art,
                    contract=contract,
                    model=active.version.identity,
                )
            assert est.predict_calls == 0
            obs_dir = bad_reg._scope_dir(scope1) / "prediction_observations"
            assert not obs_dir.exists() or not list(obs_dir.glob("*.json"))

    def test_new_candidate_snapshot_preserved_during_cached_inference_after_history_evolves(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=_DeterministicLinearEstimator(multiplier=0.1),
        )
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB_LATER,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=pred_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )

        res1 = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        assert res1.predictions[0].record_id is None
        first_obs_id = res1.predictions[0].observation_id
        obs_path = lin_reg._prediction_observation_path(scope, pred_art.metadata.revision_id)
        obs_sha_before = sha256(obs_path.read_bytes()).hexdigest()

        # Later register B_LATER into historical lineage.
        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB_LATER,100.0,3.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        builder.build_and_register(scope=scope, artifact=hist_art, contract=contract)

        # Cached inference must preserve NEW_OBSERVATION_CANDIDATE snapshot (no auto re-resolution).
        res2 = engine.predict(
            context=pred_ctx, artifact=pred_art, contract=contract, model=active.version.identity
        )
        assert res2.predictions[0].record_id is None
        assert res2.predictions[0].observation_id == first_obs_id
        assert sha256(obs_path.read_bytes()).hexdigest() == obs_sha_before


# ---------------------------------------------------------------------------
# Group J — Authoritative DatasetRegistry & Standalone Mode (REM02-F03)
# ---------------------------------------------------------------------------


class TestAuthoritativeDatasetRegistryBoundary:
    """Enforce fail-closed DatasetRegistry checks and explicit non-persistent standalone mode."""

    def test_production_inference_and_persisted_observations_fail_without_dataset_registry(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        lin_no_ds = LocalRecordLineageRegistry(tmp_path / "lin_no_ds")
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        with pytest.raises(ValueError, match="DATASET_REGISTRY_REQUIRED"):
            CorePredictionEngine(
                active_model_provider=provider,
                dataset_storage=storage,
                lineage_registry=lin_no_ds,
            )

        builder_no_ds = RecordMembershipBuilder(storage, lin_no_ds)
        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=art.metadata.revision_id)

        with pytest.raises(ValueError, match="DATASET_REGISTRY_REQUIRED"):
            builder_no_ds.resolve_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx
            )

        standalone = builder_no_ds.resolve_prediction_observations_standalone(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        with pytest.raises(ValueError, match="DATASET_REGISTRY_REQUIRED"):
            builder_no_ds.verify_prediction_observations(
                scope=scope, artifact=art, contract=contract, context=ctx, batch=standalone
            )
        with pytest.raises(RegistryConflictError, match="DATASET_REGISTRY_REQUIRED"):
            lin_no_ds.register_prediction_observations(scope=scope, batch=standalone)
        assert not (lin_no_ds._scope_dir(scope) / "prediction_observations").exists()

    def test_unregistered_mismatched_wrong_factory_task_and_historical_revisions_rejected(
        self, tmp_path: Path
    ) -> None:
        f1, f2 = uuid4(), uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope1 = _make_scope(factory_id=f1)
        scope2 = _make_scope(factory_id=f2)

        est = _CountingLinearEstimator(multiplier=0.1)
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=f1,
            contract=contract,
            estimator=est,
        )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )

        # 1) Unregistered revision.
        unreg_art = _store_artifact(
            storage,
            factory_id=f1,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
        )
        unreg_ctx = _make_context(
            factory_id=f1,
            dataset_revision_id=unreg_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        with pytest.raises(RegistryNotFoundError):
            builder.resolve_prediction_observations(
                scope=scope1, artifact=unreg_art, contract=contract, context=unreg_ctx
            )
        with pytest.raises(DataAccessDeniedError, match="provenance check failed"):
            engine.predict(
                context=unreg_ctx,
                artifact=unreg_art,
                contract=contract,
                model=active.version.identity,
            )

        # 2) Valid registered prediction artifact.
        reg_art = _store_artifact(
            storage,
            factory_id=f1,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        reg_ctx = _make_context(
            factory_id=f1,
            dataset_revision_id=reg_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )

        # 3) Registered revision with mismatched ArtifactReference.
        bad_ref = ArtifactReference(
            factory_id=f1,
            format=ArtifactFormat.CSV,
            content_sha256="f" * 64,
            size_bytes=reg_art.reference.size_bytes,
        )
        mismatched_ref_art = DatasetArtifact(metadata=reg_art.metadata, reference=bad_ref)
        with pytest.raises(ValueError, match="ARTIFACT_REFERENCE_MISMATCH"):
            builder.resolve_prediction_observations(
                scope=scope1, artifact=mismatched_ref_art, contract=contract, context=reg_ctx
            )
        with pytest.raises(DataAccessDeniedError, match="reference does not match"):
            engine.predict(
                context=reg_ctx,
                artifact=mismatched_ref_art,
                contract=contract,
                model=active.version.identity,
            )

        # 4) Wrong factory.
        wrong_factory_ctx = _make_context(
            factory_id=f2,
            dataset_revision_id=reg_art.metadata.revision_id,
            model_version_id=active.version.model_version_id,
        )
        with pytest.raises(ValueError, match="factory_id"):
            builder.resolve_prediction_observations(
                scope=scope2, artifact=reg_art, contract=contract, context=wrong_factory_ctx
            )

        # 5) Wrong task metadata against authoritative IndustrialTaskContract.
        wrong_task = IndustrialTaskContract(
            task_id="wrong_task_id",
            version="1.0.0",
            display_name="Wrong Task",
            description="Mismatched task contract",
            module=PlatformModule.WASTE_MANAGEMENT,
            task_type=TaskType.REGRESSION,
            dataset_contract=contract,
        )
        with pytest.raises(ValueError, match="TASK_ID_MISMATCH"):
            builder.resolve_prediction_observations(
                scope=scope1,
                artifact=reg_art,
                contract=contract,
                context=reg_ctx,
                task_contract=wrong_task,
            )

        # 6) Wrong contract version metadata.
        wrong_ver_meta = reg_art.metadata.model_copy(update={"contract_version": "9.9.9"})
        wrong_ver_art = DatasetArtifact(metadata=wrong_ver_meta, reference=reg_art.reference)
        with pytest.raises(ValueError, match="contract_version"):
            builder.resolve_prediction_observations(
                scope=scope1, artifact=wrong_ver_art, contract=contract, context=reg_ctx
            )

        assert est.predict_calls == 0

        # 7) Valid registered prediction artifact succeeds cleanly.
        res = engine.predict(
            context=reg_ctx, artifact=reg_art, contract=contract, model=active.version.identity
        )
        assert res.successful_count == 1
        assert est.predict_calls == 1

    def test_explicit_standalone_mode_never_persists_or_reuses_trusted_observations(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_no_ds = LocalRecordLineageRegistry(tmp_path / "lin_no_ds")
        lin_with_ds = LocalRecordLineageRegistry(tmp_path / "lin_with_ds", dataset_registry=ds_reg)
        builder_standalone = RecordMembershipBuilder(storage, lin_no_ds)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        ctx = _make_context(factory_id=factory_id, dataset_revision_id=art.metadata.revision_id)

        batch = builder_standalone.resolve_prediction_observations_standalone(
            scope=scope, artifact=art, contract=contract, context=ctx
        )
        assert len(batch.observations) == 1
        assert batch.observations[0].has_verified_deterministic_observation_id
        assert not (lin_no_ds._scope_dir(scope) / "prediction_observations").exists()
        assert not (lin_no_ds._scope_dir(scope) / "identities").exists()

        # Standalone batch cannot establish trusted persisted provenance in registry.
        with pytest.raises(RegistryConflictError, match="UNVERIFIED_OBSERVATION_REGISTRATION"):
            lin_with_ds.register_prediction_observations(scope=scope, batch=batch)
        assert not (lin_with_ds._scope_dir(scope) / "prediction_observations").exists()


# ---------------------------------------------------------------------------
# Group K — Direct Registry Observation Boundary & Legacy Reads (REM02-F04)
# ---------------------------------------------------------------------------


class TestDirectRegistryObservationBoundary:
    """Reject unverified/fabricated direct registrations while preserving legacy read access."""

    def test_direct_registration_rejects_arbitrary_id_bad_version_fake_ref_and_unverified_batch(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        # Seed one confirmed historical record for B_OTHER so we can test wrong-key fabrication.
        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB_OTHER,100.0,2.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        s_hist = builder.build_and_register(scope=scope, artifact=hist_art, contract=contract)
        other_rec_id = s_hist.manifest.memberships[0].record_id
        inv_before = lin_reg.inspect_scope_inventory(scope=scope)

        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        rev_id = pred_art.metadata.revision_id
        bk_b001 = hash_canonical_v3_row(
            namespace="business_key",
            fields=[("batch_id", encode_canonical_v3_value("B001", data_type=DataType.STRING))],
        )

        # 1) Arbitrary random observation_id.
        arbitrary_id_batch = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=rev_id,
            observations=(
                PredictionObservation(
                    observation_id=uuid4(),
                    scope=scope,
                    prediction_dataset_revision_id=rev_id,
                    row_position=0,
                    business_key_sha256=bk_b001,
                    prediction_input_sha256="a" * 64,
                    prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                    resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
                ),
            ),
        )
        with pytest.raises(RegistryConflictError, match="NON_DETERMINISTIC_OBSERVATION_ID"):
            lin_reg.register_prediction_observations(scope=scope, batch=arbitrary_id_batch)

        # 2) Missing or unsupported fingerprint version.
        for bad_ver in (None, FINGERPRINT_VERSION_V2):
            bad_ver_batch = PredictionObservationBatch(
                scope=scope,
                prediction_dataset_revision_id=rev_id,
                observations=(
                    PredictionObservation(
                        scope=scope,
                        prediction_dataset_revision_id=rev_id,
                        row_position=0,
                        business_key_sha256=bk_b001,
                        prediction_input_sha256="a" * 64,
                        prediction_fingerprint_version=bad_ver,
                        resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
                    ),
                ),
            )
            with pytest.raises(
                RegistryConflictError, match="UNSUPPORTED_OBSERVATION_FINGERPRINT_VERSION"
            ):
                lin_reg.register_prediction_observations(scope=scope, batch=bad_ver_batch)

        # 3) Fabricated historical reference (nonexistent ID and wrong-key existing ID).
        for fake_rec_id in (uuid4(), other_rec_id):
            fake_ref_batch = PredictionObservationBatch(
                scope=scope,
                prediction_dataset_revision_id=rev_id,
                observations=(
                    PredictionObservation(
                        scope=scope,
                        prediction_dataset_revision_id=rev_id,
                        row_position=0,
                        business_key_sha256=bk_b001,
                        prediction_input_sha256="a" * 64,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.KNOWN_HISTORICAL,
                        known_record_id=fake_rec_id,
                    ),
                ),
            )
            with pytest.raises(RegistryConflictError, match="HISTORICAL_REFERENCE_INVALID"):
                lin_reg.register_prediction_observations(scope=scope, batch=fake_ref_batch)

        # 4) Valid-looking V3 deterministic batch without verified artifact provenance token.
        fabricated_v3_batch = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=rev_id,
            observations=(
                PredictionObservation(
                    scope=scope,
                    prediction_dataset_revision_id=rev_id,
                    row_position=0,
                    business_key_sha256=bk_b001,
                    prediction_input_sha256="a" * 64,
                    prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                    resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
                ),
            ),
        )
        with pytest.raises(RegistryConflictError, match="UNVERIFIED_OBSERVATION_REGISTRATION"):
            lin_reg.register_prediction_observations(scope=scope, batch=fabricated_v3_batch)

        with pytest.raises(TypeError, match="cannot be instantiated directly"):
            VerifiedObservationRegistration(
                _token=object(),
                scope=scope,
                artifact=pred_art,
                batch=fabricated_v3_batch,
                artifact_content_sha256=pred_art.reference.content_sha256,
            )

        # Rejected attempts leave observation & historical files completely unchanged.
        obs_dir = lin_reg._scope_dir(scope) / "prediction_observations"
        assert not obs_dir.exists() or not list(obs_dir.glob("*.json"))
        inv_after = lin_reg.inspect_scope_inventory(scope=scope)
        assert inv_after.identity_count == inv_before.identity_count
        assert inv_after.version_count == inv_before.version_count

    def test_legacy_observations_readable_but_rejected_for_verified_v3_reuse_and_retry(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        model_reg = _make_rem02_model_registry(
            root_dir=tmp_path / "model_reg", model_storage=model_storage
        )
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        est = _CountingLinearEstimator(multiplier=0.1)
        active = _register_active_model(
            model_storage=model_storage,
            model_registry=model_reg,
            factory_id=factory_id,
            contract=contract,
            estimator=est,
        )
        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        rev_id = pred_art.metadata.revision_id
        pred_ctx = _make_context(
            factory_id=factory_id,
            dataset_revision_id=rev_id,
            model_version_id=active.version.model_version_id,
        )

        # Seed legacy persisted observation with random UUIDv4 and no V3 fingerprint version.
        legacy_uuid = uuid4()
        legacy_batch = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=rev_id,
            observations=(
                PredictionObservation(
                    observation_id=legacy_uuid,
                    scope=scope,
                    prediction_dataset_revision_id=rev_id,
                    row_position=0,
                    business_key_sha256="a" * 64,
                    prediction_input_sha256="b" * 64,
                    prediction_fingerprint_version=None,
                    resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
                ),
            ),
        )
        obs_path = lin_reg._prediction_observation_path(scope, rev_id)
        obs_path.parent.mkdir(parents=True, exist_ok=True)
        obs_path.write_text(legacy_batch.model_dump_json(indent=2), encoding="utf-8")
        legacy_file_sha = sha256(obs_path.read_bytes()).hexdigest()

        # Legacy batch remains readable with its original UUIDv4 intact (no silent migration).
        loaded = lin_reg.get_prediction_observations(scope=scope, dataset_revision_id=rev_id)
        assert loaded.observations[0].observation_id == legacy_uuid
        assert loaded.observations[0].prediction_fingerprint_version is None

        # Cannot be reused as verified V3 in verify, retry registration, or prediction engine.
        with pytest.raises(ValueError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            builder.verify_prediction_observations(
                scope=scope, artifact=pred_art, contract=contract, context=pred_ctx, batch=loaded
            )
        with pytest.raises(RegistryConflictError, match="EXISTING_OBSERVATION_BATCH_INVALID"):
            builder.resolve_prediction_observations(
                scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
            )
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        engine = CorePredictionEngine(
            active_model_provider=provider,
            dataset_storage=storage,
            lineage_registry=lin_reg,
            dataset_registry=ds_reg,
        )
        with pytest.raises(DataAccessDeniedError, match="CACHED_OBSERVATION_PROVENANCE_MISMATCH"):
            engine.predict(
                context=pred_ctx,
                artifact=pred_art,
                contract=contract,
                model=active.version.identity,
            )
        assert est.predict_calls == 0
        assert sha256(obs_path.read_bytes()).hexdigest() == legacy_file_sha

    def test_valid_verified_registration_exact_retry_and_tampered_existing_batch_rejection(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin_reg, dataset_registry=ds_reg)
        contract = _make_contract()
        scope = _make_scope(factory_id=factory_id)

        hist_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.0\n",
            columns=HIST_COLS,
            state=DatasetState.CLEANED,
            dataset_registry=ds_reg,
        )
        builder.build_and_register(scope=scope, artifact=hist_art, contract=contract)

        pred_art = _store_artifact(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty\nB001,100.0\n",
            columns=PRED_COLS,
            dataset_registry=ds_reg,
        )
        pred_ctx = _make_context(
            factory_id=factory_id, dataset_revision_id=pred_art.metadata.revision_id
        )

        first = builder.resolve_prediction_observations(
            scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
        )
        second = builder.resolve_prediction_observations(
            scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
        )
        assert second == first

        # Tamper existing persisted known_record_id on disk -> retry rejects instead of returning.
        obs_path = lin_reg._prediction_observation_path(scope, pred_art.metadata.revision_id)
        payload = json.loads(obs_path.read_text(encoding="utf-8"))
        payload["observations"][0]["known_record_id"] = str(uuid4())
        obs_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        with pytest.raises(RegistryConflictError, match="EXISTING_OBSERVATION_BATCH_INVALID"):
            builder.resolve_prediction_observations(
                scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
            )
