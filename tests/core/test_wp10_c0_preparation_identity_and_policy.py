"""WP10-C0 regression, mutation, recovery, security, and policy tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core import workflow as wf_mod
from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetContract, DatasetPurpose, FeatureOrigin
from taqamind.core.feature_engineering import DerivedFeatureSpec, DeterministicFeatureEngineer
from taqamind.core.feature_engineering.row_local import (
    BinaryExpr,
    BinaryOperator,
    ColumnRef,
    ConstantValue,
    DatetimePart,
    DatetimePartExpr,
    SqrtExpr,
    UnitScaleExpr,
    WhereExpr,
)
from taqamind.core.ingestion.csv_ingestion import CsvDataIngestion
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.dataset import DatasetState
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.execution_policy import execution_plan, resolve_candidate
from taqamind.core.interfaces.model_registry import (
    ModelTransitionAction,
    ModelTransitionRequest,
    build_promotion_comparison_from_evaluation,
)
from taqamind.core.interfaces.preparation_identity import (
    PREPARATION_SCHEMA_VERSION,
    PreparationSemanticDescriptor,
    PreparationStageDescriptor,
    _resolve_trusted_stage_descriptor,
    build_preparation_descriptor,
)
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    ModelParameter,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    calculate_current_configuration_fingerprint,
)
from taqamind.core.mapping.column_mapper import DeterministicColumnMapper
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.prediction import prediction_engine as pred_mod
from taqamind.core.workflow import (
    DatasetPreparationBlocked,
    MappingApproval,
    _identity,
    _record_scope,
)
from tests.core import test_wp09_workflow as fixture


class ForeignSelfDeclaredMapper:
    """Unrelated component impersonating a trusted mapper descriptor."""

    def __init__(self, inner: DeterministicColumnMapper) -> None:
        self._inner = inner

    def propose_mapping(self, *, context, artifact, contract):
        return self._inner.propose_mapping(context=context, artifact=artifact, contract=contract)

    def apply_mapping(self, *, context, artifact, contract, mapping):
        return self._inner.apply_mapping(
            context=context, artifact=artifact, contract=contract, mapping=mapping
        )

    def preparation_descriptor(self):
        return self._inner.preparation_descriptor()


class SelfDeclaredMapperSubclass(DeterministicColumnMapper):
    """Behavior-altering subclass attempting self-declared trust."""

    def preparation_descriptor(self) -> PreparationStageDescriptor:
        return super().preparation_descriptor()

    def apply_mapping(self, *, context, artifact, contract, mapping):
        return super().apply_mapping(
            context=context, artifact=artifact, contract=contract, mapping=mapping
        )


def _derived_setup(base: CorePlatformServices, *, mult: int = 1, transform=None, mapper=None):
    cmd = fixture._command(base)
    parent = next(f for f in cmd.contract.features if f.name == "planned_mass_kg")
    derived = parent.model_copy(
        update={
            "name": "adjusted_mass_kg",
            "origin": FeatureOrigin.DERIVED,
            "derived_from": ("planned_mass_kg",),
            "required": True,
            "nullable": False,
        }
    )
    contract = DatasetContract.model_validate(
        cmd.contract.model_dump() | {"features": tuple(cmd.contract.features) + (derived,)}
    )
    cmd = cmd.model_copy(update={"contract": contract})
    spec = DerivedFeatureSpec(
        "adjusted_mass_kg",
        transform=transform
        or BinaryExpr(
            op=BinaryOperator.MUL,
            left=ColumnRef(name="planned_mass_kg"),
            right=ConstantValue(value=mult),
        ),
    )
    eng = DeterministicFeatureEngineer(
        base.dataset_storage,
        derived_specs=(spec,),
        resource_policy=base.internal_csv_policy,
    )
    svc = replace(base, feature_engineer=eng, mapper=mapper or base.mapper)
    return svc, cmd, spec


def _pred_inputs(base: CorePlatformServices, cmd, model_version_id, *, row_mass: int = 200):
    p_bytes = (
        f"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
        f"P1,LOT_P1,2026-08-01T00:00:00+00:00,{row_mass},L1\n"
    ).encode()
    p_ctx = cmd.intent.context.model_copy(
        update={
            "purpose": DatasetPurpose.PREDICTION,
            "dataset_revision_id": uuid4(),
            "execution_id": uuid4(),
            "model_version_id": model_version_id,
        }
    )
    p_map = MappingApproval(
        approved_by="audit",
        confirmed_source_columns=("run_id", "lot_id", "run_ts", "planned_mass_kg", "line_code"),
        source_units={"planned_mass_kg": "kg"},
    )
    p_raw = fixture._raw(base, p_ctx, p_bytes)
    return p_ctx, p_raw, p_map, p_bytes


def test_canonical_preparation_identity_mutations_and_trust_boundaries(tmp_path: Path) -> None:
    svc_a = CorePlatformServices.create_local(tmp_path / "a")
    svc_b = CorePlatformServices.create_local(tmp_path / "b")
    desc_a = build_preparation_descriptor(svc_a)
    desc_b = build_preparation_descriptor(svc_b)
    assert desc_a.schema_version == PREPARATION_SCHEMA_VERSION
    assert desc_a == desc_b
    assert desc_a.canonical_sha256 == desc_b.canonical_sha256

    # AST constant, operator, and spec-order mutations all change semantic identity.
    s1, _, _ = _derived_setup(svc_a, mult=1)
    s2, _, _ = _derived_setup(svc_a, mult=2)
    s_add, _, _ = _derived_setup(
        svc_a,
        transform=BinaryExpr(
            op=BinaryOperator.ADD,
            left=ColumnRef(name="planned_mass_kg"),
            right=ConstantValue(value=1),
        ),
    )
    h1 = build_preparation_descriptor(s1).canonical_sha256
    h2 = build_preparation_descriptor(s2).canonical_sha256
    h_add = build_preparation_descriptor(s_add).canonical_sha256
    assert len({h1, h2, h_add}) == 3

    spec_x = DerivedFeatureSpec(
        "adjusted_mass_kg",
        transform=BinaryExpr(
            op=BinaryOperator.MUL,
            left=ColumnRef(name="planned_mass_kg"),
            right=ConstantValue(value=1),
        ),
    )
    spec_y = DerivedFeatureSpec(
        "double_mass_kg",
        transform=BinaryExpr(
            op=BinaryOperator.MUL,
            left=ColumnRef(name="planned_mass_kg"),
            right=ConstantValue(value=2),
        ),
    )
    eng_xy = DeterministicFeatureEngineer(
        svc_a.dataset_storage,
        derived_specs=(spec_x, spec_y),
        resource_policy=svc_a.internal_csv_policy,
    )
    eng_yx = DeterministicFeatureEngineer(
        svc_a.dataset_storage,
        derived_specs=(spec_y, spec_x),
        resource_policy=svc_a.internal_csv_policy,
    )
    assert (
        build_preparation_descriptor(replace(svc_a, feature_engineer=eng_xy)).canonical_sha256
        != build_preparation_descriptor(replace(svc_a, feature_engineer=eng_yx)).canonical_sha256
    )

    # Approved Core mapper policy and parser policy mutations change identity cleanly.
    alt_map = DeterministicColumnMapper(
        svc_a.dataset_storage,
        implementation_version="0.4.1",
        resource_policy=replace(svc_a.internal_csv_policy, max_rows=5000),
    )
    assert build_preparation_descriptor(replace(s1, mapper=alt_map)).canonical_sha256 != h1
    diff_ing = CsvDataIngestion(
        svc_a.dataset_storage, delimiter=";", resource_policy=svc_a.raw_csv_policy
    )
    assert build_preparation_descriptor(replace(s1, ingestion=diff_ing)).canonical_sha256 != h1

    # Untrusted components, self-declared impersonations, & arbitrary callables fail closed.
    with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
        build_preparation_descriptor(
            replace(svc_a, mapper=ForeignSelfDeclaredMapper(svc_a.mapper))  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
        build_preparation_descriptor(
            replace(
                svc_a,
                mapper=SelfDeclaredMapperSubclass(
                    svc_a.dataset_storage, resource_policy=svc_a.internal_csv_policy
                ),
            )
        )

    with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
        build_preparation_descriptor(replace(svc_a, mapper=object()))

    callable_spec = DerivedFeatureSpec(
        "adjusted_mass_kg", compute=lambda df: df["planned_mass_kg"] * 2
    )
    callable_eng = DeterministicFeatureEngineer(
        svc_a.dataset_storage,
        derived_specs=(callable_spec,),
        allow_unverified_callbacks=True,
        resource_policy=svc_a.internal_csv_policy,
    )
    with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
        build_preparation_descriptor(replace(svc_a, feature_engineer=callable_eng))


def test_replay_safe_composition_reuse_and_model_prediction_compatibility(tmp_path: Path) -> None:
    base = CorePlatformServices.create_local(tmp_path)
    first, cmd, spec1 = _derived_setup(base, mult=1)
    second, _, spec2 = _derived_setup(base, mult=2)
    equiv, _, _ = _derived_setup(base, mult=1)
    alt_map = replace(
        first,
        mapper=DeterministicColumnMapper(
            base.dataset_storage,
            implementation_version="0.4.1",
            resource_policy=replace(base.internal_csv_policy, max_rows=5000),
        ),
    )
    mass = ColumnRef(name="planned_mass_kg")
    coincident = WhereExpr(
        condition=BinaryExpr(op=BinaryOperator.GT, left=mass, right=ConstantValue(value=500)),
        when_true=spec2.transform,
        when_false=spec1.transform,
    )
    coinc_svc, _, _ = _derived_setup(base, transform=coincident)

    with base.dataset_storage.open_verified(
        factory_id=cmd.intent.context.factory_id, reference=cmd.raw_artifact.reference
    ) as fh:
        raw_bytes = fh.read()

    # 1. Initial train & exact replay
    r_init = first.workflow().train(cmd)
    assert r_init.disposition == "trained"
    with patch.object(
        ControlledAutoMLTrainer, "train", side_effect=AssertionError("unexpected fit")
    ):
        assert first.workflow().train(cmd).disposition == "replayed"
        assert equiv.workflow().train(cmd).disposition == "replayed"
        # Same execution ID with changed AST or changed mapper must conflict before stage/trainer.
        with pytest.raises(RegistryConflictError, match="Conflicting payload"):
            second.workflow().train(cmd)
        with pytest.raises(RegistryConflictError, match="Conflicting payload"):
            alt_map.workflow().train(cmd)

    # 2. Fresh execution with different AST producing coincident training bytes must NOT reuse!
    ctx_d = cmd.intent.context.model_copy(
        update={"execution_id": uuid4(), "dataset_revision_id": uuid4()}
    )
    cmd_d = cmd.model_copy(
        update={
            "intent": cmd.intent.model_copy(update={"context": ctx_d}),
            "raw_artifact": fixture._raw(base, ctx_d, raw_bytes),
        }
    )
    r_coinc = coinc_svc.workflow().train(cmd_d)
    assert r_coinc.disposition == "trained"
    assert r_coinc.run.training_run_id != r_init.run.training_run_id

    # 3. Fresh execution with incompatible approved unit fails semantic validation.
    ctx_e = cmd.intent.context.model_copy(
        update={"execution_id": uuid4(), "dataset_revision_id": uuid4()}
    )
    bad_mapping = cmd.mapping.model_copy(
        update={"source_units": {**cmd.mapping.source_units, "planned_mass_kg": "g"}}
    )
    cmd_e = cmd.model_copy(
        update={
            "intent": cmd.intent.model_copy(update={"context": ctx_e}),
            "raw_artifact": fixture._raw(base, ctx_e, raw_bytes),
            "mapping": bad_mapping,
        }
    )
    with pytest.raises(DatasetPreparationBlocked):
        first.workflow().train(cmd_e)

    # 4. Model evaluation, activation, and prediction compatibility gates.
    ev = fixture._evaluate(first.workflow(), cmd, r_init.run)
    assert (
        ev.entry.version.preparation_semantic_sha256
        == build_preparation_descriptor(first).canonical_sha256
    )
    act = first.workflow().transition(
        ModelTransitionRequest(
            scope=ev.entry.version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=ev.entry.version.model_version_id,
            requested_by="audit",
            reason="c0_pred_test",
        )
    )
    p_ctx, p_raw, p_map, p_bytes = _pred_inputs(base, cmd, act.version.model_version_id)
    with patch.object(
        ControlledAutoMLTrainer, "train", side_effect=AssertionError("no fit on predict")
    ):
        p1 = first.workflow().predict(
            context=p_ctx,
            raw_artifact=p_raw,
            contract=cmd.contract,
            mapping=p_map,
            model=act.version.identity,
        )
        p_equiv = equiv.workflow().predict(
            context=p_ctx,
            raw_artifact=p_raw,
            contract=cmd.contract,
            mapping=p_map,
            model=act.version.identity,
        )
        assert p1.predictions == p_equiv.predictions
        # Same execution ID with changed AST -> conflict before scoring
        with pytest.raises(RegistryConflictError, match="Conflicting payload"):
            second.workflow().predict(
                context=p_ctx,
                raw_artifact=p_raw,
                contract=cmd.contract,
                mapping=p_map,
                model=act.version.identity,
            )
        # Fresh execution ID with changed AST -> rejected BEFORE scoring against v1 model!
        p_ctx2 = p_ctx.model_copy(update={"execution_id": uuid4(), "dataset_revision_id": uuid4()})
        p_raw2 = fixture._raw(base, p_ctx2, p_bytes)
        with pytest.raises(DataAccessDeniedError, match="PREDICTION_PREPARATION_INCOMPATIBLE"):
            second.workflow().predict(
                context=p_ctx2,
                raw_artifact=p_raw2,
                contract=cmd.contract,
                mapping=p_map,
                model=act.version.identity,
            )

    # 5. Tampered .prep.json descriptor fails closed on replay.
    req_path = first.workflow()._execution_file(cmd.intent.context)
    prep_path = req_path.with_suffix(".prep.json")
    orig_prep = prep_path.read_text(encoding="utf-8")
    tampered_desc = PreparationSemanticDescriptor.model_validate_json(orig_prep).model_dump(
        mode="json"
    )
    tampered_desc["ingestion"]["implementation_version"] = "9.9.9"
    prep_path.write_text(
        PreparationSemanticDescriptor.model_validate(tampered_desc).canonical_json, encoding="utf-8"
    )
    with pytest.raises(RegistryConsistencyError, match="preparation descriptor"):
        first.workflow().train(cmd)
    prep_path.write_text(orig_prep, encoding="utf-8")


def test_historical_compatibility_legacy_receipts_and_promotion_upgrade(tmp_path: Path) -> None:
    base = CorePlatformServices.create_local(tmp_path)
    first, cmd, _ = _derived_setup(base, mult=1)
    second, _, _ = _derived_setup(base, mult=2)

    r1 = first.workflow().train(cmd)
    ev1 = fixture._evaluate(first.workflow(), cmd, r1.run)
    v1 = ev1.entry.version.model_version_id
    first.workflow().transition(
        ModelTransitionRequest(
            scope=ev1.entry.version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1,
            requested_by="audit",
            reason="v1_active",
        )
    )

    # Caller cannot strip or forge preparation_semantic_sha256 on registration or reuse keys.
    bad_version = ev1.entry.version.model_copy(
        update={
            "identity": ev1.entry.version.identity.model_copy(update={"model_version_id": uuid4()}),
            "preparation_semantic_sha256": "f" * 64,
        }
    )
    with pytest.raises(RegistryConflictError, match="preparation provenance"):
        base.model_registry.register_candidate(scope=ev1.entry.version.scope, version=bad_version)

    # Legacy TrainingReuseKey (preparation_semantic_sha256=None) preserves historical hashes
    # and fails closed against C0 runs.
    feat_art = base.dataset_registry.get(
        factory_id=cmd.intent.context.factory_id,
        dataset_revision_id=r1.run.development_split.dataset_revision_id,
    )
    split_manifest = base.split_registry.get_split(
        factory_id=cmd.intent.context.factory_id,
        split_id=r1.run.development_split.split_id,
    )
    real_key = first.workflow()._reuse_key(
        cmd,
        feat_art,
        split_manifest,
        r1.run.provenance.contract_sha256,
        r1.run.provenance.training_configuration_sha256,
        r1.run.provenance.preparation_semantic_sha256,
    )
    legacy_key = real_key.model_copy(update={"preparation_semantic_sha256": None})
    assert "preparation_semantic_sha256" not in legacy_key.model_dump(exclude_none=True)
    with pytest.raises(RegistryConflictError, match="preparation_semantic_sha256"):
        base.training_registry.register_result(
            factory_id=cmd.intent.context.factory_id, key=legacy_key, result=r1.run
        )

    # Simulate legacy .request receipt (pre-C0 without .prep.json): C0 rejects missing sidecar.
    legacy_ctx = cmd.intent.context.model_copy(update={"execution_id": uuid4()})
    legacy_req = first.workflow()._execution_file(legacy_ctx)
    legacy_req.parent.mkdir(parents=True, exist_ok=True)
    legacy_req.write_text("legacy:receipt:without:prep", encoding="utf-8")
    with pytest.raises(RegistryConflictError, match="Conflicting payload"):
        first.workflow().train(
            cmd.model_copy(update={"intent": cmd.intent.model_copy(update={"context": legacy_ctx})})
        )

    # Retrain with new preparation semantics (v2) and verify compatibility shifts cleanly to v2.
    retrain = fixture._command(
        base,
        factory_id=cmd.intent.context.factory_id,
        shift=100,
        previous=v1,
        generation=1,
        target_noise=0,
    ).model_copy(update={"contract": cmd.contract})
    r2 = second.workflow().train(retrain)
    ev2 = fixture._evaluate(second.workflow(), retrain, r2.run)
    v2 = ev2.entry.version.model_version_id
    comp = build_promotion_comparison_from_evaluation(
        scope=ev2.entry.version.scope,
        active_model_version_id=v1,
        challenger_model_version_id=v2,
        evaluation=ev2.evaluation,
    )
    if comp.passes:
        second.workflow().transition(
            ModelTransitionRequest(
                scope=ev2.entry.version.scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=v2,
                expected_active_model_version_id=v1,
                requested_by="audit",
                reason="upgrade_prep",
                comparison=comp,
            )
        )
        p_ctx, p_raw, p_map, _ = _pred_inputs(base, cmd, v2)
        res_v2 = second.workflow().predict(
            context=p_ctx,
            raw_artifact=p_raw,
            contract=cmd.contract,
            mapping=p_map,
            model=ev2.entry.version.identity,
        )
        assert res_v2.model.model_version_id == v2
        p_ctx_old, p_raw_old, p_map_old, _ = _pred_inputs(base, cmd, v2)
        with pytest.raises(DataAccessDeniedError, match="PREDICTION_PREPARATION_INCOMPATIBLE"):
            first.workflow().predict(
                context=p_ctx_old,
                raw_artifact=p_raw_old,
                contract=cmd.contract,
                mapping=p_map_old,
                model=ev2.entry.version.identity,
            )


def test_competing_incompatible_executions_and_interruption_recovery(tmp_path: Path) -> None:
    base = CorePlatformServices.create_local(tmp_path)
    first, cmd, _ = _derived_setup(base, mult=1)
    second, _, _ = _derived_setup(base, mult=2)

    # Interruption after preparation before trainer registration recovers with zero split duplicate.
    with patch.object(
        type(first.training_registry), "register_result", side_effect=OSError("lost response")
    ):
        with pytest.raises(OSError, match="lost response"):
            first.workflow().train(cmd)

    # Incompatible concurrent retry on same execution ID must conflict cleanly without fitting.
    with patch.object(ControlledAutoMLTrainer, "train", side_effect=AssertionError("no fit")):
        with pytest.raises(RegistryConflictError):
            second.workflow().train(cmd)
    resumed = first.workflow().train(cmd)
    assert resumed.disposition == "trained"

    # Competing fresh threads on one execution ID: identical replays, incompatible conflicts.
    base2 = CorePlatformServices.create_local(tmp_path / "race")
    s1, c_race, _ = _derived_setup(base2, mult=1)
    s2, _, _ = _derived_setup(base2, mult=2)
    barrier = Barrier(2)

    def run_worker(is_first: bool):
        barrier.wait(timeout=10)
        try:
            res = (s1 if is_first else s2).workflow().train(c_race)
            return res.disposition
        except RegistryConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(run_worker, (True, False)))
    assert sorted(outcomes) == ["conflict", "trained"]


def test_random_forest_min_samples_leaf_bounded_policy_parity(tmp_path: Path) -> None:
    cfg = TrainingConfiguration(
        justification="WP10-C0 bounded Random Forest min_samples_leaf policy parity test",
        candidates=(
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(
                family=ModelFamily.RANDOM_FOREST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=50),
                    ModelParameter(name="max_depth", value=8),
                    ModelParameter(name="min_samples_leaf", value=2),
                ),
            ),
        ),
    )
    resolved = resolve_candidate(cfg.candidates[1])
    assert dict(resolved.parameters) == {"max_depth": 8, "min_samples_leaf": 2, "n_estimators": 50}
    default_rf = resolve_candidate(
        CandidateConfiguration(family=ModelFamily.RANDOM_FOREST, role=CandidateRole.CHALLENGER)
    )
    assert dict(default_rf.parameters) == {
        "max_depth": 8,
        "min_samples_leaf": 1,
        "n_estimators": 50,
    }
    assert execution_plan(cfg)[1].parameters == (
        ("max_depth", 8),
        ("min_samples_leaf", 2),
        ("n_estimators", 50),
    )

    # Reject invalid min_samples_leaf inputs & unknown parameters.
    for bad in (True, False, 0, -1, 101, 1.5, 2.0, "2"):
        bad_cand = CandidateConfiguration(
            family=ModelFamily.RANDOM_FOREST,
            role=CandidateRole.CHALLENGER,
            parameters=(ModelParameter(name="min_samples_leaf", value=bad),),
        )
        with pytest.raises(ValueError, match="min_samples_leaf"):
            resolve_candidate(bad_cand)
    unknown_cand = CandidateConfiguration(
        family=ModelFamily.RANDOM_FOREST,
        role=CandidateRole.CHALLENGER,
        parameters=(ModelParameter(name="max_features", value="sqrt"),),
    )
    with pytest.raises(ValueError, match="unknown parameter max_features"):
        resolve_candidate(unknown_cand)

    # Effective configuration hash changes deterministically with min_samples_leaf.
    policy = fixture._command(CorePlatformServices.create_local(tmp_path / "p")).policy
    cfg_leaf1 = cfg.model_copy(
        update={
            "candidates": (
                cfg.candidates[0],
                CandidateConfiguration(
                    family=ModelFamily.RANDOM_FOREST,
                    role=CandidateRole.CHALLENGER,
                    parameters=(
                        ModelParameter(name="n_estimators", value=50),
                        ModelParameter(name="max_depth", value=8),
                        ModelParameter(name="min_samples_leaf", value=1),
                    ),
                ),
            )
        }
    )
    assert calculate_current_configuration_fingerprint(
        cfg, policy, xgboost=True
    ) != calculate_current_configuration_fingerprint(cfg_leaf1, policy, xgboost=True)

    # End-to-end training & fitting honors min_samples_leaf=2 cleanly in worker subprocess.
    svc = CorePlatformServices.create_local(tmp_path / "rf_run")
    cmd = fixture._command(svc).model_copy(update={"configuration": cfg})
    result = svc.workflow().train(cmd)
    assert result.disposition == "trained"
    rf_result = result.run.results[1]
    assert rf_result.execution.effective_parameters == {
        "max_depth": 8,
        "min_samples_leaf": 2,
        "n_estimators": 50,
    }


def test_wp10_c0_closure_r01_to_r04_authority_boundaries(tmp_path: Path) -> None:
    # C0-R01: Isolated self-declared admission fails closed for Foreign and SelfDeclared.
    class Base:
        def apply_mapping(self):
            return 1

        def preparation_descriptor(self):
            return {"component": "mapper", "implementation_version": "1", "policy": {"x": 1}}

    class Foreign:
        def apply_mapping(self):
            return 99

        def preparation_descriptor(self):
            return Base().preparation_descriptor()

    class SelfDeclared(Base):
        def apply_mapping(self):
            return 99

        def preparation_descriptor(self):
            return super().preparation_descriptor()

    base_desc = _resolve_trusted_stage_descriptor(
        Base(), base_type=Base, stage_methods=("apply_mapping",), stage_name="mapper"
    )
    assert base_desc.policy["x"] == 1
    for untrusted in (Foreign(), SelfDeclared()):
        with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
            _resolve_trusted_stage_descriptor(
                untrusted, base_type=Base, stage_methods=("apply_mapping",), stage_name="mapper"
            )

    # C0-R01: Collaborator replacement, monkeypatching, and sector-style declarative builds.
    base = CorePlatformServices.create_local(tmp_path)
    monkey_mapper = DeterministicColumnMapper(
        base.dataset_storage, resource_policy=base.internal_csv_policy
    )
    monkey_mapper.apply_mapping = lambda **kw: None  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
        build_preparation_descriptor(replace(base, mapper=monkey_mapper))

    class BadUnitConverter:
        VERSION = "9.9.9"

        @staticmethod
        def rules_sha256() -> str:
            return "0" * 64

    bad_collab_mapper = DeterministicColumnMapper(
        base.dataset_storage, resource_policy=base.internal_csv_policy
    )
    # Simulate an unsupported collaborator despite the read-only mapper binding.
    object.__setattr__(
        bad_collab_mapper, "_DeterministicColumnMapper__unit_converter", BadUnitConverter()
    )
    with pytest.raises(ValueError, match="UNTRUSTED_PREPARATION_COMPONENT"):
        build_preparation_descriptor(replace(base, mapper=bad_collab_mapper))

    # Legitimate declarative sector-equivalent configurations (Textile Sqrt, Iron UnitScale, Food)
    sector_specs = (
        DerivedFeatureSpec(
            "textile_sqrt_mass",
            transform=SqrtExpr(operand=ColumnRef(name="planned_mass_kg")),
        ),
        DerivedFeatureSpec(
            "iron_scaled_mass",
            transform=UnitScaleExpr(operand=ColumnRef(name="planned_mass_kg"), factor=0.001),
        ),
        DerivedFeatureSpec(
            "food_conditional_mass",
            transform=WhereExpr(
                condition=BinaryExpr(
                    op=BinaryOperator.GT,
                    left=DatetimePartExpr(column="run_ts", part=DatetimePart.HOUR),
                    right=ConstantValue(value=12),
                ),
                when_true=ColumnRef(name="planned_mass_kg"),
                when_false=ConstantValue(value=0.0),
            ),
        ),
    )
    sector_eng = DeterministicFeatureEngineer(
        base.dataset_storage,
        derived_specs=sector_specs,
        resource_policy=base.internal_csv_policy,
    )
    sector_desc = build_preparation_descriptor(replace(base, feature_engineer=sector_eng))
    assert (
        PreparationSemanticDescriptor.from_canonical_bytes(sector_desc.canonical_json_bytes)
        == sector_desc
    )

    # C0-R02: Deep immutability & live runtime configuration drift detection.
    orig_policy = {"nested": {"x": 1}, "items": [1, 2]}
    stage_desc = PreparationStageDescriptor(
        component="mapper", implementation_version="1", policy=orig_policy
    )
    with pytest.raises(TypeError):
        stage_desc.policy["nested"]["x"] = 99
    with pytest.raises(AttributeError):
        stage_desc.policy["nested"].clear()
    orig_policy["nested"]["x"] = 99
    assert stage_desc.policy["nested"]["x"] == 1
    assert isinstance(stage_desc.policy["items"], tuple)

    drifted_ing = CsvDataIngestion(
        base.dataset_storage, delimiter=",", resource_policy=base.raw_csv_policy
    )
    drifted_ing._reader._delimiter = ";"
    with pytest.raises(ValueError, match="PREPARATION_CONFIGURATION_DRIFT"):
        build_preparation_descriptor(replace(base, ingestion=drifted_ing))

    # C0-R03: Direct engine prediction with B-prepared artifact + caller A hash fails closed.
    first, cmd, _ = _derived_setup(base, mult=1)
    second, _, _ = _derived_setup(base, mult=2)
    prep_a = build_preparation_descriptor(first).canonical_sha256
    r_a = first.workflow().train(cmd)
    ev_a = fixture._evaluate(first.workflow(), cmd, r_a.run)
    act_a = first.workflow().transition(
        ModelTransitionRequest(
            scope=ev_a.entry.version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=ev_a.entry.version.model_version_id,
            requested_by="audit",
            reason="c0_r03",
        )
    )
    p_ctx_b, p_raw_b, p_map_b, _ = _pred_inputs(base, cmd, act_a.version.model_version_id)
    base.dataset_registry.register(factory_id=p_ctx_b.factory_id, artifact=p_raw_b)
    eng_art_b = second.workflow()._prepare(p_ctx_b, p_raw_b, cmd.contract, p_map_b)

    counters = {"open": 0, "score": 0, "train": 0}
    orig_open = base.active_model_provider.open_bundle
    orig_score = pred_mod.bundle_prediction
    orig_train = ControlledAutoMLTrainer.train

    def _cnt(name, fn):
        def wrapper(*a, **kw):
            counters[name] += 1
            return fn(*a, **kw)

        return wrapper

    scope_dir = base.lineage_registry._scope_dir(_record_scope(p_ctx_b))
    obs_before = len(list(scope_dir.rglob("*.json"))) if scope_dir.exists() else 0
    with (
        patch.object(base.active_model_provider, "open_bundle", _cnt("open", orig_open)),
        patch.object(pred_mod, "bundle_prediction", _cnt("score", orig_score)),
        patch.object(ControlledAutoMLTrainer, "train", _cnt("train", orig_train)),
    ):
        with pytest.raises(DataAccessDeniedError, match="PREDICTION_PREPARATION_INCOMPATIBLE"):
            base.prediction_engine.predict(
                context=p_ctx_b,
                artifact=eng_art_b,
                contract=cmd.contract,
                model=act_a.version.identity,
                preparation_semantic_sha256=prep_a,
            )
    obs_after = len(list(scope_dir.rglob("*.json"))) if scope_dir.exists() else 0
    assert counters == {"open": 0, "score": 0, "train": 0}
    assert obs_after == obs_before

    # Missing artifact preparation provenance & execution mismatch also fail closed pre-scoring.
    unverified_eng = eng_art_b.model_copy(
        update={
            "metadata": eng_art_b.metadata.model_copy(
                update={
                    "revision_id": uuid4(),
                    "transformation": eng_art_b.metadata.transformation.model_copy(
                        update={"preparation_semantic_sha256": None}
                    ),
                }
            )
        }
    )
    base.dataset_registry.register(factory_id=p_ctx_b.factory_id, artifact=unverified_eng)
    with pytest.raises(DataAccessDeniedError, match="HISTORICAL_PREPARATION_UNVERIFIED"):
        base.prediction_engine.predict(
            context=p_ctx_b,
            artifact=unverified_eng,
            contract=cmd.contract,
            model=act_a.version.identity,
            preparation_semantic_sha256=prep_a,
        )

    p_ctx_a, p_raw_a, p_map_a, _ = _pred_inputs(base, cmd, act_a.version.model_version_id)
    base.dataset_registry.register(factory_id=p_ctx_a.factory_id, artifact=p_raw_a)
    eng_art_a = first.workflow()._prepare(p_ctx_a, p_raw_a, cmd.contract, p_map_a)
    wrong_exec_ctx = p_ctx_a.model_copy(update={"execution_id": uuid4()})
    with pytest.raises(DataAccessDeniedError, match="PREDICTION_EXECUTION_MISMATCH"):
        base.prediction_engine.predict(
            context=wrong_exec_ctx,
            artifact=eng_art_a,
            contract=cmd.contract,
            model=act_a.version.identity,
            preparation_semantic_sha256=prep_a,
        )

    # C0-R04: Interrupted receipt publication between .prep.json and .request recovers safely.
    crash_base = CorePlatformServices.create_local(tmp_path / "r04_crash")
    c_first, c_cmd, _ = _derived_setup(crash_base, mult=1)
    c_second, _, _ = _derived_setup(crash_base, mult=2)
    orig_atomic = wf_mod.atomic_write_text

    def fail_req(target: Path, content: str) -> None:
        if target.suffix == ".request":
            raise OSError("crash between .prep.json and .request")
        return orig_atomic(target, content)

    with (
        patch.object(wf_mod, "atomic_write_text", fail_req),
        patch.object(ControlledAutoMLTrainer, "train", side_effect=AssertionError("no fit")),
    ):
        with pytest.raises(OSError, match="crash between .prep.json and .request"):
            c_first.workflow().train(c_cmd)

    req_file = c_first.workflow()._execution_file(c_cmd.intent.context)
    prep_file = req_file.with_suffix(".prep.json")
    assert prep_file.is_file() and not req_file.exists()
    for state in (
        DatasetState.INGESTED,
        DatasetState.MAPPED,
        DatasetState.CLEANED,
        DatasetState.ENGINEERED,
    ):
        with pytest.raises(RegistryNotFoundError):
            crash_base.dataset_registry.get(
                factory_id=c_cmd.intent.context.factory_id,
                dataset_revision_id=_identity(c_cmd.intent.context, state.value),
            )

    # Conflicting preparation retry fails closed and preserves .prep.json evidence untouched.
    saved_prep_text = prep_file.read_text(encoding="utf-8")
    with pytest.raises(RegistryConflictError, match="Stored preparation descriptor conflicts"):
        c_second.workflow().train(c_cmd)
    assert prep_file.read_text(encoding="utf-8") == saved_prep_text

    # Safe identical retry completes recovery cleanly without duplicate artifacts.
    recovered = c_first.workflow().train(c_cmd)
    assert recovered.disposition == "trained"
    assert req_file.is_file()
