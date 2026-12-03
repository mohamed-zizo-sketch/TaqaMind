"""Regression tests for the actual Textile Waste workflow composition."""

from dataclasses import replace
from uuid import uuid4

import pandas as pd
import pytest

from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.feature_engineering import (
    ColumnRef,
    DerivedFeatureSpec,
    DeterministicFeatureEngineer,
    UnitScaleExpr,
)
from taqamind.core.interfaces.dataset_registry import RegistryConflictError
from taqamind.core.interfaces.execution_policy import resolve_candidate
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    ModelParameter,
)
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.mapping.unit_conversion import InvalidConversionValueError, UnitConverter
from taqamind.domains.textile.pipeline import TextilePipelineService, resolve_process_spec
from taqamind.domains.textile.weaving import generate_synthetic_weaving_training_frame


@pytest.mark.parametrize(
    ("process", "expected"),
    [
        ("weaving", "74970fe126ec5f1c89db13aa3120a915bbe9a220125ff0857ec8640222ed935f"),
        ("knitting", "ddcc82b1d5cf59728759b0d1b607bd9ddd17e14ea6ee9012df25d08aa1f2eb84"),
    ],
)
def test_c1_contract_identity_and_trusted_composition(tmp_path, process, expected):
    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec(process)
    assert calculate_contract_fingerprint(contract) == expected
    left = service._compose(process)
    right = service._compose(process)
    assert left.dataset_registry is right.dataset_registry
    assert type(left.mapper) is DeterministicColumnMapper
    descriptor = build_preparation_descriptor(left)
    assert descriptor == build_preparation_descriptor(right)
    with pytest.raises(TypeError):
        descriptor.mapper.policy["resource_policy"]["max_rows"] = 1


def test_c1_textile_measurement_profile_is_explicit_and_bounded():
    converter = UnitConverter(textile_measurements=True)
    result = converter.convert_series(
        pd.Series([20, pd.NA, 40], dtype="Float64", index=[4, 7, 9]),
        source_unit="Ne",
        canonical_unit="tex",
    )
    assert result.index.tolist() == [4, 7, 9]
    assert result.loc[4] == pytest.approx(29.525)
    assert pd.isna(result.loc[7])
    assert result.loc[9] == pytest.approx(14.7625)
    for invalid in (True, 0, -1, float("inf")):
        with pytest.raises(InvalidConversionValueError):
            converter.convert_series(pd.Series([invalid]), source_unit="Ne", canonical_unit="tex")
    assert UnitConverter().rules_sha256() != converter.effective_rules_sha256()


def test_c1_leaf_subsample_parameter_parity():
    for family, name, valid, invalid in (
        (ModelFamily.RANDOM_FOREST, "min_samples_leaf", (1, 2, 100), (0, -1, 101, True, 1.5)),
        (ModelFamily.XGBOOST, "subsample", (0.01, 0.9, 1.0), (0, -1, 1.1, True)),
    ):

        def candidate(value, family=family, name=name):
            return CandidateConfiguration(
                family=family,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name=name, value=value),),
            )

        for value in valid:
            assert dict(resolve_candidate(candidate(value)).parameters)[name] == value
            assert (
                resolve_candidate(candidate(value)).parameters
                == resolve_candidate(candidate(value)).parameters
            )
        for value in invalid:
            with pytest.raises(ValueError):
                resolve_candidate(candidate(value))


