"""Focused functional reconciliation of Textile preparation and completed training reuse."""

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import (
    AcceptancePolicy,
    FrozenModelSelection,
    RecordScope,
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
)
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.interfaces.training_registry import (
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
)
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.mapping.unit_conversion import UnitConverter
from taqamind.core.workflow import TrainingCommand
from taqamind.domains.textile.config import (
    build_default_split_configuration,
    build_default_training_configuration,
)
from taqamind.domains.textile.knitting import generate_synthetic_knitting_training_frame
from taqamind.domains.textile.pipeline import (
    PreparedDatasetResult,
    TextilePipelineService,
    TrainingWorkflowResult,
    resolve_process_spec,
)
from taqamind.domains.textile.weaving import generate_synthetic_weaving_training_frame


def test_equivalent_unit_profiles_reconstruct_without_configuration_drift(tmp_path: Path) -> None:
    service = TextilePipelineService(tmp_path)
    services = service._compose("weaving")
    descriptor = build_preparation_descriptor(services)
    converter = services.mapper._unit_converter
    assert converter._textile_measurements
    with pytest.raises(AttributeError):
        converter._textile_measurements = False
    with pytest.raises(AttributeError):
        services.mapper._unit_converter = UnitConverter()
    assert build_preparation_descriptor(services) == descriptor
    assert build_preparation_descriptor(service._compose("weaving")) == descriptor
    default_mapper = DeterministicColumnMapper(
        services.dataset_storage, resource_policy=services.internal_csv_policy
    )
    default_hash = default_mapper.preparation_descriptor().policy["unit_rules_sha256"]
    assert (
        default_hash
        == UnitConverter.rules_sha256()
        == "982e8f62bc8050218a590e970027039b5da7725d277bd89db575fa0b8cf1db8a"
    )
    assert descriptor.mapper.policy["unit_rules_sha256"] != default_hash


