"""WP10-C2 Iron Manufacturing Waste V1 integration, Core authority, and CIR regression tests."""

from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.interfaces import (
    DataAccessDeniedError,
    PipelineContext,
    calculate_contract_fingerprint,
)
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.mapping.unit_conversion import UnitConverter
from taqamind.core.registry._json_store import atomic_write_text
from taqamind.domains.iron_manufacturing import (
    PROCESS_DEFAULT_TASKS,
    IronManufacturingPipeline,
    get_iron_dataset_contract,
    get_iron_task,
    make_synthetic_confirmation,
)
from taqamind.domains.iron_manufacturing.common.synthetic import (
    generate_synthetic_eaf_dataset,
    generate_synthetic_rebar_dataset,
    generate_synthetic_scrap_yard_dataset,
)
from taqamind.domains.iron_manufacturing.services._shared import (
    build_mapping_approval,
    stage_raw_csv_artifact,
)
from taqamind.domains.iron_manufacturing.services.training_service import (
    build_default_split_configuration,
)
from tests.domains.iron_manufacturing.conftest import FACTORY_A_ID


def test_wp10_c2_contract_fingerprints_and_canonical_prep_identities(
    storage_root: Path,
) -> None:
    expected = {
        "eaf_meltshop": "0e7e2d3eeb02717a5ecb3e68cce544d1e421ab13c7f1533162bd801fa1ca3d61",
        "rebar_hot_rolling": "caf68acf765455a0715b7de60887be8967e71f417622dbfef74c04b584b4ff8f",
        "scrap_yard_reception": "1ee64fe0fa020b327f0bd3e147948248034ee3c8c9ff8edfbff5fa942eb262c3",
    }
    pipeline = IronManufacturingPipeline(storage_root=storage_root)
    prep_hashes: set[str] = set()
    for proc, exp_fp in expected.items():
        contract = get_iron_dataset_contract(proc)
        assert calculate_contract_fingerprint(contract) == exp_fp
        composed = pipeline.compose_process(proc)
        desc = build_preparation_descriptor(composed)
        assert len(desc.canonical_sha256) == 64
        prep_hashes.add(desc.canonical_sha256)
    assert len(prep_hashes) == 3