def test_c1_preview_replay_rejects_changed_ast_mapping_and_converter(tmp_path, monkeypatch):
    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec("weaving", use_synthetic_confirmation=True)
    frame = generate_synthetic_weaving_training_frame(num_orders=4, batches_per_order=2, seed=42)
    path = tmp_path / "records.csv"
    frame.to_csv(path, index=False)
    prepared = service.ingest_and_prepare(
        factory_id=uuid4(),
        process_id="weaving",
        csv_path=path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        register_lineage=False,
    )
    options = dict(
        context=prepared.context,
        raw_artifact=prepared.raw_artifact,
        contract=contract,
        mapping=prepared.mapping,
    )
    services = service._compose("weaving")
    artifact, _ = services.workflow().prepare_dataset(**options)
    assert artifact == prepared.engineered_artifact
    monkeypatch.setattr(
        ControlledAutoMLTrainer, "train", lambda *a, **k: pytest.fail("unexpected fit")
    )

    spec = DerivedFeatureSpec(
        "total_thread_density_per_inch",
        transform=UnitScaleExpr(operand=ColumnRef(name="warp_ends_per_inch"), factor=1.0),
    )
    changed = replace(
        services,
        feature_engineer=DeterministicFeatureEngineer(
            services.dataset_storage,
            derived_specs=(spec,),
            resource_policy=services.internal_csv_policy,
        ),
    )
    with pytest.raises(RegistryConflictError, match="Conflicting payload"):
        changed.workflow().prepare_dataset(**options)
    with pytest.raises(RegistryConflictError, match="Conflicting payload"):
        changed_mapping = prepared.mapping.model_copy(
            update={
                "source_units": {**prepared.mapping.source_units, "planned_fabric_length_yds": "m"}
            }
        )
        services.workflow().prepare_dataset(**(options | {"mapping": changed_mapping}))

    with monkeypatch.context() as mutation:
        mutation.setattr(services.mapper._unit_converter, "convert_series", lambda *a, **k: None)
        with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
            services.workflow().prepare_dataset(**options)
    with monkeypatch.context() as mutation:
        mutation.setattr(services.mapper._reader, "_delimiter", ";")
        with pytest.raises(RegistryConflictError, match="Conflicting payload"):
            services.workflow().prepare_dataset(**options)


def test_c1_interrupted_preview_recovers_after_descriptor_publication(tmp_path, monkeypatch):
    from taqamind.core import workflow as workflow_module

    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec("weaving", use_synthetic_confirmation=True)
    frame = generate_synthetic_weaving_training_frame(num_orders=4, batches_per_order=2, seed=41)
    path = tmp_path / "records.csv"
    frame.to_csv(path, index=False)
    prepared = service.ingest_and_prepare(
        factory_id=uuid4(),
        process_id="weaving",
        csv_path=path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        register_lineage=False,
    )
    ctx = prepared.context.model_copy(update={"execution_id": uuid4()})
    wf = service._compose("weaving").workflow()
    options = dict(
        context=ctx, raw_artifact=prepared.raw_artifact, contract=contract, mapping=prepared.mapping
    )
    atomic = workflow_module.atomic_write_text

    def interrupted(destination, contents):
        if destination.suffix == ".request":
            raise OSError("response lost before request publication")
        return atomic(destination, contents)

    with monkeypatch.context() as interruption:
        interruption.setattr(workflow_module, "atomic_write_text", interrupted)
        with pytest.raises(OSError, match="response lost"):
            wf.prepare_dataset(**options)
    assert len(list((tmp_path / "state").rglob(f"{ctx.execution_id}.prep.json"))) == 1
    assert not list((tmp_path / "state").rglob(f"{ctx.execution_id}.request"))
    artifact, _ = wf.prepare_dataset(**options)
    assert (
        artifact.reference.content_sha256 == prepared.engineered_artifact.reference.content_sha256
    )
    assert artifact.metadata.transformation.execution_id == ctx.execution_id


