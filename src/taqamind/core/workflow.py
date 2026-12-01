"""Shared workflow commands over the existing local Core authorities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import partial
from json import dumps
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.contracts.dataset import DatasetContract, DatasetPurpose
from taqamind.core.interfaces.candidates import TrainingRunResult
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset import DatasetArtifact, DatasetState
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import (
    AcceptancePolicy,
    FinalEvaluationResult,
    FrozenModelSelection,
)
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.model_registry import (
    ModelFeatureSpecification,
    ModelRegistryEntry,
    ModelScope,
    ModelTransitionRequest,
    ModelVersion,
    PredictionModelIdentity,
)
from taqamind.core.interfaces.prediction import PredictionBatchResult
from taqamind.core.interfaces.processing_models import ApprovedMapping
from taqamind.core.interfaces.readiness import TrainingReadinessResult
from taqamind.core.interfaces.results import StageResult
from taqamind.core.interfaces.splitting import SplitConfiguration, SplitManifest
from taqamind.core.interfaces.training import TrainingConfiguration
from taqamind.core.interfaces.training_registry import (
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
    canonical_record_fingerprint,
)
from taqamind.core.registry._concurrency import locked_path
from taqamind.core.registry._json_store import atomic_write_text, safe_resolve

if TYPE_CHECKING:
    from taqamind.core.pipeline import CorePlatformServices


class MappingApproval(BaseModel):
    """Caller approval of proposed source columns and their measured units."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    approved_by: str = Field(min_length=1)
    confirmed_source_columns: tuple[str, ...] = ()
    source_units: dict[str, str] = Field(default_factory=dict)


