"""End-to-end textile V1 Waste pipeline orchestrator wired directly to CorePlatformServices."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from taqamind.core.contracts import (
    DatasetContract,
    DatasetPurpose,
    TargetConfirmation,
)
from taqamind.core.feature_engineering import DerivedFeatureSpec, DeterministicFeatureEngineer
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ApprovedMapping,
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetMetadata,
    DatasetState,
    EvaluationDecision,
    ExecutionStatus,
    FinalEvaluationResult,
    FrozenModelSelection,
    LeakageValidationResult,
    ModelFeatureSpecification,
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PipelineContext,
    PredictionBatchResult,
    PredictionModelIdentity,
    RecordScope,
    SplitConfiguration,
    SplitManifest,
    StageResult,
    TrainingAuthorization,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
    TrainingReadinessResult,
    TrainingReuseKey,
    TrainingRunResult,
    calculate_contract_fingerprint,
    calculate_file_sha256,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
)
from taqamind.core.lineage import MembershipBuildSummary
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import DomainRegistry
from taqamind.domains.textile.adapters.unit_mapper import UnitAwareColumnMapperAdapter
from taqamind.domains.textile.config import (
    build_default_acceptance_policy,
    build_default_split_configuration,
    build_default_training_configuration,
)
from taqamind.domains.textile.domain import (
    TEXTILE_DOMAIN_ID,
    register_textile,
)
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
    """Outputs of RAW -> INGESTED -> MAPPED -> VALIDATED -> CLEANED -> ENGINEERED."""

    context: PipelineContext
    raw_artifact: DatasetArtifact
    ingested_result: StageResult
    mapped_result: StageResult
    validated_result: StageResult
    cleaned_result: StageResult
    engineered_result: StageResult
    engineered_artifact: DatasetArtifact
    lineage_summary: MembershipBuildSummary | None = None


@dataclass(frozen=True, slots=True)
class TrainingWorkflowResult:
    """Outputs of readiness -> split -> leakage -> training -> evaluation -> registry."""

    readiness: TrainingReadinessResult
    split_manifest: SplitManifest
    leakage_validation: LeakageValidationResult
    authorization: TrainingAuthorization | None
    training_run: TrainingRunResult
    selection: FrozenModelSelection
    evaluation: FinalEvaluationResult
    model_version: ModelVersion | None
    activated: bool
    reused: bool = False
    reuse_key: TrainingReuseKey | None = None
    reuse_mode: str = "fresh"
    request_dataset_revision_id: UUID | None = None
    request_execution_id: UUID | None = None
    promotion_status: str = "not_requested"
    promotion_reason: str | None = None


class TextilePlatformStores:
    """Dependency container wiring Shared CorePlatformServices + textile unit mapper."""

    def __init__(self, storage_dir: str | Path) -> None:
        self.root = Path(storage_dir).resolve()
        self.core = CorePlatformServices.create_local(self.root)
        self.dataset_storage = self.core.dataset_storage
        self.model_storage = self.core.model_storage
        self.registry_dir = self.root

        self.domain_registry = DomainRegistry()
        self.dataset_registry = self.core.dataset_registry
        self.lineage_registry = self.core.lineage_registry
        self.split_registry = self.core.split_registry
        self.usage_registry = self.core.usage_registry
        self.training_registry = self.core.training_registry
        self.evaluation_registry = self.core.evaluation_registry
        self.model_registry = self.core.model_registry

        self.ingestion = self.core.ingestion
        self.mapper = UnitAwareColumnMapperAdapter(self.core.dataset_storage)
        self.validator = self.core.validator
        self.cleaner = self.core.cleaner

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
    """Return (task_id, dataset_id, DatasetContract, derived_specs) for a textile process."""
    if process_id == WEAVING_PROCESS_ID:
        conf = confirmation or (
            build_synthetic_weaving_confirmation() if use_synthetic_confirmation else None
        )
        return (
            WEAVING_TASK_ID,
            WEAVING_DATASET_ID,
            build_weaving_dataset_contract(confirmation=conf),
            build_weaving_derived_specs(),
        )
    if process_id == KNITTING_PROCESS_ID:
        conf = confirmation or (
            build_synthetic_knitting_confirmation() if use_synthetic_confirmation else None
        )
        return (
            KNITTING_TASK_ID,
            KNITTING_DATASET_ID,
            build_knitting_dataset_contract(confirmation=conf),
            build_knitting_derived_specs(),
        )
    raise ValueError(f"Unsupported textile process '{process_id}'.")


class TextilePipelineService:
    """High-level orchestrator for Textile V1 training, retraining, and prediction."""

    def __init__(self, storage_dir: str | Path) -> None:
        self.stores = TextilePlatformStores(storage_dir)
        register_textile(self.stores.domain_registry)

    def _build_raw_artifact(
        self,
        *,
        factory_id: UUID,
        process_id: str,
        task_id: str,
        dataset_id: str,
        contract: DatasetContract,
        csv_path: Path,
        revision_id: UUID,
    ) -> DatasetArtifact:
        if not csv_path.is_file():
            raise FileNotFoundError(f"Input CSV not found: '{csv_path}'.")
        sha256 = calculate_file_sha256(csv_path)
        size_bytes = csv_path.stat().st_size
        metadata = DatasetMetadata(
            revision_id=revision_id,
            root_revision_id=revision_id,
            factory_id=factory_id,
            domain=TEXTILE_DOMAIN_ID,
            process=process_id,
            dataset_id=dataset_id,
            contract_version=contract.version,
            task_id=task_id,
            task_version="1.0.0",
            target_version=contract.target.version,
            source_file_sha256=sha256,
            state=DatasetState.RAW,
            row_count=None,
            columns=(),
        )
        ref = ArtifactReference(
            factory_id=factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=sha256,
            size_bytes=size_bytes,
        )
        with csv_path.open("rb") as stream:
            self.stores.dataset_storage.put(factory_id=factory_id, reference=ref, stream=stream)
        artifact = DatasetArtifact(metadata=metadata, reference=ref)
        self.stores.dataset_registry.register(factory_id=factory_id, artifact=artifact)
        return artifact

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
    ) -> PreparedDatasetResult:
        """Execute RAW -> INGESTED -> MAPPED -> VALIDATED -> CLEANED -> ENGINEERED."""
        task_id, dataset_id, default_contract, derived_specs = resolve_process_spec(
            process_id, use_synthetic_confirmation=use_synthetic_confirmation
        )
        active_contract = contract or default_contract

        raw_revision_id = uuid4()
        raw_artifact = self._build_raw_artifact(
            factory_id=factory_id,
            process_id=process_id,
            task_id=task_id,
            dataset_id=dataset_id,
            contract=active_contract,
            csv_path=Path(csv_path),
            revision_id=raw_revision_id,
        )
        context = PipelineContext(
            factory_id=factory_id,
            dataset_revision_id=raw_artifact.metadata.revision_id,
            domain=TEXTILE_DOMAIN_ID,
            process=process_id,
            task_id=task_id,
            dataset_id=dataset_id,
            contract_version=active_contract.version,
            task_version="1.0.0",
            target_version=active_contract.target.version,
            purpose=purpose,
            model_version_id=model_version_id,
        )

        ingested = self.stores.ingestion.ingest(
            context=context, artifact=raw_artifact, contract=active_contract
        )
        if ingested.status != ExecutionStatus.SUCCEEDED or ingested.output_artifact is None:
            raise RuntimeError(f"Ingestion failed: {ingested.error or ingested.report}")
        self.stores.dataset_registry.register(
            factory_id=factory_id, artifact=ingested.output_artifact
        )

        proposal = self.stores.mapper.propose_mapping(
            context=context, artifact=ingested.output_artifact, contract=active_contract
        )
        entries = tuple(
            e.model_copy(update={"source_unit": e.canonical_unit})
            if e.canonical_unit is not None and e.source_unit is None
            else e
            for e in proposal.entries
        )
        approved = ApprovedMapping(
            proposal=proposal.model_copy(update={"entries": entries}),
            approved_by=approved_by,
            confirmed_source_columns=tuple(e.source_column for e in entries),
        )
        mapped = self.stores.mapper.apply_mapping(
            context=context,
            artifact=ingested.output_artifact,
            contract=active_contract,
            mapping=approved,
        )
        if mapped.status != ExecutionStatus.SUCCEEDED or mapped.output_artifact is None:
            raise RuntimeError(f"Mapping failed: {mapped.error or mapped.report}")
        self.stores.dataset_registry.register(
            factory_id=factory_id, artifact=mapped.output_artifact
        )

        validated = self.stores.validator.validate(
            context=context, artifact=mapped.output_artifact, contract=active_contract
        )
        if validated.status in {ExecutionStatus.FAILED, ExecutionStatus.BLOCKED}:
            raise RuntimeError(f"Semantic validation blocked/failed: {validated.report}")

        cleaned = self.stores.cleaner.clean(
            context=context, artifact=mapped.output_artifact, contract=active_contract
        )
        if cleaned.status != ExecutionStatus.SUCCEEDED or cleaned.output_artifact is None:
            raise RuntimeError(f"Cleaning failed: {cleaned.error or cleaned.report}")
        self.stores.dataset_registry.register(
            factory_id=factory_id, artifact=cleaned.output_artifact
        )

        engineer = DeterministicFeatureEngineer(
            self.stores.dataset_storage, derived_specs=derived_specs
        )
        engineered = engineer.engineer(
            context=context, artifact=cleaned.output_artifact, contract=active_contract
        )
        if engineered.status != ExecutionStatus.SUCCEEDED or engineered.output_artifact is None:
            raise RuntimeError(
                f"Feature engineering failed: {engineered.error or engineered.report}"
            )
        engineered_artifact = engineered.output_artifact
        self.stores.dataset_registry.register(factory_id=factory_id, artifact=engineered_artifact)

        lineage_summary: MembershipBuildSummary | None = None
        if register_lineage and purpose != DatasetPurpose.PREDICTION:
            rec_scope = RecordScope(
                factory_id=factory_id,
                domain=context.domain,
                process=context.process,
                dataset_id=context.dataset_id,
                identity_namespace="production_record",
            )
            lineage_summary = self.stores.membership_builder.build_and_register(
                scope=rec_scope,
                artifact=engineered_artifact,
                contract=active_contract,
                context=context,
            )

        return PreparedDatasetResult(
            context=context,
            raw_artifact=raw_artifact,
            ingested_result=ingested,
            mapped_result=mapped,
            validated_result=validated,
            cleaned_result=cleaned,
            engineered_result=engineered,
            engineered_artifact=engineered_artifact,
            lineage_summary=lineage_summary,
        )

    def build_training_reuse_key(
        self,
        *,
        intent: TrainingIntent,
        engineered_artifact: DatasetArtifact,
        contract: DatasetContract,
        manifest: SplitManifest,
        training_config: TrainingConfiguration,
        policy: AcceptancePolicy,
    ) -> TrainingReuseKey:
        """Build an authoritative WP05 TrainingReuseKey from registered provenance."""
        ctx = intent.context
        record_scope = RecordScope(
            factory_id=ctx.factory_id,
            domain=ctx.domain,
            process=ctx.process,
            dataset_id=ctx.dataset_id,
            identity_namespace="production_record",
        )
        membership = self.stores.lineage_registry.get_membership(
            scope=record_scope,
            dataset_revision_id=manifest.dataset_revision_id,
        )
        return TrainingReuseKey.from_intent(
            intent=intent,
            dataset_content_sha256=engineered_artifact.reference.content_sha256,
            contract_sha256=calculate_contract_fingerprint(contract),
            split_sha256=calculate_split_fingerprint(manifest, membership),
            training_configuration_sha256=calculate_training_configuration_fingerprint(
                training_config, policy
            ),
            implementation_sha256=self.stores.trainer.implementation_sha256,
        )

    def _find_completed_workflow_entry(
        self,
        *,
        factory_id: UUID,
        scope: ModelScope,
        reused_run: TrainingRunResult,
        reuse_key: TrainingReuseKey,
        contract_sha256: str,
        impl_sha256: str,
        previous_model_version_id: UUID | None,
    ) -> tuple[ModelVersion, FinalEvaluationResult] | None:
        """Locate and verify an already-evaluated ModelVersion for a reused TrainingRunResult."""
        challenger = reused_run.best_challenger
        if challenger is None or challenger.model_reference is None:
            return None
        for entry in self.stores.model_registry.list_versions(scope=scope):
            ver = entry.version
            if (
                entry.evaluation_id is None
                or ver.training_run_id != reused_run.training_run_id
                or ver.split_id != reused_run.development_split.split_id
                or ver.contract_sha256 != contract_sha256
                or ver.implementation_sha256 != impl_sha256
                or ver.previous_model_version_id != previous_model_version_id
                or ver.artifact != challenger.model_reference
            ):
                continue
            evaluation = self.stores.evaluation_registry.get_evaluation(
                factory_id=factory_id,
                evaluation_id=entry.evaluation_id,
            )
            if (
                evaluation.selection.training_run.training_run_id != reused_run.training_run_id
                or evaluation.selection.selection_id != ver.selection_id
                or evaluation.split_manifest.split_id != reused_run.development_split.split_id
                or calculate_training_configuration_fingerprint(
                    reused_run.configuration, evaluation.selection.policy
                )
                != reuse_key.training_configuration_sha256
            ):
                continue
            with self.stores.model_storage.open_verified(
                factory_id=factory_id,
                reference=ver.artifact,
            ):
                pass
            return ver, evaluation
        return None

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
    ) -> TrainingWorkflowResult:
        """Execute readiness -> split -> leakage -> training -> evaluation -> model registry."""
        context = prepared.context
        artifact = prepared.engineered_artifact
        expected_task_id, expected_dataset_id, _, _ = resolve_process_spec(process_id)

        if context.factory_id != factory_id or artifact.metadata.factory_id != factory_id:
            raise ValueError("Prepared waste dataset factory_id does not match request.")
        if context.domain != TEXTILE_DOMAIN_ID or artifact.metadata.domain != TEXTILE_DOMAIN_ID:
            raise ValueError("Prepared waste dataset domain does not match textile.")
        if context.process != process_id or artifact.metadata.process != process_id:
            raise ValueError("Prepared waste dataset process_id does not match request.")
        if context.task_id != expected_task_id or artifact.metadata.task_id != expected_task_id:
            raise ValueError("Prepared waste dataset task_id does not match request.")
        if (
            context.dataset_id != expected_dataset_id
            or artifact.metadata.dataset_id != expected_dataset_id
            or contract.dataset_id != expected_dataset_id
        ):
            raise ValueError("Prepared waste dataset dataset_id does not match request.")
        if (
            context.contract_version != contract.version
            or artifact.metadata.contract_version != contract.version
        ):
            raise ValueError("Prepared waste dataset contract_version does not match contract.")
        if (
            context.target_version != contract.target.version
            or artifact.metadata.target_version != contract.target.version
        ):
            raise ValueError("Prepared waste dataset target_version does not match contract.")
        if context.purpose != DatasetPurpose.TRAINING:
            raise ValueError(
                f"Training requires DatasetPurpose.TRAINING, got '{context.purpose.value}'."
            )
        registered_artifact = self.stores.dataset_registry.get(
            factory_id=factory_id,
            dataset_revision_id=artifact.metadata.revision_id,
        )
        if registered_artifact.metadata.state != DatasetState.ENGINEERED or (
            registered_artifact != artifact
        ):
            raise ValueError(
                "Prepared waste artifact provenance does not match registered ENGINEERED artifact."
            )
        with self.stores.dataset_storage.open_verified(
            factory_id=factory_id,
            reference=registered_artifact.reference,
        ):
            pass

        scope = ModelScope(
            factory_id=factory_id,
            domain=context.domain,
            process=context.process,
            task_id=context.task_id,
        )
        if mode == TrainingMode.RETRAINING:
            if previous_model_version_id is None:
                raise ValueError("Retraining requires a previous_model_version_id.")
            prev_entry = self.stores.model_registry.get(
                scope=scope,
                model_version_id=previous_model_version_id,
            )
            if prev_entry.version.identity.dataset_id != context.dataset_id:
                raise ValueError(
                    "Retraining previous_model_version_id dataset_id mismatch with request."
                )

        readiness = self.stores.readiness_checker.assess(
            context=context,
            artifact=prepared.engineered_artifact,
            contract=contract,
        )
        readiness.require_split_eligibility()

        s_cfg = split_config or build_default_split_configuration(process_id)
        t_cfg = training_config or build_default_training_configuration()
        a_policy = policy or build_default_acceptance_policy().model_copy(
            update={"created_at": context.created_at}
        )

        manifest = self.stores.splitter.split(readiness=readiness, configuration=s_cfg)
        impl_sha256 = self.stores.trainer.implementation_sha256
        contract_sha256 = calculate_contract_fingerprint(contract)

        intent = TrainingIntent(
            context=context,
            mode=mode,
            requested_by=requested_by,
            reason=reason,
            previous_model_version_id=previous_model_version_id,
        )
        reuse_key = self.build_training_reuse_key(
            intent=intent,
            engineered_artifact=prepared.engineered_artifact,
            contract=contract,
            manifest=manifest,
            training_config=t_cfg,
            policy=a_policy,
        )
        reused_run = self.stores.training_registry.find_reusable_result(key=reuse_key)

        if reused_run is not None:
            completed = self._find_completed_workflow_entry(
                factory_id=factory_id,
                scope=scope,
                reused_run=reused_run,
                reuse_key=reuse_key,
                contract_sha256=contract_sha256,
                impl_sha256=impl_sha256,
                previous_model_version_id=previous_model_version_id,
            )
            if completed is not None:
                existing_version, existing_eval = completed
                orig_manifest = existing_eval.split_manifest
                orig_leakage = self.stores.split_registry.find_leakage_validation_for_split(
                    factory_id=factory_id,
                    split_id=orig_manifest.split_id,
                )
                assert orig_leakage is not None
                return TrainingWorkflowResult(
                    readiness=orig_leakage.readiness,
                    split_manifest=orig_manifest,
                    leakage_validation=orig_leakage,
                    authorization=None,
                    training_run=reused_run,
                    selection=existing_eval.selection,
                    evaluation=existing_eval,
                    model_version=existing_version,
                    activated=False,
                    reused=True,
                    reuse_key=reuse_key,
                    reuse_mode="completed_workflow",
                    request_dataset_revision_id=prepared.engineered_artifact.metadata.revision_id,
                    request_execution_id=context.execution_id,
                    promotion_status="completed_workflow_reuse",
                    promotion_reason=(
                        "Completed workflow reused; no lifecycle transition performed."
                    ),
                )

            eval_manifest = self.stores.split_registry.get_split(
                factory_id=factory_id,
                split_id=reused_run.development_split.split_id,
            )
            orig_leakage = self.stores.split_registry.find_leakage_validation_for_split(
                factory_id=factory_id,
                split_id=eval_manifest.split_id,
            )
            assert orig_leakage is not None
            training_run = reused_run
            readiness_out = orig_leakage.readiness
            leakage_out = orig_leakage
            authorization: TrainingAuthorization | None = None
            reused = True
            reuse_mode = "training_result_only"
        else:
            self.stores.split_registry.register_split(factory_id=factory_id, manifest=manifest)
            leakage = self.stores.leakage_validator.validate(readiness=readiness, manifest=manifest)
            leakage.require_training_eligibility()
            self.stores.split_registry.register_leakage_validation(
                factory_id=factory_id, validation=leakage
            )
            authorization = self.stores.split_registry.issue_training_authorization(
                factory_id=factory_id, validation_id=leakage.validation_id
            )
            self.stores.training_registry.register_intent(
                factory_id=factory_id,
                intent=intent,
                contract=contract,
                policy=a_policy,
                implementation_sha256=impl_sha256,
            )
            training_run = self.stores.trainer.train(
                authorization=authorization,
                contract=contract,
                configuration=t_cfg,
                policy=a_policy,
            )
            self.stores.training_registry.register_result(
                factory_id=factory_id, key=reuse_key, result=training_run
            )
            eval_manifest = manifest
            readiness_out = readiness
            leakage_out = leakage
            reused = False
            reuse_mode = "fresh"

        selection = FrozenModelSelection.from_training_run(
            training_run=training_run, policy=a_policy
        )
        evaluator = self.stores.core.create_evaluator(contract)
        evaluation = evaluator.evaluate(selection=selection, manifest=eval_manifest)

        existing_versions = self.stores.model_registry.list_versions(scope=scope)
        next_version_number = (
            max((v.version.version_number for v in existing_versions), default=0) + 1
        )
        selected_result = next(
            r
            for r in training_run.successful_results
            if r.candidate_id == selection.selected_candidate_id
        )
        selected_candidate = next(
            c
            for c in training_run.configuration.candidates
            if c.candidate_id == selection.selected_candidate_id
        )
        assert selected_result.model_reference is not None

        identity = PredictionModelIdentity(
            model_version_id=uuid4(),
            factory_id=factory_id,
            domain=context.domain,
            process=context.process,
            task_id=context.task_id,
            dataset_id=context.dataset_id,
            contract_version=contract.version,
            task_version=context.task_version,
            target_version=contract.target.version,
        )
        version = ModelVersion(
            identity=identity,
            version_number=next_version_number,
            training_run_id=training_run.training_run_id,
            selection_id=selection.selection_id,
            training_dataset_revision_id=eval_manifest.dataset_revision_id,
            split_id=eval_manifest.split_id,
            candidate=selected_candidate,
            artifact=selected_result.model_reference,
            feature_specification=ModelFeatureSpecification(
                feature_names=contract.predictor_names,
                target_name=contract.target.feature.name,
                target_unit=contract.target.feature.unit,
            ),
            contract_sha256=contract_sha256,
            implementation_sha256=impl_sha256,
            previous_model_version_id=previous_model_version_id,
        )
        self.stores.model_registry.register_candidate(scope=scope, version=version)
        entry = self.stores.model_registry.apply_evaluation(
            scope=scope, model_version_id=version.model_version_id, evaluation=evaluation
        )

        activated = False
        promotion_status = "not_requested"
        promotion_reason: str | None = None
        if evaluation.decision != EvaluationDecision.ACCEPTED:
            promotion_status = "candidate_rejected"
            promotion_reason = "Candidate did not pass protected evaluation acceptance policy."
        elif reused:
            if activate_if_accepted:
                promotion_status = "reuse_activation_blocked"
                promotion_reason = (
                    "Reused training results cannot be automatically activated or promoted."
                )
        elif activate_if_accepted:
            active_entry = self.stores.model_registry.get_active(scope=scope)
            if active_entry is None:
                req = ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.FIRST_ACTIVATION,
                    target_model_version_id=entry.version.model_version_id,
                    expected_active_model_version_id=None,
                    requested_by=requested_by,
                    reason=reason,
                    comparison=None,
                )
                self.stores.model_registry.transition(request=req)
                activated = True
                promotion_status = "initially_activated"
                promotion_reason = "Initial accepted model activated with no prior active model."
            else:
                promotion_status = "blocked_no_comparable_evidence"
                promotion_reason = (
                    "Active model replacement is blocked: WP05 lacks authoritative comparable "
                    "active-vs-challenger evaluation evidence (CIR-TEXTILE-004); substituting "
                    "dummy baseline MAE for active-model MAE is prohibited."
                )

        return TrainingWorkflowResult(
            readiness=readiness_out,
            split_manifest=eval_manifest,
            leakage_validation=leakage_out,
            authorization=authorization,
            training_run=training_run,
            selection=selection,
            evaluation=evaluation,
            model_version=version,
            activated=activated,
            reused=reused,
            reuse_key=reuse_key,
            reuse_mode=reuse_mode,
            request_dataset_revision_id=prepared.engineered_artifact.metadata.revision_id,
            request_execution_id=context.execution_id,
            promotion_status=promotion_status,
            promotion_reason=promotion_reason,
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
    ) -> PredictionBatchResult:
        """Prepare prediction CSV and score using the active model with ZERO fitting.

        Note: ``register_lineage`` is historical-lineage-only and has no opt-out effect
        on ``DatasetPurpose.PREDICTION``; mandatory REM02 prediction observation resolution,
        verification, and persistence are unconditionally enforced by
        ``CorePredictionEngine.predict``.
        """
        task_id, _, default_contract, _ = resolve_process_spec(process_id)
        active_contract = contract or default_contract
        scope = ModelScope(
            factory_id=factory_id,
            domain=TEXTILE_DOMAIN_ID,
            process=process_id,
            task_id=task_id,
        )
        active_entry = self.stores.active_model_provider.get_active(scope=scope)
        if active_entry is None:
            raise RuntimeError(
                f"No active model found for factory '{factory_id}' and process '{process_id}'."
            )
        target_model = active_entry.version.identity
        if model_version_id is not None and target_model.model_version_id != model_version_id:
            raise ValueError(
                f"Requested model_version_id '{model_version_id}' is not active "
                f"(active is '{target_model.model_version_id}')."
            )

        prepared = self.ingest_and_prepare(
            factory_id=factory_id,
            process_id=process_id,
            csv_path=csv_path,
            purpose=DatasetPurpose.PREDICTION,
            contract=active_contract,
            register_lineage=register_lineage,
            model_version_id=target_model.model_version_id,
        )
        return self.stores.prediction_engine.predict(
            context=prepared.context,
            artifact=prepared.engineered_artifact,
            contract=active_contract,
            model=target_model,
        )
