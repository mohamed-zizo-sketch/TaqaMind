"""Isolated Bakery training preparation and execution on the existing Core services."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import base64
import hashlib
import json
import zlib
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from taqamind.backend.contracts import Contract, Digest, UTCDateTime
from taqamind.backend.model_evidence import ModelEvidence
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import DatasetArtifact, DatasetMetadata, EvaluationDecision
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset_registry import DatasetMembershipManifest
from taqamind.core.interfaces.lineage import RecordVersion
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.interfaces.splitting import SplitConfiguration, SplitManifest, SplitStrategy
from taqamind.core.interfaces.training import TrainingConfiguration
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.workflow import MappingApproval, _identity
from taqamind.domains.food_beverage import (
    FoodBeveragePipeline,
    FoodBeverageStorageConfig,
    make_synthetic_target_confirmation,
)
from taqamind.domains.food_beverage.pipeline import (
    PreparedDatasetBundle,
    default_training_configuration,
)
from taqamind.domains.food_beverage.processes.bakery import TASK_ID


class PreparationInput(Contract):
    synthetic: bool
    reference: UUID
    organization_id: UUID
    factory_id: UUID
    source_revision_id: UUID
    execution_id: UUID
    confirmed_at: UTCDateTime
    mapping: MappingApproval


MAX_LINEAGE_BYTES = 256 * 1024
MAX_ENCODED_LINEAGE = 48 * 1024


class LineageSnapshot(Contract):
    manifest: DatasetMembershipManifest
    versions: tuple[dict, ...]

    @classmethod
    def capture(cls, pipeline, manifest: DatasetMembershipManifest):
        versions = tuple(
            pipeline.lineage_registry.get_version(
                scope=manifest.scope, record_version_id=row.record_version_id
            ).model_dump(mode="json", exclude={"identity": {"scope"}})
            for row in manifest.memberships
        )
        return cls(manifest=manifest, versions=versions)

    def encode(self) -> str:
        raw = self.model_dump_json().encode()
        if len(raw) > MAX_LINEAGE_BYTES:
            raise ValueError("Dataset exceeds the local admitted lineage envelope")
        packed = base64.b64encode(zlib.compress(raw)).decode("ascii")
        if len(packed) > MAX_ENCODED_LINEAGE:
            raise ValueError("Encoded lineage exceeds the durable request allowance")
        return packed

    @classmethod
    def decode(cls, packed: object) -> LineageSnapshot:
        if not isinstance(packed, str) or len(packed) > MAX_ENCODED_LINEAGE:
            raise ValueError("Invalid admitted lineage")
        try:
            decoder = zlib.decompressobj()
            raw = decoder.decompress(base64.b64decode(packed, validate=True), MAX_LINEAGE_BYTES + 1)
        except (ValueError, zlib.error) as exc:
            raise ValueError("Invalid admitted lineage encoding") from exc
        if len(raw) > MAX_LINEAGE_BYTES or not decoder.eof or decoder.unused_data:
            raise ValueError("Invalid admitted lineage extent")
        return cls.model_validate_json(raw)

    def restore(self, pipeline, engineered: DatasetArtifact) -> None:
        self.restore_into(pipeline.lineage_registry, engineered)

    def restore_into(self, registry, engineered: DatasetArtifact) -> None:
        self.manifest.validate_artifact(engineered)
        versions = tuple(
            RecordVersion.model_validate(
                row | {"identity": row["identity"] | {"scope": self.manifest.scope}}
            )
            for row in self.versions
        )
        assert len({record.record_version_id for record in versions}) == len(versions)
        if {version.record_version_id for version in versions} != {
            row.record_version_id for row in self.manifest.memberships
        }:
            raise ValueError("Approved record versions do not cover the split dataset")
        registry.register_batch(
            scope=self.manifest.scope,
            identities=tuple(version.identity for version in versions),
            versions=versions,
            manifest=self.manifest,
        )


class PreparationOutput(Contract):
    reference: UUID
    source_revision_id: UUID
    contract_sha256: Digest
    preparation_sha256: Digest
    engineered_sha256: Digest
    schema_fingerprint: Digest
    row_count: int
    features: tuple[str, ...]
    train_rows: int
    validation_rows: int
    test_rows: int
    mapping: MappingApproval
    candidate_config: TrainingConfiguration
    lineage_snapshot: LineageSnapshot


class TrainingInput(Contract):
    synthetic: bool
    reference: UUID
    factory_id: UUID
    training_run_id: UUID
    contract_sha256: Digest
    preparation_sha256: Digest
    engineered_sha256: Digest
    mapping: MappingApproval
    candidate_config: TrainingConfiguration
    lineage_snapshot: LineageSnapshot


class TrainingOutput(Contract):
    reference: UUID
    training_run_id: UUID
    contract_sha256: Digest
    implementation_sha256: Digest
    preparation_sha256: Digest
    artifact_sha256: Digest
    primary_mae: Decimal
    model_evidence: str


def _pipeline(directory: Path) -> FoodBeveragePipeline:
    return FoodBeveragePipeline(
        storage_config=FoodBeverageStorageConfig(root_dir=directory / "platform")
    )


def _prepare(pipeline, directory, factory, mapping, context, synthetic, approved_lineage=None):
    confirmation = make_synthetic_target_confirmation().model_copy(
        update={"confirmed_at": context.created_at}
    ) if synthetic else bp.customer_confirmation(mapping,context.created_at)
    contract = pipeline.get_contract("bakery", confirmation)
    _, raw, _ = pipeline._raw_request(
        csv_path=directory / "dataset.csv",
        factory_id=factory,
        contract=contract,
        purpose=DatasetPurpose.TRAINING,
        explicit_source_units=mapping.source_units,
    )
    raw = DatasetArtifact(
        metadata=DatasetMetadata.create_raw(context, raw.reference.content_sha256),
        reference=raw.reference,
    )
    engineered, lineage = pipeline._services.workflow().prepare_dataset(
        context=context,
        raw_artifact=raw,
        contract=contract,
        mapping=mapping,
        register_lineage=approved_lineage is None,
    )
    if approved_lineage is not None:
        approved_lineage.restore(pipeline, engineered)
    readiness = pipeline._services.readiness_checker.assess(
        context=context, artifact=engineered, contract=contract
    )
    readiness.require_split_eligibility()
    ingested = pipeline.dataset_registry.get(
        factory_id=factory, dataset_revision_id=_identity(context, "ingested")
    )
    profiling = pipeline._services.profiler.profile(
        context=context, artifact=ingested, contract=contract
    )
    return PreparedDatasetBundle(
        context, contract, engineered, profiling, lineage, raw, mapping
    ), readiness


def _marker(directory: Path, reference: UUID) -> None:
    (directory / "staged-reference.json").write_text(
        json.dumps({"reference": str(reference)}), encoding="utf-8"
    )


def prepare_training(directory: Path) -> None:
    request = PreparationInput.model_validate_json((directory / "input.json").read_bytes())
    pipeline = _pipeline(directory)
    confirmation = make_synthetic_target_confirmation().model_copy(
        update={"confirmed_at": request.confirmed_at}
    ) if request.synthetic else bp.customer_confirmation(request.mapping,request.confirmed_at)
    contract = pipeline.get_contract("bakery", confirmation)
    domain = pipeline.domain_registry.get_domain("food_beverage", contract.version)
    task = domain.get_task(contract.process, TASK_ID)
    context = PipelineContext.from_task(
        factory_id=request.factory_id,
        dataset_revision_id=request.source_revision_id,
        task=task,
        purpose=DatasetPurpose.TRAINING,
    ).model_copy(update={"execution_id": request.execution_id, "created_at": request.confirmed_at})
    prepared, readiness = _prepare(
        pipeline, directory, request.factory_id, request.mapping, context, request.synthetic
    )
    split = pipeline._services.splitter.split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=42,
            justification="Approved Bakery synthetic temporal holdout" if request.synthetic else "Chronological holdout for local Bakery batch evaluation",
        ),
    )
    leakage = pipeline._services.leakage_validator.validate(readiness=readiness, manifest=split)
    leakage.require_training_eligibility()
    spec = default_training_configuration()
    config = spec.model_copy(update={"candidates": spec.candidates[:2]})
    artifact = prepared.engineered_artifact
    if prepared.lineage is None:
        raise ValueError("No authoritative lineage membership")
    lineage = LineageSnapshot.capture(pipeline, prepared.lineage.manifest)
    lineage.encode()
    with pipeline.dataset_storage.open_verified(
        factory_id=request.factory_id, reference=artifact.reference
    ) as stream:
        (directory / "engineered.csv").write_bytes(stream.read())
    (directory / "split.json").write_text(split.model_dump_json(), encoding="utf-8")
    (directory / "leakage.json").write_text(leakage.model_dump_json(), encoding="utf-8")
    outcome = PreparationOutput(
        reference=request.reference,
        source_revision_id=request.source_revision_id,
        contract_sha256=calculate_contract_fingerprint(contract),
        preparation_sha256=build_preparation_descriptor(pipeline._services).canonical_sha256,
        engineered_sha256=artifact.reference.content_sha256,
        schema_fingerprint=artifact.metadata.schema_fingerprint,
        row_count=artifact.metadata.row_count,
        features=contract.predictor_names,
        train_rows=split.train.row_count,
        validation_rows=split.validation.row_count,
        test_rows=split.test.row_count,
        mapping=request.mapping,
        candidate_config=config,
        lineage_snapshot=lineage,
    )
    (directory / "outcome.json").write_text(outcome.model_dump_json(), encoding="utf-8")
    _marker(directory, request.reference)


def train(directory: Path) -> None:
    request = TrainingInput.model_validate_json((directory / "input.json").read_bytes())
    split = SplitManifest.model_validate_json((directory / "split.json").read_bytes())
    pipeline = _pipeline(directory)
    prepared, readiness = _prepare(
        pipeline,
        directory,
        request.factory_id,
        request.mapping,
        split.context,request.synthetic,
        request.lineage_snapshot,
    )
    fingerprint = build_preparation_descriptor(pipeline._services).canonical_sha256
    if (
        calculate_contract_fingerprint(prepared.contract) != request.contract_sha256
        or fingerprint != request.preparation_sha256
        or prepared.engineered_artifact.reference.content_sha256 != request.engineered_sha256
        or hashlib.sha256((directory / "engineered.csv").read_bytes()).hexdigest()
        != request.engineered_sha256
    ):
        raise ValueError("Training preparation differs from the admitted scope")
    split.validate_readiness(readiness)
    verified = pipeline._services.leakage_validator.validate(readiness=readiness, manifest=split)
    verified.require_training_eligibility()
    trained = pipeline.train_prepared(
        prepared,
        split_config=split.configuration,
        training_config=request.candidate_config,
        auto_activate_if_accepted=False,
    )
    if trained.evaluation.decision != EvaluationDecision.ACCEPTED:
        raise ValueError("Model failed the qualified acceptance policy")
    actual = trained.split_manifest
    for expected, observed in zip(
        (split.train, split.validation, split.test),
        (actual.train, actual.validation, actual.test),
        strict=True,
    ):
        if expected.record_ids != observed.record_ids:
            raise ValueError("Trained split differs from the authorized partition membership")
    version = trained.registry_entry.version
    with pipeline.model_storage.open_verified(
        factory_id=request.factory_id, reference=version.artifact
    ) as stream:
        (directory / "evidence.bin").write_bytes(stream.read())
    evidence = ModelEvidence(
        profile="synthetic_bakery_initial" if request.synthetic else "confirmed_bakery_local_v1",
        contract=prepared.contract,
        entry=trained.registry_entry,
        evaluation=trained.evaluation,
        training_artifact=prepared.engineered_artifact,
        training_lineage=request.lineage_snapshot.encode(),
        sha256=hashlib.sha256(ModelEvidence.evaluation_bytes(trained.evaluation)).hexdigest(),
    )
    outcome = TrainingOutput(
        reference=request.reference,
        training_run_id=request.training_run_id,
        contract_sha256=version.contract_sha256,
        implementation_sha256=version.implementation_sha256,
        preparation_sha256=version.preparation_semantic_sha256,
        artifact_sha256=version.artifact.content_sha256,
        model_evidence=evidence.encode(),
        primary_mae=Decimal(str(trained.evaluation.selected_mae)).quantize(Decimal("0.000001")),
    )
    (directory / "outcome.json").write_text(outcome.model_dump_json(), encoding="utf-8")
    _marker(directory, request.reference)


def main() -> None:
    train(Path.cwd())
