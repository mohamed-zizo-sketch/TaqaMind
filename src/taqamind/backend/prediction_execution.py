"""Scoped preparation and genuine prediction using the Core prediction engine."""

from __future__ import annotations

import base64
import hashlib
import json
import zlib
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field

from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.backend.contracts import Contract, Digest, UTCDateTime
from taqamind.backend.ml_preparation import LineageSnapshot
from taqamind.backend.model_evidence import ModelEvidence
from taqamind.backend.scientific_custody import MAX_CUSTODY_BYTES, read_bounded
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import DatasetArtifact, DatasetMetadata
from taqamind.core.interfaces.data_access import validate_active_model_access
from taqamind.core.interfaces.lineage import (
    PredictionIdentityStatus,
    PredictionObservationBatch,
    RecordScope,
)
from taqamind.core.interfaces.model_registry import ModelStatus
from taqamind.core.interfaces.prediction import PredictionStatus
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.lineage.membership_builder import RecordMembershipBuilder
from taqamind.core.lineage.record_lineage import LocalRecordLineageRegistry
from taqamind.core.prediction.prediction_engine import CorePredictionEngine
from taqamind.core.workflow import MappingApproval
from taqamind.domains.food_beverage import FoodBeveragePipeline, FoodBeverageStorageConfig
from taqamind.integration import PredictionIssuance


class PredictionInput(Contract):
    reference: UUID
    factory_id: UUID
    source_revision_id: UUID
    execution_id: UUID
    scope_time: UTCDateTime
    model_id: UUID
    mapping: MappingApproval
    model_evidence: str
    engineered_sha256: Digest | None = None
    observation_proof: str | None = None


class PreparedPrediction(Contract):
    reference: UUID
    source_revision_id: UUID
    engineered_sha256: Digest
    schema_fingerprint: Digest
    row_count: int
    feature_names: tuple[str, ...]
    observation_proof: str


class CommittedPredictionRow(Contract):
    observation_id: UUID
    record_id: UUID | None
    row_position: int = Field(ge=0)
    prediction_status: Literal["issued", "abstained"]
    predicted_value: Decimal | None


class PredictionOutput(Contract):
    reference: UUID
    source_revision_id: UUID
    model_id: UUID
    receipt_sha256: Digest
    payload_sha256: Digest
    rows: tuple[CommittedPredictionRow, ...] = Field(min_length=1, max_length=100)


class _VerifiedActiveSnapshot:
    """Serve only the Core model entry pinned by the signed active DB binding."""

    def __init__(self, evidence: ModelEvidence, model: bytes):
        version = evidence.entry.version
        if hashlib.sha256(model).hexdigest() != version.artifact.content_sha256:
            raise ValueError("The model snapshot hash did not match the authorized evidence")
        self._entry = evidence.entry.model_copy(update={"status": ModelStatus.ACTIVE})
        self._model = model

    def get_active(self, *, scope):
        if scope == self._entry.version.scope:
            return self._entry
        return None

    @contextmanager
    def open_bundle(self, *, context, entry, contract):
        if entry != self._entry:
            raise ValueError("The requested model is outside the verified active snapshot")
        validate_active_model_access(context=context, entry=entry, contract=contract)
        with BytesIO(self._model) as stream:
            yield stream


class _LinkedDatasetMetadata:
    def __init__(self, registry, training_artifact):
        self._registry = registry
        self._training = training_artifact

    def get(self, *, factory_id, dataset_revision_id):
        metadata = self._training.metadata
        if (factory_id, dataset_revision_id) == (metadata.factory_id, metadata.revision_id):
            return self._training
        return self._registry.get(factory_id=factory_id, dataset_revision_id=dataset_revision_id)

    def __getattr__(self, name):
        return getattr(self._registry, name)


