"""Textile Waste configuration and compatibility entry points for Shared Core."""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, replace
from io import TextIOWrapper
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from taqamind.core.contracts import DatasetContract, DatasetPurpose, TargetConfirmation
from taqamind.core.feature_engineering import DerivedFeatureSpec, DeterministicFeatureEngineer
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactFormat,
    ArtifactReference,
    ArtifactSizeLimitError,
    DatasetArtifact,
    DatasetMetadata,
    EvaluationDecision,
    FinalEvaluationResult,
    FrozenModelSelection,
    LeakageValidationResult,
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PipelineContext,
    PredictionBatchResult,
    SplitConfiguration,
    SplitManifest,
    TrainingAuthorization,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
    TrainingReadinessResult,
    TrainingRunResult,
)
from taqamind.core.interfaces.dataset_registry import RegistryConflictError
from taqamind.core.lineage import MembershipBuildSummary
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import DomainRegistry
from taqamind.core.workflow import MappingApproval, TrainingCommand
from taqamind.domains.textile.config import (
    build_default_acceptance_policy,
    build_default_split_configuration,
    build_default_training_configuration,
)
from taqamind.domains.textile.domain import TEXTILE_DOMAIN_ID, register_textile
from taqamind.domains.textile.knitting import (
    KNITTING_DATASET_ID,
    KNITTING_PROCESS_ID,
    KNITTING_TASK_ID,
    build_knitting_dataset_contract,
    build_knitting_derived_specs,
    build_synthetic_knitting_confirmation,
)
from taqamind.domains.textile.weaving import (
    WEAVING_DATASET_ID,
    WEAVING_PROCESS_ID,
    WEAVING_TASK_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    build_weaving_derived_specs,
)


@dataclass(frozen=True, slots=True)
class PreparedDatasetResult:
    """Verified preview and its inputs for the separate training execution."""

    context: PipelineContext
    raw_artifact: DatasetArtifact
    engineered_artifact: DatasetArtifact
    mapping: MappingApproval
    lineage_summary: MembershipBuildSummary | None = None
    register_lineage: bool = False


@dataclass(frozen=True, slots=True)
class TrainingWorkflowResult:
    """Authoritative outcomes retrieved from the shared registries."""

    readiness: TrainingReadinessResult
    split_manifest: SplitManifest
    leakage_validation: LeakageValidationResult
    authorization: TrainingAuthorization | None
    training_run: TrainingRunResult
    selection: FrozenModelSelection
    evaluation: FinalEvaluationResult
    model_version: ModelVersion
    activated: bool
    reused: bool = False
    reuse_mode: str = "fresh"
    request_dataset_revision_id: UUID | None = None
    request_execution_id: UUID | None = None


class TextilePlatformStores:
    """Expose existing Textile store names as references to a single Core stack."""

    def __init__(self, storage_dir: str | Path) -> None:
        self.root = Path(storage_dir).resolve()
        base = CorePlatformServices.create_local(self.root)
        self.core = replace(
            base,
            mapper=DeterministicColumnMapper(
                base.dataset_storage,
                resource_policy=base.internal_csv_policy,
                textile_measurements=True,
            ),
        )
        self.ingestion = self.core.ingestion
        self.mapper = self.core.mapper
        self.validator = self.core.validator
        self.cleaner = self.core.cleaner
        self.domain_registry = DomainRegistry()
        register_textile(self.domain_registry)
        self.dataset_storage = self.core.dataset_storage
        self.model_storage = self.core.model_storage
        self.registry_dir = self.root
        self.dataset_registry = self.core.dataset_registry
        self.lineage_registry = self.core.lineage_registry
        self.split_registry = self.core.split_registry
        self.usage_registry = self.core.usage_registry
        self.training_registry = self.core.training_registry
        self.evaluation_registry = self.core.evaluation_registry
        self.model_registry = self.core.model_registry
        self.membership_builder = self.core.membership_builder
        self.readiness_checker = self.core.readiness_checker
        self.splitter = self.core.splitter
        self.leakage_validator = self.core.leakage_validator
        self.dev_provider = self.core.development_data_provider
        self.test_provider = self.core.protected_test_data_provider
        self.trainer = self.core.trainer
        self.active_model_provider = self.core.active_model_provider
        self.prediction_engine = self.core.prediction_engine


