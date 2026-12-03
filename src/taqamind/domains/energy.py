"""One Shared Core path for sector Energy preparation and synthetic verification."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from typing import Literal
from uuid import UUID, uuid4, uuid5

from taqamind.core.contracts import (
    ConfirmationStatus,
    DatasetPurpose,
    DomainContract,
    IndustrialTaskContract,
    PlatformModule,
    TargetConfirmation,
)
from taqamind.core.csv_request import build_csv_request
from taqamind.core.feature_engineering import (
    BinaryExpr,
    BinaryOperator,
    ColumnRef,
    DerivedFeatureSpec,
    DeterministicFeatureEngineer,
    UnitScaleExpr,
)
from taqamind.core.interfaces import (
    AcceptancePolicy,
    CandidateConfiguration,
    CandidateRole,
    DatasetArtifact,
    ModelFamily,
    ModelRegistryEntry,
    ModelScope,
    ModelTransitionRequest,
    PipelineContext,
    PredictionBatchResult,
    SplitConfiguration,
    SplitStrategy,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
)
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.validation import ContractSemanticValidator
from taqamind.core.workflow import (
    EvaluatedCandidate,
    MappingApproval,
    TrainingCommand,
    TrainingWorkflowResult,
)


def nameplate_energy_spec(power: str, duration: str) -> DerivedFeatureSpec:
    """Express scenario kWh from active kW, planned hours and supplied utilization."""
    return DerivedFeatureSpec(
        feature_name="theoretical_nameplate_energy_kwh",
        transform=BinaryExpr(
            op=BinaryOperator.MUL,
            left=BinaryExpr(
                op=BinaryOperator.MUL,
                left=ColumnRef(name=power),
                right=ColumnRef(name=duration),
            ),
            right=UnitScaleExpr(operand=ColumnRef(name="planned_utilization_pct"), factor=0.01),
        ),
    )


_SYNTHETIC_ORIGIN_DISCLAIMER = (
    "Synthetic workspace, caller-declared fixture_origin labels, and SHA-256 content hashes "
    "bind exact input bytes within this ephemeral research harness only; declarations and "
    "content hashes do not prove synthetic origin, ephemeral workspaces are not "
    "restart-recoverable, and production handlers must never expose synthetic verification "
    "as industrial training authorization."
)


@dataclass(frozen=True, slots=True)
class SyntheticWorkspaceInfo:
    """Explicit lifecycle and isolation metadata for an ephemeral synthetic Energy workspace."""

    workspace_id: UUID
    workspace_root: Path
    domain_id: str
    measurement_profile: str
    parent_collection_root: Path
    ephemeral: bool = True
    restart_recoverable: bool = False


@dataclass(frozen=True, slots=True)
class SyntheticFixtureProvenance:
    """Declared provenance bound to a prepared synthetic fixture in an ephemeral workspace."""

    origin_declaration: str
    fixture_id: str
    content_sha256: str
    workspace_id: UUID
    declared_by: str
    confirmation_status: ConfirmationStatus
    disclaimer: str


@dataclass(frozen=True, slots=True)
class PreparedEnergyDataset:
    """Verified Energy preparation result and the exact Core request that produced it."""

    task: IndustrialTaskContract
    context: PipelineContext
    raw: DatasetArtifact
    artifact: DatasetArtifact
    mapping: MappingApproval
    fixture_provenance: SyntheticFixtureProvenance | None = None


class EnergyPipelineService:
    """Compose pre-approved Energy declarations with the existing Core authorities."""

    def __init__(
        self,
        *,
        core: CorePlatformServices,
        domain: DomainContract,
        measurement_profile: Literal["iron", "food", "textile"],
        derived_specs: Callable[[str], tuple[DerivedFeatureSpec, ...]],
        forbidden_prediction_columns: tuple[str, ...],
        synthetic_confirmation: TargetConfirmation | None = None,
    ) -> None:
        if measurement_profile == "textile" and synthetic_confirmation is not None:
            raise ValueError("Textile Energy is collection-only.")
        self._collection_core = core
        self._core = core
        self._synthetic_workspace: SyntheticWorkspaceInfo | None = None
        self._synthetic_closed = False
        self._synthetic_disposed = synthetic_confirmation is None
        if synthetic_confirmation is not None:
            if synthetic_confirmation.status != ConfirmationStatus.CONFIRMED:
                raise ValueError(
                    "Synthetic Energy mode requires an explicit CONFIRMED target confirmation."
                )
            workspace_root = Path(mkdtemp(prefix="taqamind-energy-fixture-"))
            self._core = CorePlatformServices.create_local(
                workspace_root,
                raw_csv_policy=core.raw_csv_policy,
                internal_csv_policy=core.internal_csv_policy,
                readiness_policy=core.readiness_policy,
            )
            self._synthetic_workspace = SyntheticWorkspaceInfo(
                workspace_id=uuid4(),
                workspace_root=workspace_root,
                domain_id=domain.domain_id,
                measurement_profile=measurement_profile,
                parent_collection_root=core.root_dir,
            )
        self._domain = domain
        self._profile = measurement_profile
        self._specs = derived_specs
        self._forbidden_prediction_columns = forbidden_prediction_columns
        self._synthetic_confirmation = synthetic_confirmation

    @property
    def synthetic_workspace(self) -> SyntheticWorkspaceInfo | None:
        """Return metadata for the ephemeral synthetic workspace when enabled."""
        return self._synthetic_workspace

    def _require_synthetic_workspace(self) -> SyntheticWorkspaceInfo:
        if self._synthetic_workspace is None or self._synthetic_confirmation is None:
            raise ValueError("Energy task is collection-only in this service.")
        if self._synthetic_closed:
            raise ValueError(
                "Synthetic Energy workspace has been closed and is not restart-recoverable."
            )
        return self._synthetic_workspace

    def close_synthetic_workspace(self) -> bool:
        """Dispose of only the ephemeral synthetic workspace; leave collection intact."""
        if self._synthetic_workspace is None or self._synthetic_disposed:
            return False
        # Close synthetic execution access immediately so failed or partial cleanup blocks
        # further synthetic operations while allowing safe retry until disposal succeeds.
        self._synthetic_closed = True
        root = self._synthetic_workspace.workspace_root
        if root.exists() and root.resolve() != self._collection_core.root_dir.resolve():
            rmtree(root)
        self._synthetic_disposed = True
        return True

    def __enter__(self) -> EnergyPipelineService:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close_synthetic_workspace()

    @property
    def domain(self) -> DomainContract:
        return self._domain

    def _energy_task(self, process_id: str, task_id: str) -> IndustrialTaskContract:
        task = self._domain.get_task(process_id, task_id)
        if task.module != PlatformModule.ENERGY_EFFICIENCY:
            raise ValueError(f"Task '{task_id}' is outside the Energy module.")
        return task

    def _synthetic_task(self, process_id: str, task_id: str) -> IndustrialTaskContract:
        self._require_synthetic_workspace()
        task = self._energy_task(process_id, task_id)
        if self._synthetic_confirmation is None:
            raise ValueError("Energy task is collection-only in this service.")
        contract = task.dataset_contract
        target = contract.target.model_copy(update={"confirmation": self._synthetic_confirmation})
        return task.model_copy(
            update={"dataset_contract": contract.model_copy(update={"target": target})}
        )

    def _services(self, process_id: str, *, collection: bool = False) -> CorePlatformServices:
        core = self._collection_core if collection else self._core
        policy = core.internal_csv_policy
        return replace(
            core,
            mapper=DeterministicColumnMapper(
                core.dataset_storage,
                resource_policy=policy,
                iron_measurements=self._profile == "iron",
                food_measurements=self._profile == "food",
                textile_measurements=self._profile == "textile",
            ),
            validator=ContractSemanticValidator(
                core.dataset_storage,
                resource_policy=policy,
                required_observations=("planned_utilization_pct",),
            ),
            feature_engineer=DeterministicFeatureEngineer(
                core.dataset_storage,
                derived_specs=self._specs(process_id),
                resource_policy=policy,
                allow_missing_optional_dependencies=True,
            ),
        )

    def _prepare(
        self,
        task: IndustrialTaskContract,
        *,
        csv_path: Path,
        factory_id: UUID,
        purpose: DatasetPurpose,
        source_units: dict[str, str] | None,
        fixture_origin: str | None = None,
        fixture_id: str | None = None,
    ) -> PreparedEnergyDataset:
        contract = task.dataset_contract
        collection = purpose == DatasetPurpose.RESEARCH
        provenance: SyntheticFixtureProvenance | None = None
        workspace: SyntheticWorkspaceInfo | None = None
        origin = ""
        if not collection:
            workspace = self._require_synthetic_workspace()
            origin = (fixture_origin or "").strip()
            if not origin:
                raise ValueError("Synthetic fixture preparation requires a non-blank origin.")
        services = self._services(contract.process, collection=collection)
        context, raw, mapping = build_csv_request(
            services,
            csv_path=csv_path,
            factory_id=factory_id,
            task=task,
            contract=contract,
            purpose=purpose,
            approved_by="energy_pipeline" if collection else "energy_synthetic_fixture",
            explicit_source_units=source_units,
            forbidden_input_columns=(
                self._forbidden_prediction_columns if purpose == DatasetPurpose.TRAINING else ()
            ),
        )
        artifact, _ = services.workflow().prepare_dataset(
            context=context, raw_artifact=raw, contract=contract, mapping=mapping
        )
        if workspace is not None and self._synthetic_confirmation is not None:
            resolved_fixture_id = (
                fixture_id.strip()
                if fixture_id is not None
                else f"{contract.process}:{task.task_id}"
            )
            if not resolved_fixture_id:
                raise ValueError("Synthetic fixture preparation requires a non-blank fixture_id.")
            provenance = SyntheticFixtureProvenance(
                origin_declaration=origin,
                fixture_id=resolved_fixture_id,
                content_sha256=raw.reference.content_sha256,
                workspace_id=workspace.workspace_id,
                declared_by=self._synthetic_confirmation.confirmed_by,
                confirmation_status=self._synthetic_confirmation.status,
                disclaimer=_SYNTHETIC_ORIGIN_DISCLAIMER,
            )
        return PreparedEnergyDataset(
            task,
            context,
            raw,
            artifact,
            mapping,
            fixture_provenance=provenance,
        )

    def prepare_collection(
        self,
        *,
        process_id: str,
        task_id: str,
        csv_path: Path,
        factory_id: UUID,
        source_units: dict[str, str] | None = None,
    ) -> PreparedEnergyDataset:
        """Prepare a research input without granting training or scoring authority."""
        return self._prepare(
            self._energy_task(process_id, task_id),
            csv_path=csv_path,
            factory_id=factory_id,
            purpose=DatasetPurpose.RESEARCH,
            source_units=source_units,
        )

    def prepare_synthetic_training(
        self,
        *,
        process_id: str,
        task_id: str,
        csv_path: Path,
        factory_id: UUID,
        source_units: dict[str, str] | None = None,
        fixture_origin: str = "local_synthetic_test_fixture",
        fixture_id: str | None = None,
    ) -> PreparedEnergyDataset:
        """Prepare only an explicitly synthetic verification fixture."""
        return self._prepare(
            self._synthetic_task(process_id, task_id),
            csv_path=csv_path,
            factory_id=factory_id,
            purpose=DatasetPurpose.TRAINING,
            source_units=source_units,
            fixture_origin=fixture_origin,
            fixture_id=fixture_id,
        )

    def train_synthetic(
        self,
        prepared: PreparedEnergyDataset,
        *,
        configuration: TrainingConfiguration | None = None,
        policy: AcceptancePolicy | None = None,
        mode: TrainingMode = TrainingMode.INITIAL,
    ) -> TrainingWorkflowResult:
        """Submit the exact confirmed fixture to the protected Core workflow."""
        workspace = self._require_synthetic_workspace()
        parent = prepared.context
        task = self._synthetic_task(parent.process, parent.task_id)
        if prepared.task != task or parent.purpose != DatasetPurpose.TRAINING:
            raise ValueError("Energy training requires a scoped synthetic training preview.")
        if (
            prepared.fixture_provenance is None
            or prepared.fixture_provenance.workspace_id != workspace.workspace_id
        ):
            raise ValueError("Prepared synthetic fixture belongs to a different workspace.")
        parent.validate_task_contract(task)
        workflow = self._services(parent.process).workflow()
        verified, _ = workflow.prepare_dataset(
            context=parent,
            raw_artifact=prepared.raw,
            contract=task.dataset_contract,
            mapping=prepared.mapping,
        )
        if verified != prepared.artifact:
            raise ValueError("Prepared Energy evidence disagrees with the registered artifact.")
        namespace = uuid5(parent.execution_id, "synthetic-energy-training")
        context = parent.model_copy(update={"execution_id": namespace})
        snapshot = self._core.model_registry.get_active_snapshot(
            scope=self._model_scope(parent.factory_id, task)
        )
        if mode == TrainingMode.RETRAINING and snapshot.entry is None:
            raise ValueError("Energy retraining requires a current active synthetic model.")
        predecessor = (
            snapshot.entry.version.model_version_id
            if mode == TrainingMode.RETRAINING and snapshot.entry is not None
            else None
        )
        if configuration is None:
            default = default_synthetic_training_configuration()
            configuration = default.model_copy(
                update={
                    "configuration_id": uuid5(namespace, "configuration"),
                    "candidates": tuple(
                        candidate.model_copy(
                            update={"candidate_id": uuid5(namespace, f"candidate:{index}")}
                        )
                        for index, candidate in enumerate(default.candidates)
                    ),
                }
            )
        chosen_policy = policy or AcceptancePolicy(
            policy_id=uuid5(namespace, "acceptance"),
            minimum_improvement_pct=1.0,
            justification="Synthetic Energy challenger must improve upon the protected baseline.",
            created_at=parent.created_at,
        )
        return workflow.train(
            TrainingCommand(
                intent=TrainingIntent(
                    context=context,
                    mode=mode,
                    requested_by="energy_synthetic_verification",
                    reason="Explicit engineering verification on synthetic fixture data.",
                    previous_model_version_id=predecessor,
                ),
                raw_artifact=prepared.raw,
                contract=task.dataset_contract,
                mapping=prepared.mapping,
                configuration=configuration,
                policy=chosen_policy,
                split=SplitConfiguration(
                    strategy=SplitStrategy.GROUP_TEMPORAL,
                    train_ratio=0.70,
                    validation_ratio=0.15,
                    test_ratio=0.15,
                    random_seed=42,
                    justification="Preserve accepted Energy group-temporal isolation.",
                ),
                expected_active_generation=snapshot.active_generation if predecessor else None,
            )
        )

    def evaluate_synthetic(
        self, *, factory_id: UUID, process_id: str, task_id: str, training_run_id: UUID
    ) -> EvaluatedCandidate:
        task = self._synthetic_task(process_id, task_id)
        return (
            self._services(process_id)
            .workflow()
            .evaluate_candidate(
                factory_id=factory_id,
                training_run_id=training_run_id,
                contract=task.dataset_contract,
            )
        )

    @staticmethod
    def _model_scope(factory_id: UUID, task: IndustrialTaskContract) -> ModelScope:
        contract = task.dataset_contract
        return ModelScope(
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            task_id=task.task_id,
        )

    def transition_synthetic(self, request: ModelTransitionRequest) -> ModelRegistryEntry:
        task = self._synthetic_task(request.scope.process, request.scope.task_id)
        if request.scope != self._model_scope(request.scope.factory_id, task):
            raise ValueError("Energy transition scope disagrees with the registered task.")
        entry = self._core.model_registry.get(
            scope=request.scope, model_version_id=request.target_model_version_id
        )
        self._require_synthetic_contract(entry, task)
        return self._core.workflow().transition(request)

    @staticmethod
    def _require_synthetic_contract(
        entry: ModelRegistryEntry, task: IndustrialTaskContract
    ) -> None:
        if entry.version.contract_sha256 != calculate_contract_fingerprint(task.dataset_contract):
            raise ValueError("Energy model does not bind the synthetic task contract.")

    def predict_synthetic(
        self,
        *,
        process_id: str,
        task_id: str,
        csv_path: Path,
        factory_id: UUID,
        source_units: dict[str, str] | None = None,
    ) -> PredictionBatchResult:
        task = self._synthetic_task(process_id, task_id)
        active = self._core.model_registry.get_active(scope=self._model_scope(factory_id, task))
        if active is None:
            raise ValueError("No active synthetic Energy model for this factory and task.")
        self._require_synthetic_contract(active, task)
        services = self._services(process_id)
        context, raw, mapping = build_csv_request(
            services,
            csv_path=csv_path,
            factory_id=factory_id,
            task=task,
            contract=task.dataset_contract,
            purpose=DatasetPurpose.PREDICTION,
            approved_by="energy_synthetic_fixture",
            explicit_source_units=source_units,
            model_version_id=active.version.model_version_id,
            reject_post_cutoff=True,
            forbidden_input_columns=self._forbidden_prediction_columns,
        )
        return services.workflow().predict(
            context=context,
            raw_artifact=raw,
            contract=task.dataset_contract,
            mapping=mapping,
            model=active.version.identity,
        )


def default_synthetic_training_configuration() -> TrainingConfiguration:
    """Use the accepted non-rate candidates for an unqualified synthetic demonstration."""
    return TrainingConfiguration(
        random_seed=42,
        candidates=(
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER),
            CandidateConfiguration(
                family=ModelFamily.HIST_GRADIENT_BOOSTING, role=CandidateRole.CHALLENGER
            ),
        ),
        justification="Synthetic Energy verification against a non-rate baseline.",
    )