@pytest.mark.parametrize("process", ["weaving", "knitting"])
def test_semantic_retry_preserves_registered_policy_and_effective_reuse_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process: str
) -> None:
    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec(process, use_synthetic_confirmation=True)
    services = service._compose(process)
    workflow = services.workflow()
    source = tmp_path / "training.csv"
    if process == "weaving":
        frame = generate_synthetic_weaving_training_frame(
            num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
        )
        quantity = "planned_beam_length_yds"
    else:
        frame = generate_synthetic_knitting_training_frame(
            num_lots=36, runs_per_lot=3, seed=42, zero_inflation_prob=0.15
        )
        quantity = "planned_qty_kg"
    frame.to_csv(source, index=False)
    factory_id = uuid4()
    prepare_options = dict(
        factory_id=factory_id,
        process_id=process,
        csv_path=source,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    first = service.ingest_and_prepare(**prepare_options)

    configuration = build_default_training_configuration(include_heavy=False)
    split = build_default_split_configuration(process)
    original_policy = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Original acceptance policy",
        created_at=first.context.created_at,
    )
    command = TrainingCommand(
        intent=TrainingIntent(
            context=first.context.model_copy(update={"execution_id": uuid4()}),
            mode=TrainingMode.INITIAL,
            requested_by="regression",
            reason="Verify preserved policy on semantic reuse",
        ),
        raw_artifact=first.raw_artifact,
        contract=contract,
        mapping=first.mapping,
        configuration=configuration,
        policy=original_policy,
        split=split,
    )
    run = workflow.train(command).run
    provenance = run.provenance
    assert provenance is not None
    record_scope = RecordScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        dataset_id=contract.dataset_id,
        identity_namespace="production_record",
    )
    manifest = services.split_registry.get_split(
        factory_id=factory_id, split_id=provenance.split_id
    )
    membership = services.lineage_registry.get_membership(
        scope=record_scope, dataset_revision_id=provenance.dataset_revision_id
    )
    artifact = services.dataset_registry.get(
        factory_id=factory_id, dataset_revision_id=provenance.dataset_revision_id
    )
    key = TrainingReuseKey.from_intent(
        intent=command.intent,
        dataset_content_sha256=artifact.reference.content_sha256,
        contract_sha256=calculate_contract_fingerprint(contract),
        split_sha256=calculate_split_fingerprint(manifest, membership),
        training_configuration_sha256=services.trainer.configuration_fingerprint(
            configuration, original_policy
        ),
        implementation_sha256=services.trainer.implementation_sha256,
        preparation_semantic_sha256=build_preparation_descriptor(services).canonical_sha256,
    )
    assert provenance.contract_sha256 == key.contract_sha256
    assert provenance.training_configuration_sha256 == key.training_configuration_sha256
    assert provenance.implementation_sha256 == key.implementation_sha256
    assert provenance.preparation_semantic_sha256 == key.preparation_semantic_sha256
    registered = services.training_registry
    assert registered.find_reusable_result(key=key) == run
    later = original_policy.model_copy(
        update={
            "policy_id": uuid4(),
            "created_at": original_policy.created_at + timedelta(minutes=5),
            "justification": "Equivalent policy submitted after the original training",
        }
    )
    assert (
        services.trainer.configuration_fingerprint(configuration, later)
        == key.training_configuration_sha256
    )
    with pytest.raises(ValueError, match="Acceptance policy must be defined before training"):
        FrozenModelSelection.from_training_run(training_run=run, policy=later)
    changed_policy = later.model_copy(update={"minimum_improvement_pct": 15.0})
    changed_hash = services.trainer.configuration_fingerprint(configuration, changed_policy)
    assert changed_hash != key.training_configuration_sha256
    assert (
        registered.find_reusable_result(
            key=key.model_copy(update={"training_configuration_sha256": changed_hash})
        )
        is None
    )

    changed_cfg = configuration.model_copy(update={"random_seed": configuration.random_seed + 1})
    changed_cfg_hash = services.trainer.configuration_fingerprint(changed_cfg, original_policy)
    readiness = services.readiness_checker.assess(
        context=command.intent.context, artifact=artifact, contract=contract
    )
    different_split = services.splitter.split(
        readiness=readiness,
        configuration=split.model_copy(update={"random_seed": split.random_seed + 1}),
    )
    different_split_hash = calculate_split_fingerprint(different_split, membership)

    different_source = tmp_path / "different-content.csv"
    frame[quantity] += 5
    frame.to_csv(different_source, index=False)
    different_preview = service.ingest_and_prepare(
        **(prepare_options | {"csv_path": different_source}), register_lineage=False
    )
    for field, changed in (
        ("training_configuration_sha256", changed_cfg_hash),
        ("split_sha256", different_split_hash),
        ("dataset_content_sha256", different_preview.engineered_artifact.reference.content_sha256),
    ):
        assert changed != getattr(key, field)
        assert registered.find_reusable_result(key=key.model_copy(update={field: changed})) is None

    def unexpected_train(*args, **kwargs):
        pytest.fail("A compatible or exact replay must use the original completed run.")

    monkeypatch.setattr(ControlledAutoMLTrainer, "train", unexpected_train)

    def train(prepared: PreparedDatasetResult) -> TrainingWorkflowResult:
        return service.train(
            factory_id=factory_id,
            process_id=process,
            prepared=prepared,
            contract=contract,
            training_config=configuration,
            split_config=split,
            policy=later,
            activate_if_accepted=False,
        )

    compatible = service.ingest_and_prepare(**prepare_options)
    result = train(compatible)
    assert result.reused and result.reuse_mode == "completed_workflow"
    assert result.training_run == run
    assert result.split_manifest == manifest
    assert result.selection.policy == original_policy
    assert result.request_dataset_revision_id == compatible.engineered_artifact.metadata.revision_id
    assert result.request_dataset_revision_id != manifest.dataset_revision_id
    assert result.request_execution_id == compatible.context.execution_id
    assert not result.activated
    replay = train(compatible)
    assert replay.training_run == result.training_run
    assert replay.selection == result.selection
    assert replay.evaluation == result.evaluation
    assert replay.model_version == result.model_version
    assert replay.split_manifest == result.split_manifest
    assert replay.authorization is not None and result.authorization is not None
    assert replay.authorization.leakage_validation_id == result.authorization.leakage_validation_id
    assert replay.request_execution_id == result.request_execution_id
    assert workflow.train(command).run == run
    another = service.ingest_and_prepare(**prepare_options)
    completed = train(another)
    assert completed.training_run == run
    assert completed.selection == result.selection
    assert completed.evaluation == result.evaluation
    assert completed.model_version == result.model_version
    assert completed.selection.policy == original_policy
    scope = result.model_version.scope
    assert services.model_registry.get_active(scope=scope) is None
    assert len(services.model_registry.list_versions(scope=scope)) == 1
    assert services.model_registry.list_transitions(scope=scope) == ()