def test_c1_equal_engineered_bytes_do_not_authorize_cross_semantic_reuse(tmp_path):
    from taqamind.core.interfaces import AcceptancePolicy, TrainingIntent, TrainingMode
    from taqamind.core.workflow import TrainingCommand
    from taqamind.domains.textile.config import (
        build_default_split_configuration,
        build_default_training_configuration,
    )

    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, specs = resolve_process_spec("weaving", use_synthetic_confirmation=True)
    frame = generate_synthetic_weaving_training_frame(num_orders=24, batches_per_order=2, seed=42)
    path = tmp_path / "records.csv"
    frame.to_csv(path, index=False)
    prepared = service.ingest_and_prepare(
        factory_id=uuid4(),
        process_id="weaving",
        csv_path=path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        register_lineage=False,
    )
    original = service._compose("weaving")
    spec = specs[0]
    updated = DerivedFeatureSpec(
        spec.feature_name, transform=UnitScaleExpr(operand=spec.transform, factor=1.0)
    )
    alternate = replace(
        original,
        feature_engineer=DeterministicFeatureEngineer(
            original.dataset_storage,
            derived_specs=(updated,),
            resource_policy=original.internal_csv_policy,
        ),
    )
    configuration = build_default_training_configuration(include_heavy=False)
    policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="C1 identity probe")

    def run(services):
        ctx = prepared.context.model_copy(update={"execution_id": uuid4()})
        command = TrainingCommand(
            intent=TrainingIntent(
                context=ctx,
                mode=TrainingMode.INITIAL,
                requested_by="test",
                reason="C1 identity probe",
            ),
            raw_artifact=prepared.raw_artifact,
            contract=contract,
            mapping=prepared.mapping,
            configuration=configuration,
            policy=policy,
            split=build_default_split_configuration("weaving"),
        )
        outcome = services.workflow().train(command)
        artifact = services.dataset_registry.get(
            factory_id=ctx.factory_id,
            dataset_revision_id=outcome.run.provenance.dataset_revision_id,
        )
        return outcome, artifact

    a, artifact_a = run(original)
    b, artifact_b = run(alternate)
    assert artifact_a.reference.content_sha256 == artifact_b.reference.content_sha256
    assert a.disposition == b.disposition == "trained"
    assert a.run.training_run_id != b.run.training_run_id
    assert (
        a.run.provenance.preparation_semantic_sha256 != b.run.provenance.preparation_semantic_sha256
    )


@pytest.mark.parametrize("token", ["not_a_number", "True", "1e-323", "inf"])
def test_c1_invalid_conversion_is_rejected_before_engineering(tmp_path, token):
    from taqamind.core.contracts import PipelineStage
    from taqamind.core.workflow import DatasetPreparationBlocked, MappingApproval

    # Tiny input underflows when converting grams to kilograms.
    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec("knitting", use_synthetic_confirmation=True)
    from taqamind.domains.textile.knitting import generate_synthetic_knitting_training_frame

    frame = generate_synthetic_knitting_training_frame(num_lots=3, runs_per_lot=2, seed=42)
    frame["planned_qty_kg"] = frame["planned_qty_kg"].astype(object)
    frame.loc[0, "planned_qty_kg"] = token
    path = tmp_path / "records.csv"
    frame.to_csv(path, index=False)
    units = {f.name: f.unit for f in contract.all_columns if f.unit and f.name in frame}
    mapping = MappingApproval(
        approved_by="case",
        confirmed_source_columns=tuple(frame.columns),
        source_units={**units, "planned_qty_kg": "g"},
    )
    with pytest.raises(DatasetPreparationBlocked) as exc:
        service.ingest_and_prepare(
            factory_id=uuid4(),
            process_id="knitting",
            csv_path=path,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
            mapping=mapping,
        )
    assert exc.value.result.stage == PipelineStage.COLUMN_MAPPING
    assert exc.value.result.error.code == "UNIT_CONVERSION_FAILED"
    assert exc.value.result.output_artifact is None


def test_c1_int64_conversion_preserves_exact_lexemes():
    converter = UnitConverter(textile_measurements=True)
    result = converter.convert_integer_series(
        pd.Series(["9007199254740993", None]), source_unit="m", canonical_unit="mm"
    )
    assert int(result[0]) == 9007199254740993000
    assert pd.isna(result[1])
    for lexical_or_float in ("1_000", 2.0**53, "9223372036854775808"):
        with pytest.raises(InvalidConversionValueError):
            converter.convert_integer_series(
                pd.Series([lexical_or_float]), source_unit="m", canonical_unit="mm"
            )


