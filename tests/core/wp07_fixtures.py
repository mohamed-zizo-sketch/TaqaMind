"""Registered synthetic WP07 training and evaluation fixture."""

from datetime import timedelta
from types import SimpleNamespace

from taqamind.core.automl.data_access import (
    LocalDevelopmentDataProvider,
    LocalProtectedTestDataProvider,
)
from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator
from taqamind.core.interfaces.evaluation import AcceptancePolicy, FrozenModelSelection
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
)


def prepared_evaluation(folder, *, register=True, factory_id=None, prefix=""):
    from tests.core.test_automl_and_evaluation import _setup_split_and_registries

    (
        contract,
        context,
        engineered,
        members,
        manifest,
        auth,
        data,
        models,
        ds,
        lineage,
        splits,
        usage,
        training,
        evaluation,
    ) = _setup_split_and_registries(folder, factory_id=factory_id, prefix=prefix)
    dev = LocalDevelopmentDataProvider(
        partition_root=folder / "dev",
        storage=data,
        dataset_registry=ds,
        lineage_registry=lineage,
        split_registry=splits,
        usage_registry=usage,
    )
    protected = LocalProtectedTestDataProvider(
        partition_root=folder / "test",
        storage=data,
        dataset_registry=ds,
        lineage_registry=lineage,
        split_registry=splits,
        evaluation_registry=evaluation,
    )
    trainer = ControlledAutoMLTrainer(development_data_provider=dev, model_storage=models)
    policy = AcceptancePolicy(
        minimum_improvement_pct=5,
        justification="Synthetic evaluation regression.",
        created_at=context.created_at - timedelta(minutes=1),
    )
    configuration = TrainingConfiguration(
        candidates=(
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER),
        ),
        justification="Synthetic evaluation regression.",
    )
    intent = TrainingIntent(
        context=context,
        mode=TrainingMode.INITIAL,
        requested_by="wp07-regression",
        reason="Registered synthetic authority fixture.",
    )
    if register:
        training.register_intent(
            factory_id=context.factory_id,
            intent=intent,
            policy=policy,
            contract=contract,
            implementation_sha256=trainer.implementation_sha256,
        )
    run = trainer.train(
        authorization=auth, contract=contract, configuration=configuration, policy=policy
    )
    if register:
        key = TrainingReuseKey.from_intent(
            intent=intent,
            dataset_content_sha256=engineered.reference.content_sha256,
            contract_sha256=calculate_contract_fingerprint(contract),
            split_sha256=calculate_split_fingerprint(manifest, members),
            training_configuration_sha256=trainer.configuration_fingerprint(configuration, policy),
            implementation_sha256=trainer.implementation_sha256,
        )
        training.register_result(factory_id=context.factory_id, key=key, result=run)
    selection = FrozenModelSelection.from_training_run(training_run=run, policy=policy)
    evaluator = ProtectedFinalEvaluator(
        contract=contract,
        evaluation_registry=evaluation,
        test_data_provider=protected,
        model_storage=models,
    )
    return SimpleNamespace(
        evaluator=evaluator,
        selection=selection,
        manifest=manifest,
        contract=contract,
        registry=evaluation,
        provider=protected,
        usage=usage,
        members=members,
        models=models,
        factory=context.factory_id,
        context=context,
        training=training,
        dataset=engineered,
    )


def interrupted_evaluation(folder, selection_json, manifest_json, contract_json, phase):
    """Spawn target that dies while owning the operation lease."""
    import os
    from pathlib import Path

    from taqamind.core.automl.training_registry import (
        LocalEvaluationRegistry,
        LocalTrainingRegistry,
    )
    from taqamind.core.contracts.dataset import DatasetContract
    from taqamind.core.interfaces.splitting import SplitManifest
    from taqamind.core.lineage.record_lineage import LocalRecordLineageRegistry
    from taqamind.core.registry.artifact_storage import (
        LocalDatasetArtifactStorage,
        LocalModelArtifactStorage,
    )
    from taqamind.core.registry.dataset_registry import LocalDatasetRegistry
    from taqamind.core.splitting.split_registry import LocalRecordUsageRegistry, LocalSplitRegistry

    root = Path(folder)
    data = LocalDatasetArtifactStorage(root / "ds_storage")
    models = LocalModelArtifactStorage(root / "model_storage")
    datasets = LocalDatasetRegistry(root / "ds_registry", data)
    lineage = LocalRecordLineageRegistry(root / "lineage_registry", dataset_registry=datasets)
    splits = LocalSplitRegistry(root / "split_registry")
    usage = LocalRecordUsageRegistry(root / "usage_registry")
    training = LocalTrainingRegistry(
        root / "training_registry",
        model_storage=models,
        dataset_registry=datasets,
        lineage_registry=lineage,
        split_registry=splits,
    )
    registry = LocalEvaluationRegistry(
        root_dir=root / "eval_registry",
        split_registry=splits,
        usage_registry=usage,
        lineage_registry=lineage,
        training_registry=training,
        dataset_registry=datasets,
    )
    provider = LocalProtectedTestDataProvider(
        partition_root=root / "test",
        storage=data,
        dataset_registry=datasets,
        lineage_registry=lineage,
        split_registry=splits,
        evaluation_registry=registry,
    )
    selection = FrozenModelSelection.model_validate_json(selection_json)
    manifest = SplitManifest.model_validate_json(manifest_json)
    contract = DatasetContract.model_validate_json(contract_json)
    with registry._evaluation_operation(
        selection=selection, manifest=manifest, contract=contract
    ) as operation:
        if phase == "exposed":
            operation.preflight_verified()
            access = provider.prepare(
                reservation=operation.reservation,
                selection=operation.selection,
                contract=contract,
            )
            with provider.open_test(access=access):
                os._exit(72)
        os._exit(71)