def _prepare(directory, request, evidence):
    pipeline = FoodBeveragePipeline(FoodBeverageStorageConfig(root_dir=directory / "platform"))
    contract = evidence.contract
    identity = evidence.entry.version.identity
    generated, original, _ = pipeline._raw_request(
        csv_path=directory / "dataset.csv",
        factory_id=request.factory_id,
        contract=contract,
        purpose=DatasetPurpose.PREDICTION,
        explicit_source_units=request.mapping.source_units,
        model_version_id=identity.model_version_id,
    )
    context = generated.model_copy(
        update={
            "dataset_revision_id": request.source_revision_id,
            "execution_id": request.execution_id,
            "created_at": request.scope_time,
        }
    )
    raw = DatasetArtifact(
        reference=original.reference,
        metadata=DatasetMetadata.create_raw(context, original.reference.content_sha256),
    )
    prepared, _ = pipeline._services.workflow().prepare_dataset(
        context=context, raw_artifact=raw, contract=contract, mapping=request.mapping
    )
    fingerprint = build_preparation_descriptor(pipeline._services).canonical_sha256
    if (
        evidence.entry.version.preparation_semantic_sha256 != fingerprint
        or not 1 <= prepared.metadata.row_count <= 100
    ):
        raise ValueError("Unsupported approved prediction data or preparation identity")
    return pipeline, context, prepared, fingerprint


def _write(directory: Path, reference: UUID, summary: Contract) -> None:
    (directory / "outcome.json").write_text(summary.model_dump_json(), encoding="utf-8")
    (directory / "staged-reference.json").write_text(
        json.dumps({"reference": str(reference)}), encoding="utf-8"
    )


def _record_scope(context):
    return RecordScope(
        factory_id=context.factory_id,
        domain=context.domain,
        process=context.process,
        dataset_id=context.dataset_id,
        identity_namespace="production_record",
    )


def _restore_history(directory, services, evidence):
    metadata = _LinkedDatasetMetadata(services.dataset_registry, evidence.training_artifact)
    lineage = LocalRecordLineageRegistry(directory / "known-lineage", dataset_registry=metadata)
    LineageSnapshot.decode(evidence.training_lineage).restore_into(
        lineage, evidence.training_artifact
    )
    return metadata, lineage


def prediction_identities(batch: PredictionObservationBatch) -> list[list[int | str | None]]:
    identities: list[list[int | str | None]] = []
    seen = set()
    for i, obs in enumerate(batch.observations):
        historical = obs.known_record_id is not None
        required = (
            PredictionIdentityStatus.KNOWN_HISTORICAL
            if historical else PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE
        )
        if (
            obs.resolution_status != required or obs.row_position != i
            or obs.observation_id != obs.expected_deterministic_observation_id
            or not obs.business_key_sha256 or obs.business_key_sha256 in seen
        ):
            raise ValueError("Unresolved or duplicate batch identity")
        seen.add(obs.business_key_sha256)
        identities.append(
            [i, str(obs.observation_id), str(obs.known_record_id) if historical else None]
        )
    if not identities:
        raise ValueError("No prediction observations")
    return identities


def encode_observations(batch: PredictionObservationBatch) -> str:
    raw = batch.model_dump_json().encode()
    if len(raw) > 160_000:
        raise ValueError("Observation provenance exceeds its local bound")
    payload = base64.b64encode(zlib.compress(raw)).decode("ascii")
    if len(payload) > 20_000:
        raise ValueError("Observation provenance exceeds its canonical transport limit")
    return payload


def decode_observations(encoded: object) -> PredictionObservationBatch:
    if not isinstance(encoded, str) or len(encoded) > 20_000:
        raise ValueError("No admitted observation provenance")
    try:
        decoder = zlib.decompressobj()
        data = decoder.decompress(base64.b64decode(encoded, validate=True), 160_001)
    except (ValueError, zlib.error) as exc:
        raise ValueError("Invalid admitted observation provenance") from exc
    if not decoder.eof or decoder.unused_data or len(data) > 160_000:
        raise ValueError("Invalid admitted observation provenance extent")
    return PredictionObservationBatch.model_validate_json(data)


