"""Unified Core ML pipeline orchestrator wiring P1.1-P1.8 components."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from taqamind.core.automl import (
    ControlledAutoMLTrainer,
    LocalDevelopmentDataProvider,
    LocalEvaluationRegistry,
    LocalProtectedTestDataProvider,
    LocalTrainingRegistry,
)
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.ingestion import CsvDataIngestion
from taqamind.core.ingestion.resource_policy import (
    DEFAULT_INTERNAL_CSV_POLICY,
    DEFAULT_RAW_CSV_POLICY,
    CsvResourcePolicy,
)
from taqamind.core.lineage import LocalRecordLineageRegistry, RecordMembershipBuilder
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.prediction import CorePredictionEngine, LocalActiveModelProvider
from taqamind.core.preprocessing import ContractDataCleaner
from taqamind.core.profiling import PandasDataProfiler
from taqamind.core.readiness import CoreTrainingReadinessChecker, TrainingReadinessPolicy
from taqamind.core.registry import (
    LocalDatasetArtifactStorage,
    LocalDatasetRegistry,
    LocalModelArtifactStorage,
    LocalModelRegistry,
)
from taqamind.core.splitting import (
    CoreDatasetSplitter,
    CoreLeakageValidator,
    LocalRecordUsageRegistry,
    LocalSplitRegistry,
)
from taqamind.core.validation import ContractSemanticValidator
from taqamind.core.workflow import CorePipelineWorkflow


@dataclass(frozen=True, slots=True)
class CorePlatformServices:
    """Injectable bundle of all Shared Core local storage, registries, and ML engines."""

    root_dir: Path
    dataset_storage: LocalDatasetArtifactStorage
    model_storage: LocalModelArtifactStorage
    dataset_registry: LocalDatasetRegistry
    lineage_registry: LocalRecordLineageRegistry
    split_registry: LocalSplitRegistry
    usage_registry: LocalRecordUsageRegistry
    training_registry: LocalTrainingRegistry
    evaluation_registry: LocalEvaluationRegistry
    model_registry: LocalModelRegistry
    ingestion: CsvDataIngestion
    profiler: PandasDataProfiler
    mapper: DeterministicColumnMapper
    validator: ContractSemanticValidator
    cleaner: ContractDataCleaner
    feature_engineer: DeterministicFeatureEngineer
    membership_builder: RecordMembershipBuilder
    readiness_checker: CoreTrainingReadinessChecker
    splitter: CoreDatasetSplitter
    leakage_validator: CoreLeakageValidator
    development_data_provider: LocalDevelopmentDataProvider
    protected_test_data_provider: LocalProtectedTestDataProvider
    trainer: ControlledAutoMLTrainer
    active_model_provider: LocalActiveModelProvider
    prediction_engine: CorePredictionEngine
    internal_csv_policy: CsvResourcePolicy = DEFAULT_INTERNAL_CSV_POLICY
    raw_csv_policy: CsvResourcePolicy = DEFAULT_RAW_CSV_POLICY
    readiness_policy: TrainingReadinessPolicy = TrainingReadinessPolicy()

    @classmethod
    def create_local(
        cls,
        root_dir: Path,
        *,
        raw_csv_policy: CsvResourcePolicy = DEFAULT_RAW_CSV_POLICY,
        internal_csv_policy: CsvResourcePolicy = DEFAULT_INTERNAL_CSV_POLICY,
        readiness_policy: TrainingReadinessPolicy | None = None,
    ) -> CorePlatformServices:
        """Construct a complete factory-isolated local Core platform stack under root_dir."""
        root = Path(root_dir)
        dataset_storage = LocalDatasetArtifactStorage(root / "dataset_storage")
        model_storage = LocalModelArtifactStorage(root / "model_storage")
        dataset_registry = LocalDatasetRegistry(root / "dataset_registry", dataset_storage)
        lineage_registry = LocalRecordLineageRegistry(
            root / "lineage_registry",
            dataset_registry=dataset_registry,
        )
        split_registry = LocalSplitRegistry(root / "split_registry")
        usage_registry = LocalRecordUsageRegistry(root / "usage_registry")
        model_lookup = LocalModelRegistry(
            root_dir=root / "model_registry",
            model_storage=model_storage,
        )
        training_registry = LocalTrainingRegistry(
            root / "training_registry",
            model_storage=model_storage,
            dataset_registry=dataset_registry,
            lineage_registry=lineage_registry,
            split_registry=split_registry,
            model_registry=model_lookup,
            require_current_preprocessing=True,
        )
        evaluation_registry = LocalEvaluationRegistry(
            root_dir=root / "evaluation_registry",
            split_registry=split_registry,
            usage_registry=usage_registry,
            lineage_registry=lineage_registry,
            training_registry=training_registry,
            dataset_registry=dataset_registry,
        )
        model_registry = LocalModelRegistry(
            root_dir=root / "model_registry",
            model_storage=model_storage,
            evaluation_registry=evaluation_registry,
            training_registry=training_registry,
        )
        development_data_provider = LocalDevelopmentDataProvider(
            partition_root=root / "dev_partitions",
            resource_policy=internal_csv_policy,
            storage=dataset_storage,
            dataset_registry=dataset_registry,
            lineage_registry=lineage_registry,
            split_registry=split_registry,
            usage_registry=usage_registry,
        )
        protected_test_data_provider = LocalProtectedTestDataProvider(
            partition_root=root / "test_partitions",
            resource_policy=internal_csv_policy,
            storage=dataset_storage,
            dataset_registry=dataset_registry,
            lineage_registry=lineage_registry,
            split_registry=split_registry,
            evaluation_registry=evaluation_registry,
        )
        active_model_provider = LocalActiveModelProvider(
            model_registry=model_registry,
            model_storage=model_storage,
        )
        membership_builder = RecordMembershipBuilder(
            dataset_storage,
            lineage_registry,
            dataset_registry=dataset_registry,
            resource_policy=internal_csv_policy,
        )
        return cls(
            root_dir=root,
            dataset_storage=dataset_storage,
            model_storage=model_storage,
            dataset_registry=dataset_registry,
            lineage_registry=lineage_registry,
            split_registry=split_registry,
            usage_registry=usage_registry,
            training_registry=training_registry,
            evaluation_registry=evaluation_registry,
            model_registry=model_registry,
            ingestion=CsvDataIngestion(dataset_storage, resource_policy=raw_csv_policy),
            profiler=PandasDataProfiler(dataset_storage, resource_policy=internal_csv_policy),
            mapper=DeterministicColumnMapper(dataset_storage, resource_policy=internal_csv_policy),
            validator=ContractSemanticValidator(
                dataset_storage, resource_policy=internal_csv_policy
            ),
            cleaner=ContractDataCleaner(dataset_storage, resource_policy=internal_csv_policy),
            feature_engineer=DeterministicFeatureEngineer(
                dataset_storage, resource_policy=internal_csv_policy
            ),
            membership_builder=membership_builder,
            readiness_checker=CoreTrainingReadinessChecker(
                dataset_storage,
                lineage_registry,
                policy=readiness_policy,
                resource_policy=internal_csv_policy,
            ),
            splitter=CoreDatasetSplitter(
                dataset_storage, lineage_registry, resource_policy=internal_csv_policy
            ),
            leakage_validator=CoreLeakageValidator(
                dataset_storage,
                lineage_registry,
                usage_registry,
                readiness_policy=readiness_policy,
                resource_policy=internal_csv_policy,
            ),
            development_data_provider=development_data_provider,
            protected_test_data_provider=protected_test_data_provider,
            trainer=ControlledAutoMLTrainer(
                development_data_provider=development_data_provider,
                model_storage=model_storage,
                resource_policy=internal_csv_policy,
            ),
            active_model_provider=active_model_provider,
            internal_csv_policy=internal_csv_policy,
            raw_csv_policy=raw_csv_policy,
            readiness_policy=readiness_policy or TrainingReadinessPolicy(),
            prediction_engine=CorePredictionEngine(
                active_model_provider=active_model_provider,
                dataset_storage=dataset_storage,
                lineage_registry=lineage_registry,
                dataset_registry=dataset_registry,
                membership_builder=membership_builder,
                resource_policy=internal_csv_policy,
            ),
        )

    def workflow(self) -> CorePipelineWorkflow:
        """Create the Shared Core workflow over these existing local authorities."""
        return CorePipelineWorkflow(self)

    def create_evaluator(self, contract) -> ProtectedFinalEvaluator:
        """Create a contract-bound ProtectedFinalEvaluator."""
        return ProtectedFinalEvaluator(
            contract=contract,
            evaluation_registry=self.evaluation_registry,
            test_data_provider=self.protected_test_data_provider,
            resource_policy=self.internal_csv_policy,
            model_storage=self.model_storage,
            model_registry=self.model_registry,
        )


__all__ = ["CorePlatformServices"]
