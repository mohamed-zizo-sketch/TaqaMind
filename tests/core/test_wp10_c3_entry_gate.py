"""Bounded WP10-C3 entry gate for the shared preparation and training boundaries."""

from uuid import uuid4

import pytest

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces.dataset_registry import RegistryConflictError
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.workflow import MappingApproval
from tests.core.test_wp09_workflow import _command, _raw


@pytest.mark.parametrize("change_split", [False, True])
def test_training_population_binds_preview_to_final_split(tmp_path, change_split):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    context = command.intent.context
    preview = context.model_copy(update={"execution_id": uuid4()})
    engineered, _ = workflow.prepare_dataset(
        context=preview,
        raw_artifact=command.raw_artifact,
        contract=command.contract,
        mapping=command.mapping,
        register_lineage=True,
    )
    basis = workflow.inspect_training_population(
        preview_context=preview,
        engineered_artifact=engineered,
        contract=command.contract,
        split=command.split,
    )
    if change_split:
        altered = command.model_copy(
            update={"split": command.split.model_copy(update={"random_seed": 99})}
        )
        with pytest.raises(RegistryConflictError, match="differs from final training authority"):
            workflow.train(altered, training_population=basis)
        return
    first = workflow.train(command, training_population=basis)
    assert first.run.execution_complete
    assert first.run.provenance.split_id == first.run.development_split.split_id
    replay = workflow.train(command, training_population=basis)
    assert replay.disposition == "replayed" and replay.run == first.run


def test_confirmed_override_binds_units_and_preparation_replay(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    context = command.intent.context
    raw = _raw(
        services,
        context,
        b"run_id,lot_id,run_ts,planned_mass_kg,erp_mass_g,line_code,scrap_kg\n"
        b"R1,LOT1,2026-01-01T00:00:00+00:00,99,20000,L1,5\n",
    )
    approval = MappingApproval(
        approved_by="audit",
        confirmed_source_columns=("erp_mass_g", "scrap_kg"),
        source_units={"erp_mass_g": "g", "scrap_kg": "kg"},
        column_overrides={"erp_mass_g": "planned_mass_kg"},
    )
    options = dict(context=context, raw_artifact=raw, contract=command.contract, mapping=approval)
    first, _ = workflow.prepare_dataset(**options)
    second, _ = workflow.prepare_dataset(**options)
    assert first == second
    with services.dataset_storage.open_verified(
        factory_id=context.factory_id, reference=first.reference
    ) as stream:
        import csv
        from io import TextIOWrapper

        row = next(csv.DictReader(TextIOWrapper(stream, encoding="utf8")))
    assert float(row["planned_mass_kg"]) == 20.0
    changed = approval.model_copy(update={"source_units": {"erp_mass_g": "kg", "scrap_kg": "kg"}})
    with pytest.raises(RegistryConflictError, match="Conflicting payload"):
        workflow.prepare_dataset(**(options | {"mapping": changed}))


@pytest.mark.parametrize(
    ("overrides", "purpose", "error"),
    [
        ({"missing": "planned_mass_kg"}, DatasetPurpose.TRAINING, "source"),
        ({"erp_mass_g": "missing"}, DatasetPurpose.TRAINING, "target"),
        ({"erp_mass_g": "scrap_kg"}, DatasetPurpose.PREDICTION, "target"),
    ],
)
def test_override_rejects_unresolvable_sources_or_targets(tmp_path, overrides, purpose, error):
    services = CorePlatformServices.create_local(tmp_path)
    command = _command(services)
    context = command.intent.context.model_copy(
        update={
            "purpose": purpose,
            "model_version_id": uuid4() if purpose == DatasetPurpose.PREDICTION else None,
        }
    )
    raw = _raw(
        services,
        context,
        b"run_id,lot_id,run_ts,erp_mass_g,line_code,scrap_kg\n"
        b"R1,LOT1,2026-01-01T00:00:00+00:00,20000,L1,5\n",
    )
    approval = MappingApproval(approved_by="audit", column_overrides=overrides)
    with pytest.raises(ValueError, match=f"Column override {error}"):
        services.workflow().prepare_dataset(
            context=context,
            raw_artifact=raw,
            contract=command.contract,
            mapping=approval,
        )


def test_duplicate_override_rejected_in_either_input_order():
    for overrides in ({"a": "target", "b": "target"}, {"b": "target", "a": "target"}):
        with pytest.raises(ValueError, match="distinct canonical columns"):
            MappingApproval(approved_by="audit", column_overrides=overrides)


def test_configuration_policy_is_construction_bound(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    expected = build_preparation_descriptor(services)
    with pytest.raises(AttributeError):
        services.validator._rules = ()
    with pytest.raises(AttributeError):
        services.feature_engineer._allow_missing_optional_dependencies = True
    assert build_preparation_descriptor(services) == expected