def test_wp10_c2_hurdle_candidate_selection_independent_of_protected_test_targets(
    tmp_path: Path,
) -> None:
    conf = make_synthetic_confirmation()
    task = get_iron_task("scrap_yard_reception", confirmation=conf)
    contract = task.dataset_contract
    split_cfg = build_default_split_configuration(contract)

    df_base = generate_synthetic_scrap_yard_dataset(
        n_rows=80, seed=501, include_target=True, start_index=1
    )
    df_base["total_contaminant_kg"] = np.linspace(120.0, 260.0, len(df_base))
    csv_no_zero = tmp_path / "no_zero.csv"
    df_base.to_csv(csv_no_zero, index=False)

    # Identify exact Core GROUP_TEMPORAL partition row positions on df_base
    probe_pipe = IronManufacturingPipeline(storage_root=tmp_path / "s_probe")
    probe_comp = probe_pipe.compose_process("scrap_yard_reception")
    probe_wf = probe_comp.workflow()
    probe_ctx = PipelineContext.from_task(
        factory_id=FACTORY_A_ID,
        dataset_revision_id=__import__("uuid").uuid4(),
        task=task,
        purpose=DatasetPurpose.TRAINING,
    )
    raw_art, _ = stage_raw_csv_artifact(
        probe_comp.dataset_storage,
        factory_id=FACTORY_A_ID,
        context=probe_ctx,
        raw_bytes=csv_no_zero.read_bytes(),
    )
    probe_app = build_mapping_approval(
        raw_bytes=csv_no_zero.read_bytes(),
        contract=contract,
        purpose=DatasetPurpose.TRAINING,
        approved_by="tester",
        confirm_all_proposed_mappings=True,
    )
    eng_probe, _ = probe_wf.prepare_dataset(
        context=probe_ctx,
        raw_artifact=raw_art,
        contract=contract,
        mapping=probe_app,
        register_lineage=True,
    )
    readiness = probe_comp.readiness_checker.assess(
        context=probe_ctx, artifact=eng_probe, contract=contract
    )
    manifest = probe_comp.splitter.split(readiness=readiness, configuration=split_cfg)
    from taqamind.core.interfaces.lineage import RecordScope

    membership = probe_comp.lineage_registry.get_membership(
        scope=RecordScope(
            factory_id=FACTORY_A_ID,
            domain=contract.domain,
            process=contract.process,
            dataset_id=contract.dataset_id,
            identity_namespace="production_record",
        ),
        dataset_revision_id=eng_probe.metadata.revision_id,
    )
    train_id_set = set(manifest.train.record_ids)
    train_pos = [m.row_position for m in membership.memberships if m.record_id in train_id_set]
    non_train_pos = [
        m.row_position for m in membership.memberships if m.record_id not in train_id_set
    ]
    assert len(non_train_pos) / len(df_base) >= 0.15

    # Case A: 0% zeros in train, 100% zeros in validation+test (>15% globally)
    df_mutated_future = df_base.copy()
    df_mutated_future.loc[non_train_pos, "total_contaminant_kg"] = 0.0

    # Case B: >=30% zeros inside train partition only, non-zero in validation+test
    df_train_zero = df_base.copy()
    df_train_zero.loc[train_pos[: max(1, len(train_pos) // 3)], "total_contaminant_kg"] = 0.0

    def _compute_train_zero_frac(csv_file: Path, store_dir: Path) -> float:
        pipe = IronManufacturingPipeline(storage_root=store_dir)
        composed = pipe.compose_process("scrap_yard_reception")
        wf = composed.workflow()
        raw_bytes = csv_file.read_bytes()
        ctx = PipelineContext.from_task(
            factory_id=FACTORY_A_ID,
            dataset_revision_id=__import__("uuid").uuid4(),
            task=task,
            purpose=DatasetPurpose.TRAINING,
        )
        raw_a, _ = stage_raw_csv_artifact(
            composed.dataset_storage,
            factory_id=FACTORY_A_ID,
            context=ctx,
            raw_bytes=raw_bytes,
        )
        approval = build_mapping_approval(
            raw_bytes=raw_bytes,
            contract=contract,
            purpose=DatasetPurpose.TRAINING,
            approved_by="tester",
            confirm_all_proposed_mappings=True,
        )
        eng_art, _ = wf.prepare_dataset(
            context=ctx,
            raw_artifact=raw_a,
            contract=contract,
            mapping=approval,
            register_lineage=True,
        )
        return wf.authorized_training_zero_fraction(
            preview_context=ctx,
            engineered_artifact=eng_art,
            contract=contract,
            split=split_cfg,
        )

    csv_future_zero = tmp_path / "future_zero.csv"
    csv_train_zero = tmp_path / "train_zero.csv"
    df_mutated_future.to_csv(csv_future_zero, index=False)
    df_train_zero.to_csv(csv_train_zero, index=False)

    z_base = _compute_train_zero_frac(csv_no_zero, tmp_path / "s_base")
    z_future = _compute_train_zero_frac(csv_future_zero, tmp_path / "s_future")
    z_train = _compute_train_zero_frac(csv_train_zero, tmp_path / "s_train")

    assert z_base == 0.0
    assert z_future == 0.0  # completely unaffected by 100% zero test/val targets
    assert z_train >= 0.15

    # Verify E2E train_initial on df_mutated_future excludes hurdle_regression
    pipe_future = IronManufacturingPipeline(storage_root=tmp_path / "pipe_future")
    out_future = pipe_future.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="scrap_yard_reception",
        csv_path=csv_future_zero,
        confirmation=conf,
    )
    assert out_future.training_run is not None
    families_future = {c.family.value for c in out_future.training_run.configuration.candidates}
    assert "hurdle_regression" not in families_future


def test_wp10_c2_cir_iron_001_optional_derived_dependencies_e2e(
    storage_root: Path, tmp_path: Path
) -> None:
    conf = make_synthetic_confirmation()
    pipe = IronManufacturingPipeline(storage_root=storage_root)

    # 1. Preparation stage under CIR-IRON-001 (allow_missing_optional_dependencies=True)
    # tolerates completely omitted optional raw columns and emits all-NA derived columns.
    df_absent_pred = generate_synthetic_eaf_dataset(
        n_rows=5, seed=32, include_target=False, start_index=900, start_date="2026-06-01T08:00:00"
    ).drop(columns=["planned_lime_flux_kg", "planned_oxygen_nm3", "expected_scrap_contaminant_pct"])
    absent_pred_csv = tmp_path / "eaf_opt_absent_prep.csv"
    df_absent_pred.to_csv(absent_pred_csv, index=False)

    val_res = pipe.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=absent_pred_csv,
        purpose=DatasetPurpose.PREDICTION,
        confirmation=conf,
    )
    assert val_res["status"] in {"ready", "limited"}

    task_pred = get_iron_task("eaf_meltshop", confirmation=conf)
    comp = pipe.compose_process("eaf_meltshop")
    raw_pred_bytes = absent_pred_csv.read_bytes()
    prep_ctx = PipelineContext.from_task(
        factory_id=FACTORY_A_ID,
        dataset_revision_id=__import__("uuid").uuid4(),
        task=task_pred,
        purpose=DatasetPurpose.PREDICTION,
        model_version_id=__import__("uuid").uuid4(),
    )
    raw_pred_art, _ = stage_raw_csv_artifact(
        comp.dataset_storage,
        factory_id=FACTORY_A_ID,
        context=prep_ctx,
        raw_bytes=raw_pred_bytes,
    )
    pred_approval = build_mapping_approval(
        raw_bytes=raw_pred_bytes,
        contract=task_pred.dataset_contract,
        purpose=DatasetPurpose.PREDICTION,
        approved_by="tester",
        confirm_all_proposed_mappings=True,
    )
    eng_pred_art, _ = comp.workflow().prepare_dataset(
        context=prep_ctx,
        raw_artifact=raw_pred_art,
        contract=task_pred.dataset_contract,
        mapping=pred_approval,
        register_lineage=False,
    )
    assert eng_pred_art.metadata.row_count == 5

    # 2. Full E2E train_initial + predict with optional raw dependencies null-populated
    df_train = generate_synthetic_eaf_dataset(
        n_rows=65, seed=31, include_target=True, start_index=1
    )
    df_train.loc[:19, ["planned_lime_flux_kg", "planned_oxygen_nm3"]] = np.nan
    train_csv = tmp_path / "eaf_opt_partial_train.csv"
    df_train.to_csv(train_csv, index=False)

    df_pred = generate_synthetic_eaf_dataset(
        n_rows=5, seed=32, include_target=False, start_index=900, start_date="2026-06-01T08:00:00"
    )
    df_pred.loc[
        :, ["planned_lime_flux_kg", "planned_oxygen_nm3", "expected_scrap_contaminant_pct"]
    ] = np.nan
    pred_csv = tmp_path / "eaf_opt_null_pred.csv"
    df_pred.to_csv(pred_csv, index=False)

    train_out = pipe.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=train_csv,
        confirmation=conf,
    )
    assert train_out.status == "succeeded"
    assert train_out.active_model_entry is not None

    pred_out = pipe.predict(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=pred_csv,
        confirmation=conf,
    )
    assert pred_out.status == "succeeded"
    assert pred_out.batch_result is not None
    assert pred_out.batch_result.successful_count == 5

    # Default Core engineer still blocks absent optional dependencies and has distinct identity
    default_fe = DeterministicFeatureEngineer(pipe.dataset_storage)
    iron_fe = pipe.compose_process("eaf_meltshop").feature_engineer
    assert default_fe._allow_missing_optional_dependencies is False
    assert iron_fe._allow_missing_optional_dependencies is True
    assert default_fe.preparation_descriptor() != iron_fe.preparation_descriptor()