def prepare_prediction(directory: Path) -> None:
    request = PredictionInput.model_validate_json((directory / "input.json").read_bytes())
    evidence = ModelEvidence.decode(request.model_evidence)
    pipeline, context, prepared, _ = _prepare(directory, request, evidence)
    services = pipeline._services
    metadata, lineage = _restore_history(directory, services, evidence)
    membership = RecordMembershipBuilder(
        services.dataset_storage,
        lineage,
        dataset_registry=metadata,
        resource_policy=services.internal_csv_policy,
    )
    observations = membership.resolve_prediction_observations(
        scope=_record_scope(context),
        artifact=prepared,
        contract=evidence.contract,
        context=context,
    )
    prediction_identities(observations)
    with pipeline.dataset_storage.open_verified(
        factory_id=request.factory_id, reference=prepared.reference
    ) as stream:
        (directory / "engineered.csv").write_bytes(stream.read())
    result = PreparedPrediction(
        reference=request.reference,
        source_revision_id=request.source_revision_id,
        engineered_sha256=prepared.reference.content_sha256,
        schema_fingerprint=prepared.metadata.schema_fingerprint,
        row_count=prepared.metadata.row_count,
        feature_names=evidence.entry.version.feature_specification.feature_names,
        observation_proof=encode_observations(observations),
    )
    _write(directory, request.reference, result)


def run_prediction(directory: Path) -> None:
    request = PredictionInput.model_validate_json((directory / "input.json").read_bytes())
    evidence = ModelEvidence.decode(request.model_evidence)
    pipeline, context, prepared, fingerprint = _prepare(directory, request, evidence)
    stored = read_bounded(directory / "engineered.csv", MAX_CUSTODY_BYTES)
    if (
        prepared.reference.content_sha256 != request.engineered_sha256
        or hashlib.sha256(stored).hexdigest() != request.engineered_sha256
    ):
        raise ValueError("Engineered bytes differ from the admitted immutable input")
    provider = _VerifiedActiveSnapshot(
        evidence, read_bounded(directory / "model.bin", MAX_CUSTODY_BYTES)
    )
    services = pipeline._services
    metadata, lineage = _restore_history(directory, services, evidence)
    predictor = CorePredictionEngine(
        active_model_provider=provider,
        dataset_storage=services.dataset_storage,
        lineage_registry=lineage,
        dataset_registry=metadata,
        resource_policy=services.internal_csv_policy,
    )
    batch = predictor.predict(
        context=context,
        artifact=prepared,
        contract=evidence.contract,
        model=evidence.entry.version.identity,
        preparation_semantic_sha256=fingerprint,
    )
    observations = lineage.get_prediction_observations(
        scope=_record_scope(context), dataset_revision_id=prepared.metadata.revision_id
    )
    expected = decode_observations(request.observation_proof)
    prediction_identities(expected)
    for row, obs in zip(batch.predictions, expected.observations, strict=True):
        if (row.row_position, row.observation_id, row.record_id) != (
            obs.row_position, obs.observation_id, obs.known_record_id
        ):
            raise ValueError("Prediction result differs from admitted identity")
    if observations != expected:
        raise ValueError("Actual Core observations differ from the admitted provenance")
    issue = PredictionIssuance.capture(
        IssuedPrediction(batch, "authorized_waste"),
        issuer_id="backend-local-bakery",
        issued_at=batch.timing.finished_at + timedelta(microseconds=1),
        synthetic_reference=evidence.profile=="synthetic_bakery_initial",
    )
    _, receipt = issue.resolve()
    content = batch.model_dump_json(warnings="error").encode()
    if hashlib.sha256(content).hexdigest() != receipt.payload_sha256:
        raise ValueError("Prediction issuance payload changed")
    (directory / "evidence.json").write_bytes(content)
    (directory / "observations.json").write_text(
        observations.model_dump_json(warnings="error"), encoding="utf-8"
    )
    rows = tuple(
        CommittedPredictionRow(
            observation_id=row.observation_id,
            record_id=row.record_id,
            row_position=row.row_position,
            prediction_status=(
                "issued" if row.status is PredictionStatus.SUCCEEDED else "abstained"
            ),
            predicted_value=(
                None
                if row.predicted_value is None
                else Decimal(str(row.predicted_value)).quantize(Decimal("0.000001"))
            ),
        )
        for row in batch.predictions
    )
    result = PredictionOutput(
        reference=request.reference,
        source_revision_id=request.source_revision_id,
        model_id=request.model_id,
        receipt_sha256=receipt.receipt_sha256,
        payload_sha256=receipt.payload_sha256,
        rows=rows,
    )
    _write(directory, request.reference, result)


def main() -> None:
    run_prediction(Path.cwd())