def test_c1_training_rejects_foreign_and_modified_preview_before_fit(tmp_path, monkeypatch):
    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec("weaving", use_synthetic_confirmation=True)
    frame = generate_synthetic_weaving_training_frame(num_orders=4, batches_per_order=2, seed=45)
    path = tmp_path / "records.csv"
    frame.to_csv(path, index=False)
    factory = uuid4()
    prepared = service.ingest_and_prepare(
        factory_id=factory,
        process_id="weaving",
        csv_path=path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    monkeypatch.setattr(
        ControlledAutoMLTrainer, "train", lambda *a, **k: pytest.fail("unexpected fit")
    )
    with pytest.raises(ValueError, match="factory_id"):
        service.train(
            factory_id=uuid4(), process_id="weaving", prepared=prepared, contract=contract
        )
    foreign = prepared.context.model_copy(update={"task_id": "knitting_waste_regression"})
    with pytest.raises(ValueError, match="process, task or dataset"):
        service.train(
            factory_id=factory,
            process_id="weaving",
            prepared=replace(prepared, context=foreign),
            contract=contract,
        )
    original = prepared.engineered_artifact
    forged = original.model_copy(
        update={
            "metadata": original.metadata.model_copy(
                update={"row_count": original.metadata.row_count + 1}
            )
        }
    )
    with pytest.raises(RegistryConflictError, match="registered artifact"):
        service.train(
            factory_id=factory,
            process_id="weaving",
            prepared=replace(prepared, engineered_artifact=forged),
            contract=contract,
        )


@pytest.mark.parametrize("artifact_name", ["raw_artifact", "engineered_artifact"])
def test_c1_corrupted_preview_artifact_cannot_fit(tmp_path, monkeypatch, artifact_name):
    from taqamind.core.interfaces.storage import ArtifactIntegrityError

    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec("weaving", use_synthetic_confirmation=True)
    frame = generate_synthetic_weaving_training_frame(num_orders=4, batches_per_order=2, seed=45)
    path = tmp_path / "records.csv"
    frame.to_csv(path, index=False)
    factory = uuid4()
    prepared = service.ingest_and_prepare(
        factory_id=factory,
        process_id="weaving",
        csv_path=path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    reference = getattr(prepared, artifact_name).reference
    stored_path = tmp_path / "state" / "dataset_storage" / reference.storage_key
    raw = stored_path.read_bytes()
    stored_path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
    monkeypatch.setattr(
        ControlledAutoMLTrainer, "train", lambda *a, **k: pytest.fail("unexpected fit")
    )
    failure = RegistryConflictError if artifact_name == "raw_artifact" else ArtifactIntegrityError
    with pytest.raises(failure, match="SHA-256"):
        service.train(
            factory_id=factory, process_id="weaving", prepared=prepared, contract=contract
        )


def test_c1_approved_ne_is_converted_before_knitting_tightness(tmp_path):
    from taqamind.core.workflow import MappingApproval
    from taqamind.domains.textile.knitting import generate_synthetic_knitting_training_frame

    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec("knitting", use_synthetic_confirmation=True)
    rows = generate_synthetic_knitting_training_frame(num_lots=3, runs_per_lot=2, seed=42)
    rows["yarn_count_tex_1"] = 20
    source = tmp_path / "count.csv"
    rows.to_csv(source, index=False)
    factory = uuid4()
    canonical = {f.name: f.unit for f in contract.all_columns if f.unit and f.name in rows}
    approval = MappingApproval(
        approved_by="unit acceptance",
        confirmed_source_columns=tuple(rows.columns),
        source_units={**canonical, "yarn_count_tex_1": "Ne"},
    )
    result = service.ingest_and_prepare(
        factory_id=factory,
        process_id="knitting",
        csv_path=source,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        mapping=approval,
    )
    with service.stores.dataset_storage.open_verified(
        factory_id=factory, reference=result.engineered_artifact.reference
    ) as stream:
        engineered = pd.read_csv(stream)
    assert engineered["yarn_count_tex_1"].to_list() == pytest.approx([29.525] * len(rows))
    assert engineered["knitting_tightness_factor"].to_list() == pytest.approx(
        (29.525**0.5 / (rows["stitch_length_mm"] / 10)).to_list()
    )


@pytest.mark.parametrize("process", ["weaving", "knitting"])
def test_c1_retraining_preserves_pinned_active_model(tmp_path, process):
    from taqamind.core.interfaces import AcceptancePolicy, ModelStatus, TrainingMode
    from taqamind.domains.textile.config import build_default_training_configuration
    from taqamind.domains.textile.knitting import generate_synthetic_knitting_training_frame

    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec(process, use_synthetic_confirmation=True)
    factory = uuid4()

    def train(seed, prefix, predecessor=None):
        if process == "weaving":
            frame = generate_synthetic_weaving_training_frame(
                num_orders=28, batches_per_order=3, seed=seed, zero_inflation_prob=0.25
            )
            keys = ("batch_record_id", "order_id")
        else:
            frame = generate_synthetic_knitting_training_frame(
                num_lots=36, runs_per_lot=3, seed=seed, zero_inflation_prob=0.15
            )
            keys = ("run_id", "order_lot_id")
        for key in keys:
            frame[key] = prefix + frame[key].astype(str)
        path = tmp_path / f"{prefix}.csv"
        frame.to_csv(path, index=False)
        if predecessor is not None:
            import hashlib

            lineage_root = tmp_path / "state" / "lineage_registry"

            def historical_files():
                return {
                    f.relative_to(lineage_root): hashlib.sha256(f.read_bytes()).hexdigest()
                    for f in lineage_root.rglob("*.json")
                    if "prediction_observations" not in f.relative_to(lineage_root).parts
                }

            before_prediction = historical_files()
            forecast = tmp_path / f"{prefix}-forecast.csv"
            frame.head(6).drop(columns=[contract.target.feature.name]).to_csv(forecast, index=False)
            prospective = service.predict(
                factory_id=factory, process_id=process, csv_path=forecast, contract=contract
            )
            assert prospective.successful_count == 6
            assert historical_files() == before_prediction
        policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification=prefix)
        prepared = service.ingest_and_prepare(
            factory_id=factory,
            process_id=process,
            csv_path=path,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )
        assert prepared.lineage_summary is not None
        assert prepared.lineage_summary.new_records == len(frame)
        return service.train(
            factory_id=factory,
            process_id=process,
            prepared=prepared,
            contract=contract,
            training_config=build_default_training_configuration(include_heavy=False),
            policy=policy,
            mode=TrainingMode.INITIAL if predecessor is None else TrainingMode.RETRAINING,
            previous_model_version_id=predecessor,
            activate_if_accepted=True,
        )

    initial = train(42, "base")
    version = initial.model_version
    assert initial.activated
    registry = service.stores.model_registry
    before = registry.get_active_snapshot(scope=version.scope)
    challenger = train(77, "challenger", version.model_version_id)
    assert not challenger.activated
    assert registry.get_active_snapshot(scope=version.scope) == before
    assert challenger.model_version.previous_model_version_id == version.model_version_id
    candidate = registry.get(
        scope=version.scope, model_version_id=challenger.model_version.model_version_id
    )
    assert candidate.status in {ModelStatus.VALIDATED, ModelStatus.REJECTED}
    assert challenger.evaluation.evidence is not None
    assert len(registry.list_versions(scope=version.scope)) == 2