def test_wp10_c2_cir_iron_002_unit_profiles_isolated_and_non_interfering() -> None:
    expected_baseline = "982e8f62bc8050218a590e970027039b5da7725d277bd89db575fa0b8cf1db8a"
    assert UnitConverter.rules_sha256() == expected_baseline

    textile_sha = UnitConverter(textile_measurements=True).effective_rules_sha256()
    iron_conv = UnitConverter(iron_measurements=True)
    iron_sha = iron_conv.effective_rules_sha256()
    assert textile_sha != expected_baseline
    assert iron_sha != expected_baseline
    assert iron_sha != textile_sha

    mass_out = iron_conv.convert_series(
        pd.Series(["2500.0", "0.0", None]), source_unit="kg", canonical_unit="metric_ton"
    )
    assert math.isclose(float(mass_out.iloc[0]), 2.5, rel_tol=1e-9)
    assert float(mass_out.iloc[1]) == 0.0
    assert pd.isna(mass_out.iloc[2])

    pct_out = iron_conv.convert_series(
        pd.Series([15.0, 100.0]), source_unit="%", canonical_unit="ratio"
    )
    assert pct_out.tolist() == pytest.approx([0.15, 1.0])


def test_wp10_c2_cir_iron_003_long_windows_atomic_write_text(tmp_path: Path) -> None:
    deep_dir = tmp_path / ("seg_a_" * 8) / ("seg_b_" * 8) / ("seg_c_" * 8) / ("seg_d_" * 8)
    deep_file = deep_dir / "artifact_long_windows_path.json"
    read_path = deep_file.resolve()
    assert len(str(read_path)) > 260
    if os.name == "nt":
        read_path = Path(f"\\\\?\\{read_path}")
    atomic_write_text(deep_file, '{"ok": false}\n')
    assert read_path.read_text(encoding="utf-8") == '{"ok": false}\n'
    atomic_write_text(deep_file, '{"ok": true}\n')
    assert read_path.read_text(encoding="utf-8") == '{"ok": true}\n'
    assert list(read_path.parent.iterdir()) == [read_path]