def resolve_process_spec(
    process_id: str,
    *,
    confirmation: TargetConfirmation | None = None,
    use_synthetic_confirmation: bool = False,
) -> tuple[str, str, DatasetContract, tuple[DerivedFeatureSpec, ...]]:
    """Resolve the accepted Waste contract and its declarative feature graph."""
    if process_id == WEAVING_PROCESS_ID:
        if confirmation is None and use_synthetic_confirmation:
            confirmation = build_synthetic_weaving_confirmation()
        return (
            WEAVING_TASK_ID,
            WEAVING_DATASET_ID,
            build_weaving_dataset_contract(confirmation=confirmation),
            build_weaving_derived_specs(),
        )
    if process_id == KNITTING_PROCESS_ID:
        if confirmation is None and use_synthetic_confirmation:
            confirmation = build_synthetic_knitting_confirmation()
        return (
            KNITTING_TASK_ID,
            KNITTING_DATASET_ID,
            build_knitting_dataset_contract(confirmation=confirmation),
            build_knitting_derived_specs(),
        )
    raise ValueError(f"Unsupported textile process '{process_id}'.")


class TextilePipelineService:
    """Supply the Textile Waste inputs and delegate execution to Shared Core."""

    def __init__(self, storage_dir: str | Path) -> None:
        self.stores = TextilePlatformStores(storage_dir)

    def _compose(self, process_id: str) -> CorePlatformServices:
        base = self.stores.core
        _, _, _, features = resolve_process_spec(process_id)
        return replace(
            base,
            feature_engineer=DeterministicFeatureEngineer(
                base.dataset_storage,
                derived_specs=features,
                resource_policy=base.internal_csv_policy,
            ),
        )

    @staticmethod
    def _contract(
        process_id: str, supplied: DatasetContract | None, synthetic: bool = False
    ) -> tuple[str, str, DatasetContract]:
        task, dataset, expected, _ = resolve_process_spec(
            process_id,
            confirmation=supplied.target.confirmation if supplied else None,
            use_synthetic_confirmation=synthetic,
        )
        if supplied is not None and supplied != expected:
            raise ValueError("Supplied contract differs from the accepted Textile Waste contract.")
        return task, dataset, expected

    def _raw_request(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        task_id: str,
        dataset_id: str,
        csv_path: str | Path,
        purpose: DatasetPurpose,
        contract: DatasetContract,
        approved_by: str,
        mapping: MappingApproval | None,
        model_version_id: UUID | None = None,
    ) -> tuple[PipelineContext, DatasetArtifact, MappingApproval]:
        path = Path(csv_path)
        base = self.stores.core
        max_bytes = base.raw_csv_policy.max_bytes
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            size = 0
            while chunk := stream.read(min(1024 * 1024, max_bytes - size + 1)):
                size += len(chunk)
                if size > max_bytes:
                    raise ArtifactSizeLimitError(f"CSV exceeds the raw byte limit ({max_bytes}).")
                digest.update(chunk)
            reference = ArtifactReference(
                factory_id=factory_id,
                format=ArtifactFormat.CSV,
                content_sha256=digest.hexdigest(),
                size_bytes=size,
            )
            stream.seek(0)
            base.dataset_storage.put(factory_id=factory_id, reference=reference, stream=stream)
        context = PipelineContext(
            factory_id=factory_id,
            dataset_revision_id=uuid4(),
            domain=TEXTILE_DOMAIN_ID,
            process=process_id,
            dataset_id=dataset_id,
            contract_version=contract.version,
            task_id=task_id,
            task_version="1.0.0",
            target_version=contract.target.version,
            purpose=purpose,
            model_version_id=model_version_id,
        )
        raw = DatasetArtifact(
            metadata=DatasetMetadata.create_raw(context, reference.content_sha256),
            reference=reference,
        )
        if mapping is None:
            # The legacy entry point accepts canonical-unit CSVs. Other source units
            # require an explicit approval carried into the shared request binding.
            with base.dataset_storage.open_verified(
                factory_id=factory_id, reference=reference
            ) as stream:
                with TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
                    headers = tuple(next(csv.reader(text, strict=True), ()))
            columns = tuple(
                feature
                for feature in contract.all_columns
                if purpose != DatasetPurpose.PREDICTION
                or feature.name != contract.target.feature.name
            )
            by_name = {feature.name: feature.unit for feature in columns}
            folded_names = {name.casefold(): unit for name, unit in by_name.items()}
            aliases = {
                alias.strip().casefold(): feature.unit
                for feature in columns
                for alias in feature.aliases
            }
            units: dict[str, str] = {}
            confirmed: list[str] = []
            for name in headers:
                folded = name.strip().casefold()
                if name not in by_name and folded not in folded_names and folded not in aliases:
                    continue
                confirmed.append(name)
                unit = by_name.get(name, folded_names.get(folded, aliases.get(folded)))
                if unit is not None:
                    units[name] = unit
            mapping = MappingApproval(
                approved_by=approved_by,
                confirmed_source_columns=tuple(confirmed),
                source_units=units,
            )
        return context, raw, mapping

    def ingest_and_prepare(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        csv_path: str | Path,
        purpose: DatasetPurpose,
        contract: DatasetContract | None = None,
        use_synthetic_confirmation: bool = False,
        approved_by: str = "textile_pipeline",
        register_lineage: bool = True,
        model_version_id: UUID | None = None,
        mapping: MappingApproval | None = None,
    ) -> PreparedDatasetResult:
        """Run a verified preview without granting training or scoring authority."""
        if purpose == DatasetPurpose.EVALUATION:
            raise ValueError("Protected evaluation owns evaluation inputs.")
        if purpose == DatasetPurpose.RESEARCH:
            raise ValueError("Required columns are not defined for research.")
        task, dataset, verified = self._contract(process_id, contract, use_synthetic_confirmation)
        if purpose == DatasetPurpose.PREDICTION and model_version_id is None:
            scope = ModelScope(
                factory_id=factory_id, domain=TEXTILE_DOMAIN_ID, process=process_id, task_id=task
            )
            active = self.stores.model_registry.get_active(scope=scope)
            if active is None:
                raise ValueError("Prediction preparation requires an active model version.")
            model_version_id = active.version.model_version_id
        context, raw, approval = self._raw_request(
            factory_id=factory_id,
            process_id=process_id,
            task_id=task,
            dataset_id=dataset,
            csv_path=csv_path,
            purpose=purpose,
            contract=verified,
            approved_by=approved_by,
            mapping=mapping,
            model_version_id=model_version_id,
        )
        artifact, lineage = (
            self._compose(process_id)
            .workflow()
            .prepare_dataset(
                context=context,
                raw_artifact=raw,
                contract=verified,
                mapping=approval,
                register_lineage=register_lineage and purpose == DatasetPurpose.TRAINING,
            )
        )
        return PreparedDatasetResult(
            context,
            raw,
            artifact,
            approval,
            lineage,
            register_lineage=register_lineage and purpose == DatasetPurpose.TRAINING,
        )

    def train(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        prepared: PreparedDatasetResult,
        contract: DatasetContract,
        mode: TrainingMode = TrainingMode.INITIAL,
        previous_model_version_id: UUID | None = None,
        requested_by: str = "textile_pipeline",
        reason: str = "Initial factory model training",
        split_config: SplitConfiguration | None = None,
        training_config: TrainingConfiguration | None = None,
        policy: AcceptancePolicy | None = None,
        activate_if_accepted: bool = True,
        expected_active_generation: int | None = None,
    ) -> TrainingWorkflowResult:
        """Train and evaluate through Core, with optional first activation only."""
        task, dataset, verified = self._contract(process_id, contract)
        context = prepared.context
        if context.factory_id != factory_id:
            raise ValueError("Prepared Waste dataset factory_id does not match request.")
        if (context.process, context.task_id, context.dataset_id) != (process_id, task, dataset):
            raise ValueError(
                "Prepared Waste dataset process, task or dataset does not match request."
            )
        if context.purpose != DatasetPurpose.TRAINING:
            raise ValueError("Prepared Waste dataset must have training purpose.")
        context.validate_dataset_contract(verified)
        services = self._compose(process_id)
        workflow = services.workflow()
        artifact, _ = workflow.prepare_dataset(
            context=context,
            raw_artifact=prepared.raw_artifact,
            contract=verified,
            mapping=prepared.mapping,
            register_lineage=prepared.register_lineage,
        )
        if artifact != prepared.engineered_artifact:
            raise RegistryConflictError("Textile preview differs from its registered artifact.")
        with services.dataset_storage.open_verified(
            factory_id=factory_id, reference=artifact.reference
        ):
            pass

        # A preview has a distinct immutable operation identity. Training repeats
        # use its stable child execution, leaving preparation evidence untouched.
        train_context = context.model_copy(
            update={"execution_id": uuid5(context.execution_id, "training")}
        )
        scope = ModelScope(
            factory_id=factory_id, domain=TEXTILE_DOMAIN_ID, process=process_id, task_id=task
        )
        snapshot = (
            services.model_registry.get_active_snapshot(scope=scope)
            if mode == TrainingMode.RETRAINING
            else None
        )
        generation = expected_active_generation
        if generation is None and snapshot is not None:
            generation = snapshot.active_generation
        configuration = training_config
        execution = train_context.execution_id
        if configuration is None:
            default = build_default_training_configuration()
            configuration = default.model_copy(
                update={
                    "configuration_id": uuid5(execution, "configuration"),
                    "candidates": tuple(
                        candidate.model_copy(
                            update={"candidate_id": uuid5(execution, f"candidate:{i}")}
                        )
                        for i, candidate in enumerate(default.candidates)
                    ),
                }
            )
        acceptance = policy or build_default_acceptance_policy().model_copy(
            update={
                "policy_id": uuid5(execution, "policy"),
                "created_at": context.created_at,
            }
        )
        command = TrainingCommand(
            intent=TrainingIntent(
                context=train_context,
                mode=mode,
                requested_by=requested_by,
                reason=reason,
                previous_model_version_id=previous_model_version_id,
            ),
            raw_artifact=prepared.raw_artifact,
            contract=verified,
            mapping=prepared.mapping,
            split=split_config or build_default_split_configuration(process_id),
            configuration=configuration,
            policy=acceptance,
            expected_active_generation=generation,
        )
        outcome = workflow.train(command)
        run = outcome.run
        evaluated = workflow.evaluate_candidate(
            factory_id=factory_id, training_run_id=run.training_run_id, contract=verified
        )
        version = evaluated.entry.version
        activated = False
        if (
            activate_if_accepted
            and mode == TrainingMode.INITIAL
            and evaluated.evaluation.decision == EvaluationDecision.ACCEPTED
        ):
            active = services.model_registry.get_active(scope=scope)
            if active is None:
                workflow.transition(
                    ModelTransitionRequest(
                        request_id=uuid5(version.model_version_id, "first_activation"),
                        scope=scope,
                        action=ModelTransitionAction.FIRST_ACTIVATION,
                        target_model_version_id=version.model_version_id,
                        requested_by=requested_by,
                        reason=reason,
                    )
                )
                activated = True
            else:
                activated = active.version == version

        evidence = run.provenance
        if evidence is None:
            raise RegistryConflictError("Textile training result lacks execution provenance.")
        leakage = services.split_registry.get_leakage_validation(
            factory_id=factory_id, validation_id=evidence.leakage_validation_id
        )
        return TrainingWorkflowResult(
            readiness=leakage.readiness,
            split_manifest=leakage.manifest,
            leakage_validation=leakage,
            authorization=services.split_registry.issue_training_authorization(
                factory_id=factory_id, validation_id=evidence.leakage_validation_id
            ),
            training_run=run,
            selection=evaluated.evaluation.selection,
            evaluation=evaluated.evaluation,
            model_version=version,
            activated=activated,
            reused=outcome.disposition in {"reused", "replayed"},
            reuse_mode="fresh" if outcome.disposition == "trained" else "completed_workflow",
            request_dataset_revision_id=artifact.metadata.revision_id,
            request_execution_id=context.execution_id,
        )

    def predict(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        csv_path: str | Path,
        contract: DatasetContract | None = None,
        model_version_id: UUID | None = None,
        register_lineage: bool = True,
        mapping: MappingApproval | None = None,
    ) -> PredictionBatchResult:
        """Score the pinned active model through the authoritative Core workflow."""
        task, dataset, verified = self._contract(process_id, contract)
        scope = ModelScope(
            factory_id=factory_id, domain=TEXTILE_DOMAIN_ID, process=process_id, task_id=task
        )
        active = self.stores.model_registry.get_active(scope=scope)
        if active is None:
            raise RuntimeError(
                f"No active model found for factory '{factory_id}' and process '{process_id}'."
            )
        model = active.version.identity
        if model_version_id is not None and model_version_id != model.model_version_id:
            raise ValueError("Requested Textile model is not active.")
        # Historical-lineage control does not disable prediction observation authority.
        context, raw, approval = self._raw_request(
            factory_id=factory_id,
            process_id=process_id,
            task_id=task,
            dataset_id=dataset,
            csv_path=csv_path,
            purpose=DatasetPurpose.PREDICTION,
            contract=verified,
            approved_by="textile_pipeline",
            mapping=mapping,
            model_version_id=model.model_version_id,
        )
        return (
            self._compose(process_id)
            .workflow()
            .predict(
                context=context,
                raw_artifact=raw,
                contract=verified,
                mapping=approval,
                model=model,
            )
        )