class TrainingCommand(BaseModel):
    """Explicit training request, with a stable execution ID in the intent context."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    intent: TrainingIntent
    raw_artifact: DatasetArtifact
    contract: DatasetContract
    mapping: MappingApproval
    split: SplitConfiguration
    configuration: TrainingConfiguration
    policy: AcceptancePolicy
    expected_active_generation: int | None = Field(default=None, ge=1)


@dataclass(frozen=True, slots=True)
class TrainingWorkflowResult:
    """Training state; only an eligible authoritative run can proceed to evaluation."""

    run: TrainingRunResult
    disposition: Literal["trained", "replayed", "reused"]


@dataclass(frozen=True, slots=True)
class EvaluatedCandidate:
    evaluation: FinalEvaluationResult
    entry: ModelRegistryEntry


class DatasetPreparationBlocked(ValueError):
    """Expected validation or processing failure with its original stage outcome."""

    def __init__(self, result: StageResult) -> None:
        self.result = result
        super().__init__(f"Dataset preparation stopped at {result.stage}: {result.status}.")


def _identity(context: PipelineContext, stage: str) -> UUID:
    return uuid5(
        NAMESPACE_URL,
        f"taqamind:wp09:{context.factory_id}:{context.execution_id}:{stage}",
    )


def _scope(context: PipelineContext) -> ModelScope:
    return ModelScope(
        factory_id=context.factory_id,
        domain=context.domain,
        process=context.process,
        task_id=context.task_id,
    )


def _record_scope(context: PipelineContext) -> RecordScope:
    return RecordScope(
        factory_id=context.factory_id,
        domain=context.domain,
        process=context.process,
        dataset_id=context.dataset_id,
        identity_namespace="production_record",
    )


class CorePipelineWorkflow:
    """Coordinate commands; each engine remains the authority for its own publication."""

    def __init__(self, services: CorePlatformServices) -> None:
        self._services = services

    def _execution_file(self, context: PipelineContext) -> Path:
        return safe_resolve(
            self._services.root_dir,
            "workflow",
            str(context.factory_id),
            f"{context.execution_id}.request",
        )

    def _bind_request(self, context: PipelineContext, path: Path, fingerprint: str) -> None:
        """Persist the immutable request binding before publishing any stage."""
        if path.is_file():
            if path.read_text(encoding="utf-8") != fingerprint:
                raise RegistryConflictError("Conflicting payload for workflow execution ID.")
            return
        if path.with_suffix(".reuse").exists():
            raise RegistryConsistencyError("Workflow reuse receipt is missing its request binding.")
        for state in (
            DatasetState.INGESTED,
            DatasetState.MAPPED,
            DatasetState.CLEANED,
            DatasetState.ENGINEERED,
        ):
            try:
                self._services.dataset_registry.get(
                    factory_id=context.factory_id,
                    dataset_revision_id=_identity(context, state.value),
                )
            except RegistryNotFoundError:
                continue
            raise RegistryConsistencyError(
                "Stored workflow stages are missing their request binding."
            )
        atomic_write_text(path, fingerprint)

    def _verify_input(
        self, context: PipelineContext, raw: DatasetArtifact, contract: DatasetContract
    ) -> str:
        context.validate_dataset_contract(contract)
        raw.metadata.validate_input_context(context)
        if raw.metadata.state != DatasetState.RAW:
            raise ValueError("Workflow input must be a RAW dataset revision.")
        return calculate_contract_fingerprint(contract)

    def _process_stage(
        self,
        context: PipelineContext,
        artifact: DatasetArtifact,
        state: DatasetState,
        operation: Callable[..., StageResult],
    ) -> DatasetArtifact:
        factory = context.factory_id
        registry = self._services.dataset_registry
        revision = _identity(context, state.value)
        try:
            existing = registry.get(factory_id=factory, dataset_revision_id=revision)
        except RegistryNotFoundError:
            result = operation(artifact=artifact)
            if not result.is_successful:
                raise DatasetPreparationBlocked(result) from None
            output = result.output_artifact
            if output is None or output.metadata.state != state:
                raise RegistryConsistencyError(f"Missing {state} stage artifact.") from None
            metadata = output.metadata.model_copy(update={"revision_id": revision})
            output = output.model_copy(update={"metadata": metadata})
            return registry.register(factory_id=factory, artifact=output).artifact

        existing.metadata.validate_scope(context)
        if existing.metadata.state != state or (
            existing.metadata.parent_revision_id != artifact.metadata.revision_id
            or existing.metadata.transformation.execution_id != context.execution_id
            or existing.metadata.source_file_sha256 != artifact.metadata.source_file_sha256
        ):
            raise RegistryConsistencyError("Stored workflow revision has conflicting lineage.")
        return existing

    def _prepare(
        self,
        context: PipelineContext,
        raw: DatasetArtifact,
        contract: DatasetContract,
        approval: MappingApproval,
    ) -> DatasetArtifact:
        services = self._services
        services.dataset_registry.register(factory_id=context.factory_id, artifact=raw)
        kwargs = {"context": context, "contract": contract}
        ingested = self._process_stage(
            context, raw, DatasetState.INGESTED, partial(services.ingestion.ingest, **kwargs)
        )

        def map_artifact(*, artifact):
            proposal = services.mapper.propose_mapping(artifact=artifact, **kwargs)
            if not approval.source_units.keys() <= {
                entry.source_column for entry in proposal.entries
            }:
                raise ValueError("Source unit approval refers to an unmapped column.")
            entries = tuple(
                entry.model_copy(update={"source_unit": approval.source_units[entry.source_column]})
                if entry.source_column in approval.source_units
                else entry
                for entry in proposal.entries
            )
            mapping = ApprovedMapping(
                proposal=proposal.model_copy(update={"entries": entries}),
                approved_by=approval.approved_by,
                confirmed_source_columns=approval.confirmed_source_columns,
            )
            return services.mapper.apply_mapping(artifact=artifact, mapping=mapping, **kwargs)

        mapped = self._process_stage(context, ingested, DatasetState.MAPPED, map_artifact)
        validation = services.validator.validate(artifact=mapped, **kwargs)
        if not validation.is_successful:
            raise DatasetPreparationBlocked(validation)
        cleaned = self._process_stage(
            context, mapped, DatasetState.CLEANED, partial(services.cleaner.clean, **kwargs)
        )
        return self._process_stage(
            context,
            cleaned,
            DatasetState.ENGINEERED,
            partial(services.feature_engineer.engineer, **kwargs),
        )

    def _require_active_predecessor(self, command: TrainingCommand) -> None:
        intent = command.intent
        if intent.mode == TrainingMode.INITIAL:
            if command.expected_active_generation is not None:
                raise ValueError("Initial training cannot specify an active generation.")
            return
        snapshot = self._services.model_registry.get_active_snapshot(scope=_scope(intent.context))
        current = snapshot.entry
        if (
            current is None
            or current.version.model_version_id != intent.previous_model_version_id
            or current.version.identity.dataset_id != intent.context.dataset_id
            or snapshot.active_generation != command.expected_active_generation
        ):
            raise RegistryConflictError(
                "Retraining requires the current active predecessor and generation."
            )

    def train(self, command: TrainingCommand) -> TrainingWorkflowResult:
        """Prepare and train, or return an authoritative completed execution or compatible run."""
        services = self._services
        intent = command.intent
        context = intent.context
        factory = context.factory_id
        contract_hash = self._verify_input(context, command.raw_artifact, command.contract)
        configuration_hash = services.trainer.configuration_fingerprint(
            command.configuration, command.policy
        )
        fingerprint = (
            canonical_record_fingerprint(command)
            + ":"
            + ":".join(
                (
                    configuration_hash,
                    services.trainer.implementation_sha256,
                    dumps(asdict(services.internal_csv_policy), sort_keys=True),
                    dumps(asdict(services.raw_csv_policy), sort_keys=True),
                    canonical_record_fingerprint(services.readiness_policy),
                )
            )
        )
        path = self._execution_file(context)
        with locked_path(path.with_suffix(".lock"), timeout_seconds=30):
            if path.is_file():
                self._bind_request(context, path, fingerprint)
                exact = services.training_registry.find_execution_result(
                    factory_id=factory, execution_id=context.execution_id
                )
                if exact is not None:
                    if (
                        exact.development_split.context != context
                        or exact.development_split.split_id != _identity(context, "split")
                        or exact.provenance.training_configuration_sha256 != configuration_hash
                        or exact.provenance.contract_sha256 != contract_hash
                        or exact.provenance.implementation_sha256
                        != services.trainer.implementation_sha256
                    ):
                        raise RegistryConsistencyError(
                            "Execution result conflicts with workflow inputs."
                        )
                    return TrainingWorkflowResult(exact, "replayed")
                reuse_path = path.with_suffix(".reuse")
                if reuse_path.is_file():
                    artifact = services.dataset_registry.get(
                        factory_id=factory, dataset_revision_id=_identity(context, "engineered")
                    )
                    manifest = self._get_split(command, artifact)
                    key = self._reuse_key(
                        command, artifact, manifest, contract_hash, configuration_hash
                    )
                    if reuse_path.read_text(encoding="utf-8") != key.fingerprint:
                        raise RegistryConsistencyError(
                            "Stored reuse receipt conflicts with workflow inputs."
                        )
                    reused = services.training_registry.find_reusable_result(key=key)
                    if reused is None:
                        raise RegistryConsistencyError(
                            "Recorded reusable training result is missing."
                        )
                    return TrainingWorkflowResult(reused, "reused")
            else:
                # An execution published through the low-level API has no verified workflow binding.
                if (
                    services.training_registry.find_execution_result(
                        factory_id=factory, execution_id=context.execution_id
                    )
                    is not None
                ):
                    raise RegistryConflictError(
                        "Execution ID already belongs to another training path."
                    )

            self._require_active_predecessor(command)
            self._bind_request(context, path, fingerprint)
            artifact = self._prepare(
                context, command.raw_artifact, command.contract, command.mapping
            )
            scope = _record_scope(context)
            self._ensure_membership(context, artifact, command.contract, scope)
            readiness = services.readiness_checker.assess(
                context=context, artifact=artifact, contract=command.contract
            )
            readiness.require_split_eligibility()
            manifest = self._get_split(command, artifact, readiness)
            key = self._reuse_key(command, artifact, manifest, contract_hash, configuration_hash)
            reusable = services.training_registry.find_reusable_result(key=key)
            if reusable is not None:
                # The reusable run retains its original execution and split authority.
                atomic_write_text(path.with_suffix(".reuse"), key.fingerprint)
                return TrainingWorkflowResult(reusable, "reused")
            validation_id = _identity(context, "leakage")
            try:
                verdict = services.split_registry.get_leakage_validation(
                    factory_id=factory, validation_id=validation_id
                )
            except RegistryNotFoundError:
                verdict = services.leakage_validator.validate(
                    readiness=readiness, manifest=manifest
                )
                verdict = verdict.model_copy(update={"validation_id": validation_id})
                services.split_registry.register_leakage_validation(
                    factory_id=factory, validation=verdict
                )
            if verdict.manifest != manifest or verdict.readiness.contract != command.contract:
                raise RegistryConsistencyError(
                    "Leakage verdict is inconsistent with workflow inputs."
                )
            verdict.require_training_eligibility()
            authorization = services.split_registry.issue_training_authorization(
                factory_id=factory, validation_id=validation_id
            )
            services.training_registry.register_intent(
                factory_id=factory,
                intent=intent,
                contract=command.contract,
                policy=command.policy,
                implementation_sha256=services.trainer.implementation_sha256,
            )
            run = services.trainer.train(
                authorization=authorization,
                contract=command.contract,
                configuration=command.configuration,
                policy=command.policy,
            )
            services.training_registry.register_result(factory_id=factory, key=key, result=run)
            return TrainingWorkflowResult(run, "trained")

    def _reuse_key(
        self,
        command: TrainingCommand,
        artifact: DatasetArtifact,
        manifest: SplitManifest,
        contract_hash: str,
        configuration_hash: str,
    ) -> TrainingReuseKey:
        context = command.intent.context
        membership = self._services.lineage_registry.get_membership(
            scope=_record_scope(context), dataset_revision_id=artifact.metadata.revision_id
        )
        membership.validate_artifact(artifact)
        return TrainingReuseKey.from_intent(
            intent=command.intent,
            dataset_content_sha256=artifact.reference.content_sha256,
            contract_sha256=contract_hash,
            split_sha256=calculate_split_fingerprint(manifest, membership),
            training_configuration_sha256=configuration_hash,
            implementation_sha256=self._services.trainer.implementation_sha256,
        )

    def _ensure_membership(
        self,
        context: PipelineContext,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        scope: RecordScope,
    ) -> None:
        services = self._services
        try:
            membership = services.lineage_registry.get_membership(
                scope=scope, dataset_revision_id=artifact.metadata.revision_id
            )
        except RegistryNotFoundError:
            services.membership_builder.build_and_register(
                scope=scope, artifact=artifact, contract=contract, context=context
            )
        else:
            membership.validate_artifact(artifact)

    def _get_split(
        self,
        command: TrainingCommand,
        artifact: DatasetArtifact,
        readiness: TrainingReadinessResult | None = None,
    ) -> SplitManifest:
        services = self._services
        context = command.intent.context
        factory = context.factory_id
        split_id = _identity(context, "split")
        try:
            manifest = services.split_registry.get_split(factory_id=factory, split_id=split_id)
        except RegistryNotFoundError:
            if readiness is None:
                raise RegistryConsistencyError("Completed workflow split is missing.") from None
            manifest = services.splitter.split(readiness=readiness, configuration=command.split)
            manifest = manifest.model_copy(update={"split_id": split_id})
            return services.split_registry.register_split(factory_id=factory, manifest=manifest)
        if (
            manifest.context != context
            or manifest.configuration != command.split
            or manifest.dataset_revision_id != artifact.metadata.revision_id
        ):
            raise RegistryConsistencyError("Registered split is inconsistent with workflow inputs.")
        return manifest

    def evaluate_candidate(
        self, *, factory_id: UUID, training_run_id: UUID, contract: DatasetContract
    ) -> EvaluatedCandidate:
        """Evaluate one authoritative run and resume registration/application as needed."""
        services = self._services
        run, intent, policy = services.training_registry.get_authoritative_training_source(
            factory_id=factory_id, training_run_id=training_run_id
        )
        manifest = services.split_registry.get_split(
            factory_id=factory_id, split_id=run.development_split.split_id
        )
        selection = FrozenModelSelection.from_training_run(training_run=run, policy=policy)
        evaluation = services.create_evaluator(contract).evaluate(
            selection=selection, manifest=manifest
        )
        context = intent.context
        scope = _scope(context)
        version_id = uuid5(NAMESPACE_URL, f"taqamind:wp09:evaluated:{evaluation.evaluation_id}")
        scope_lock = safe_resolve(
            services.root_dir,
            "workflow",
            str(factory_id),
            f"{scope.domain}.{scope.process}.{scope.task_id}.candidate.lock",
        )
        registry = services.model_registry
        with locked_path(scope_lock, timeout_seconds=30):
            try:
                registry.get(scope=scope, model_version_id=version_id)
            except RegistryNotFoundError:
                challenger = run.best_challenger
                if challenger is None or challenger.model_reference is None:
                    raise RegistryConsistencyError(
                        "Evaluated challenger artifact is missing."
                    ) from None
                version_number = 1 + max(
                    (entry.version.version_number for entry in registry.list_versions(scope=scope)),
                    default=0,
                )
                identity = PredictionModelIdentity(
                    model_version_id=version_id,
                    factory_id=factory_id,
                    domain=context.domain,
                    process=context.process,
                    task_id=context.task_id,
                    dataset_id=context.dataset_id,
                    contract_version=context.contract_version,
                    task_version=context.task_version,
                    target_version=context.target_version,
                )
                version = ModelVersion(
                    identity=identity,
                    version_number=version_number,
                    training_run_id=training_run_id,
                    selection_id=evaluation.selection.selection_id,
                    split_id=manifest.split_id,
                    training_dataset_revision_id=manifest.dataset_revision_id,
                    contract_sha256=calculate_contract_fingerprint(contract),
                    implementation_sha256=run.provenance.implementation_sha256,
                    candidate=run.configuration.get_candidate(challenger.candidate_id),
                    artifact=challenger.model_reference,
                    feature_specification=ModelFeatureSpecification(
                        feature_names=tuple(contract.predictor_names),
                        target_name=contract.target.feature.name,
                        target_unit=contract.target.feature.unit,
                    ),
                    previous_model_version_id=intent.previous_model_version_id,
                )
                registry.register_candidate(scope=scope, version=version)
        entry = registry.apply_evaluation(
            scope=scope, model_version_id=version_id, evaluation=evaluation
        )
        return EvaluatedCandidate(evaluation=evaluation, entry=entry)

    def transition(self, request: ModelTransitionRequest) -> ModelRegistryEntry:
        """Delegate explicit first activation, promotion or rollback to WP08."""
        return self._services.model_registry.transition(request=request)

    def predict(
        self,
        *,
        context: PipelineContext,
        raw_artifact: DatasetArtifact,
        contract: DatasetContract,
        mapping: MappingApproval,
        model: PredictionModelIdentity,
    ) -> PredictionBatchResult:
        """Prepare prediction input and score using the existing pinned-snapshot engine."""
        if context.purpose != DatasetPurpose.PREDICTION:
            raise ValueError("Prediction requires a PREDICTION context.")
        self._verify_input(context, raw_artifact, contract)
        path = self._execution_file(context)
        fingerprint = ":".join(
            (
                *(
                    canonical_record_fingerprint(value)
                    for value in (context, raw_artifact, contract, mapping, model)
                ),
                dumps(asdict(self._services.raw_csv_policy), sort_keys=True),
                dumps(asdict(self._services.internal_csv_policy), sort_keys=True),
            )
        )
        with locked_path(path.with_suffix(".lock"), timeout_seconds=30):
            self._bind_request(context, path, fingerprint)
            artifact = self._prepare(context, raw_artifact, contract, mapping)
        return self._services.prediction_engine.predict(
            context=context, artifact=artifact, contract=contract, model=model
        )