def test_wp10_c2_physical_semantic_rules_enforced_by_core_validator(
    storage_root: Path, tmp_path: Path
) -> None:
    conf = make_synthetic_confirmation()
    pipe = IronManufacturingPipeline(storage_root=storage_root)

    # EAF zero total charge & waste > 115% charge
    eaf_zero = generate_synthetic_eaf_dataset(n_rows=6, seed=10, include_target=True)
    eaf_zero.loc[0, "planned_scrap_mass_t"] = 0.0
    eaf_zero.loc[0, "planned_dri_mass_t"] = 0.0
    p_eaf_zero = tmp_path / "eaf_zero_charge.csv"
    eaf_zero.to_csv(p_eaf_zero, index=False)
    res_z = pipe.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=p_eaf_zero,
        purpose=DatasetPurpose.TRAINING,
        confirmation=conf,
    )
    assert res_z["status"] == "blocked"
    assert any(i["code"] == "EAF_ZERO_TOTAL_CHARGE" for i in res_z["issues"])

    # Rebar waste exceeds 100% billet input mass
    rebar_bad = generate_synthetic_rebar_dataset(n_rows=6, seed=11, include_target=True)
    rebar_bad.loc[0, "total_rolling_waste_kg"] = (
        float(rebar_bad.loc[0, "planned_input_billet_mass_t"]) * 1200.0
    )
    p_rebar = tmp_path / "rebar_exceeds.csv"
    rebar_bad.to_csv(p_rebar, index=False)
    res_r = pipe.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="rebar_hot_rolling",
        csv_path=p_rebar,
        purpose=DatasetPurpose.TRAINING,
        confirmation=conf,
    )
    assert res_r["status"] == "blocked"
    assert any(i["code"] == "REBAR_WASTE_EXCEEDS_INPUT_MASS" for i in res_r["issues"])

    # Scrap yard contaminant exceeds gross delivery mass
    scrap_bad = generate_synthetic_scrap_yard_dataset(n_rows=6, seed=12, include_target=True)
    scrap_bad.loc[0, "total_contaminant_kg"] = (
        float(scrap_bad.loc[0, "gross_delivery_mass_kg"]) + 50.0
    )
    p_scrap = tmp_path / "scrap_exceeds.csv"
    scrap_bad.to_csv(p_scrap, index=False)
    res_s = pipe.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="scrap_yard_reception",
        csv_path=p_scrap,
        purpose=DatasetPurpose.TRAINING,
        confirmation=conf,
    )
    assert res_s["status"] == "blocked"
    assert any(i["code"] == "SCRAP_CONTAMINANT_EXCEEDS_DELIVERY_MASS" for i in res_s["issues"])


def test_wp10_c2_all_three_processes_e2e_preparation_identity_and_predict_drift_guard(
    tmp_path: Path,
) -> None:
    conf = make_synthetic_confirmation()
    generators = {
        "eaf_meltshop": generate_synthetic_eaf_dataset,
        "rebar_hot_rolling": generate_synthetic_rebar_dataset,
        "scrap_yard_reception": generate_synthetic_scrap_yard_dataset,
    }
    for idx, proc in enumerate(PROCESS_DEFAULT_TASKS):
        store = tmp_path / f"store_{proc}"
        pipe = IronManufacturingPipeline(storage_root=store)
        composed = pipe.compose_process(proc)
        expected_prep_sha = build_preparation_descriptor(composed).canonical_sha256

        gen = generators[proc]
        train_csv = tmp_path / f"{proc}_train.csv"
        pred_csv = tmp_path / f"{proc}_pred.csv"
        gen(n_rows=70, seed=100 + idx, include_target=True, start_index=1).to_csv(
            train_csv, index=False
        )
        gen(
            n_rows=5,
            seed=200 + idx,
            include_target=False,
            start_index=800,
            start_date="2026-06-10T06:00:00",
        ).to_csv(pred_csv, index=False)

        t_out = pipe.train_initial(
            factory_id=FACTORY_A_ID,
            process_id=proc,
            csv_path=train_csv,
            confirmation=conf,
        )
        assert t_out.status == "succeeded"
        assert t_out.training_run is not None
        assert t_out.training_run.provenance.preparation_semantic_sha256 == expected_prep_sha
        assert t_out.active_model_entry is not None
        assert t_out.active_model_entry.version.preparation_semantic_sha256 == expected_prep_sha

        p_out = pipe.predict(
            factory_id=FACTORY_A_ID,
            process_id=proc,
            csv_path=pred_csv,
            confirmation=conf,
        )
        assert p_out.status == "succeeded"
        assert p_out.batch_result is not None
        assert p_out.batch_result.successful_count == 5

        # Drifting preparation descriptor must fail closed on prediction
        drifted = __import__("dataclasses").replace(
            composed,
            feature_engineer=DeterministicFeatureEngineer(
                composed.dataset_storage,
                derived_specs=(),
                resource_policy=composed.internal_csv_policy,
            ),
        )
        drifted_task = get_iron_task(proc, confirmation=conf)
        ctx = PipelineContext.from_task(
            factory_id=FACTORY_A_ID,
            dataset_revision_id=__import__("uuid").uuid4(),
            task=drifted_task,
            purpose=DatasetPurpose.PREDICTION,
            model_version_id=t_out.active_model_entry.version.model_version_id,
        )
        raw_bytes = pred_csv.read_bytes()
        raw_art, _ = stage_raw_csv_artifact(
            drifted.dataset_storage,
            factory_id=FACTORY_A_ID,
            context=ctx,
            raw_bytes=raw_bytes,
        )
        approval = build_mapping_approval(
            raw_bytes=raw_bytes,
            contract=drifted_task.dataset_contract,
            purpose=DatasetPurpose.PREDICTION,
            approved_by="tester",
            confirm_all_proposed_mappings=True,
        )
        with pytest.raises(DataAccessDeniedError, match="PREDICTION_PREPARATION_INCOMPATIBLE"):
            drifted.workflow().predict(
                context=ctx,
                raw_artifact=raw_art,
                contract=drifted_task.dataset_contract,
                mapping=approval,
                model=t_out.active_model_entry.version.identity,
            )
