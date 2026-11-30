"""WP05 compatibility, numerical unit-safety, governance, and HistoricalRate regressions."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from taqamind.core.automl.trainer import ControlledAutoMLTrainer, TabularPreprocessor
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.ingestion import CsvDataIngestion
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ApprovedMapping,
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetMetadata,
    DatasetState,
    EvaluationDecision,
    ModelFamily,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    PipelineContext,
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    calculate_bytes_sha256,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
)
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.domains.food_beverage.adapters.unit_mapper import (
    UnitAwareColumnMapperAdapter,
    _coerce_numeric_series_for_unit_conversion,
)
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.core_compat import (
    CoreBaselineProfile,
    compute_contract_sha256,
    detect_core_baseline_profile,
    resolve_trainer_implementation_sha256,
)
from taqamind.domains.food_beverage.domain import make_synthetic_target_confirmation
from taqamind.domains.food_beverage.energy_contracts import (
    build_bakery_energy_dataset_contract,
    build_energy_derived_specs,
    build_synthetic_energy_confirmation,
    compute_theoretical_nameplate_energy_kwh,
)
from taqamind.domains.food_beverage.energy_pipeline import FoodBeverageEnergyPipelineService
from taqamind.domains.food_beverage.energy_synthetic import (
    generate_synthetic_bakery_energy_training_frame,
)
from taqamind.domains.food_beverage.pipeline import (
    FoodBeveragePipeline,
    default_training_configuration,
)
from taqamind.domains.food_beverage.processes.bakery import build_bakery_dataset_contract
from taqamind.domains.food_beverage.processes.beverage import build_beverage_dataset_contract
from taqamind.domains.food_beverage.processes.dairy import build_dairy_dataset_contract
from tests.domains.food_beverage.conftest import (
    FACTORY_A,
    FACTORY_B,
    make_synthetic_bakery_dataframe,
)


def test_unit_conversion_coercion_preserves_missing_and_strings_and_order() -> None:
    idx = pd.Index([10, 20, 30, 40, 50, 60], name="row_id")
    raw = pd.Series(
        ["1500.0", 2000, None, np.nan, "NA", "  "],
        index=idx,
        name="planned_batch_quantity_kg",
    )
    res = _coerce_numeric_series_for_unit_conversion(
        raw, column="planned_batch_quantity_kg", factor=0.001
    )
    assert list(res.index) == [10, 20, 30, 40, 50, 60]
    assert res.iloc[0] == pytest.approx(1.5)
    assert res.iloc[1] == pytest.approx(2.0)
    assert all(pd.isna(res.iloc[i]) for i in range(2, 6))
    assert raw.iloc[0] == "1500.0"


@pytest.mark.parametrize(
    "bad_series",
    [
        pd.Series([True, False], name="x"),
        pd.Series([100.0, True], dtype=object, name="x"),
        pd.Series(["100.0", "not_a_number"], name="x"),
        pd.Series([100.0, float("inf")], name="x"),
        pd.Series([100.0, float("-inf")], name="x"),
        pd.Series([10**400], dtype=object, name="x"),
    ],
)
def test_unit_conversion_coercion_rejects_bool_non_numeric_inf_and_overflow(
    bad_series: pd.Series,
) -> None:
    with pytest.raises(ValueError, match="INVALID_UNIT_CONVERSION_VALUE"):
        _coerce_numeric_series_for_unit_conversion(bad_series, column="x", factor=0.001)


@pytest.mark.parametrize("bad_factor", [0.0, -1.0, float("inf"), True])
def test_unit_conversion_coercion_rejects_invalid_factor(bad_factor: float) -> None:
    s = pd.Series([10.0], name="x")
    with pytest.raises(ValueError, match="INVALID_UNIT_CONVERSION_FACTOR"):
        _coerce_numeric_series_for_unit_conversion(s, column="x", factor=bad_factor)


def test_unit_conversion_coercion_rejects_scale_overflow() -> None:
    huge = pd.Series([1e308], name="x")
    with pytest.raises(ValueError, match="UNIT_CONVERSION_OVERFLOW"):
        _coerce_numeric_series_for_unit_conversion(huge, column="x", factor=1000.0)


def test_unit_aware_mapper_apply_mapping_integration(short_tmp_dir: Path) -> None:
    storage = LocalDatasetArtifactStorage(short_tmp_dir / "blobs")
    mapper = UnitAwareColumnMapperAdapter(storage)
    contract = build_bakery_dataset_contract(confirmation=make_synthetic_target_confirmation())
    df = make_synthetic_bakery_dataframe(n_rows=4, seed=7, include_target=True)
    df["planned_batch_quantity_kg"] = ["1000", "2500.0", "3000", "4000"]
    csv_bytes = df.to_csv(index=False).encode("utf-8")
    fid = FACTORY_A
    rev = uuid4()
    ref = ArtifactReference(
        artifact_id=rev,
        factory_id=fid,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(csv_bytes),
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=fid, reference=ref, stream=BytesIO(csv_bytes))
    raw_art = DatasetArtifact(
        metadata=DatasetMetadata(
            revision_id=rev,
            root_revision_id=rev,
            factory_id=fid,
            domain="food_beverage",
            process="bakery",
            dataset_id=contract.dataset_id,
            contract_version=contract.version,
            task_id="pre_production_waste_kg",
            task_version="1.0.0",
            target_version="1.0.0",
            source_file_sha256=ref.content_sha256,
            state=DatasetState.RAW,
        ),
        reference=ref,
    )
    ctx = PipelineContext(
        execution_id=uuid4(),
        factory_id=fid,
        domain="food_beverage",
        process="bakery",
        dataset_id=contract.dataset_id,
        dataset_revision_id=rev,
        contract_version=contract.version,
        task_id="pre_production_waste_kg",
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=DatasetPurpose.TRAINING,
    )
    ing_res = CsvDataIngestion(storage).ingest(context=ctx, artifact=raw_art, contract=contract)
    assert ing_res.is_successful and ing_res.output_artifact is not None
    art = ing_res.output_artifact
    prop = mapper.propose_mapping(
        context=ctx,
        artifact=art,
        contract=contract,
        explicit_source_units={"planned_batch_quantity_kg": "g"},
    )
    entries = tuple(
        e.model_copy(update={"source_unit": e.canonical_unit})
        if (e.canonical_unit is not None and e.source_unit is None)
        else e
        for e in prop.entries
    )
    res = mapper.apply_mapping(
        context=ctx,
        artifact=art,
        contract=contract,
        mapping=ApprovedMapping(
            proposal=prop.model_copy(update={"entries": entries}),
            approved_by="fb_c06_integration",
            confirmed_source_columns=tuple(
                e.source_column for e in entries if e.requires_confirmation
            ),
        ),
    )
    assert res.is_successful and res.output_artifact is not None
    with storage.open_verified(factory_id=fid, reference=res.output_artifact.reference) as stream:
        mapped_df = pd.read_csv(stream)
    assert mapped_df["planned_batch_quantity_kg"].tolist() == pytest.approx([1.0, 2.5, 3.0, 4.0])


def test_theoretical_nameplate_energy_equivalence_and_missing_semantics() -> None:
    df = pd.DataFrame(
        {
            "machine_rated_power_kw": [50.0, 95.0],
            "planned_operating_duration_hr": [2.0, 4.5],
            "planned_utilization_pct": [80.0, 100.0],
        }
    )
    direct = compute_theoretical_nameplate_energy_kwh(
        df["machine_rated_power_kw"],
        df["planned_operating_duration_hr"],
        df["planned_utilization_pct"],
    )
    assert direct.iloc[0] == pytest.approx(80.0)
    assert direct.iloc[1] == pytest.approx(427.5)

    specs = build_energy_derived_specs()
    assert len(specs) == 1
    spec = specs[0]
    profile = detect_core_baseline_profile()
    if profile == CoreBaselineProfile.WP05_27CCE63:
        out = spec.transform.evaluate(df)
    else:
        out = spec.compute(df)
    assert float(out.iloc[0]) == pytest.approx(80.0)
    assert float(out.iloc[1]) == pytest.approx(427.5)

    # FB-C01: Missing utilization cell -> legacy substitutes 100%, WP05 RowLocalExpr propagates NA
    df_missing = pd.DataFrame(
        {
            "machine_rated_power_kw": [50.0],
            "planned_operating_duration_hr": [2.0],
            "planned_utilization_pct": [pd.NA],
        }
    )
    legacy_val = compute_theoretical_nameplate_energy_kwh(
        df_missing["machine_rated_power_kw"],
        df_missing["planned_operating_duration_hr"],
        df_missing["planned_utilization_pct"],
    )
    assert float(legacy_val.iloc[0]) == pytest.approx(100.0)
    if profile == CoreBaselineProfile.WP05_27CCE63:
        assert pd.isna(spec.transform.evaluate(df_missing).iloc[0])


def test_wp05_malformed_implementation_identity_rejected() -> None:
    bad_trainer = SimpleNamespace(implementation_sha256="not-a-64-hex-hash")
    with pytest.raises(ValueError, match="MALFORMED_IMPLEMENTATION_IDENTITY"):
        resolve_trainer_implementation_sha256(
            bad_trainer,
            legacy_version_bytes=b"0.1.0",
            profile=CoreBaselineProfile.WP05_27CCE63,
        )


def test_registry_reuse_provenance_and_prediction_registry_isolation(
    short_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipe = FoodBeveragePipeline(
        storage_config=FoodBeverageStorageConfig(root_dir=short_tmp_dir / "v1")
    )
    df = make_synthetic_bakery_dataframe(n_rows=80, seed=42, include_target=True)
    csv_path = short_tmp_dir / "v1.csv"
    df.to_csv(csv_path, index=False)

    res1 = pipe.train_model(
        csv_path=csv_path,
        factory_id=FACTORY_A,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
        intent=TrainingMode.INITIAL,
    )
    assert res1.evaluation.decision == EvaluationDecision.ACCEPTED
    assert res1.registry_entry is not None
    assert res1.registry_entry.status == ModelStatus.ACTIVE

    # FB-C04: Actual TrainingRegistry reuse lookup hit & miss
    profile = detect_core_baseline_profile()
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="Approved pre-production evaluation gate.",
        created_at=res1.prepared.context.created_at,
    )
    cfg = default_training_configuration(seed=42)
    intent = TrainingIntent(
        context=res1.prepared.context,
        mode=TrainingMode.INITIAL,
        requested_by="food_beverage_pipeline",
        reason="Food & Beverage model training.",
        previous_model_version_id=None,
    )
    reuse_key = TrainingReuseKey(
        factory_id=FACTORY_A,
        domain="food_beverage",
        process="bakery",
        task_id=res1.prepared.context.task_id,
        dataset_id=res1.prepared.contract.dataset_id,
        contract_version=res1.prepared.contract.version,
        task_version=res1.prepared.context.task_version,
        target_version=res1.prepared.contract.target.version,
        dataset_content_sha256=res1.prepared.engineered_artifact.reference.content_sha256,
        contract_sha256=compute_contract_sha256(res1.prepared.contract, profile=profile),
        split_sha256=calculate_split_fingerprint(
            res1.split_manifest, res1.prepared.lineage.manifest
        ),
        training_configuration_sha256=calculate_training_configuration_fingerprint(cfg, policy),
        implementation_sha256=resolve_trainer_implementation_sha256(
            pipe.trainer,
            legacy_version_bytes=pipe.IMPLEMENTATION_VERSION.encode("utf-8"),
            profile=profile,
        ),
        mode=intent.mode,
        previous_model_version_id=None,
    )
    reused = pipe.training_registry.find_reusable_result(key=reuse_key)
    assert reused is not None
    assert reused.training_run_id == res1.training_run.training_run_id

    changed_key = reuse_key.model_copy(update={"contract_sha256": "0" * 64})
    assert pipe.training_registry.find_reusable_result(key=changed_key) is None

    # Section 5: Snapshot authoritative registry state before prediction
    store_root = short_tmp_dir / "v1"

    def _snapshot_tree(base: Path, *, exclude_part: str | None = None) -> dict[str, bytes]:
        if not base.exists():
            return {}
        return {
            str(p.relative_to(base)): p.read_bytes()
            for p in sorted(base.rglob("*"))
            if p.is_file() and (exclude_part is None or exclude_part not in p.parts)
        }

    pre_identities = _snapshot_tree(
        store_root / "lineage_registry", exclude_part="prediction_observations"
    )
    pre_splits = _snapshot_tree(store_root / "split_registry")
    pre_evals = _snapshot_tree(store_root / "evaluation_registry")
    pre_training = _snapshot_tree(store_root / "training_registry")
    assert len(pre_identities) >= 1
    assert len(pre_splits) >= 1
    assert len(pre_evals) >= 1
    assert len(pre_training) >= 1

    def _forbid(*args, **kwargs):
        raise AssertionError("Training or fitting must NEVER occur during prediction!")

    pred_df = make_synthetic_bakery_dataframe(
        n_rows=6, seed=99, include_target=False, batch_offset=200
    )
    pred_csv = short_tmp_dir / "v1_pred.csv"
    pred_df.to_csv(pred_csv, index=False)

    from sklearn.dummy import DummyRegressor
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
    from sklearn.linear_model import Ridge

    with monkeypatch.context() as mp:
        mp.setattr(ControlledAutoMLTrainer, "train", _forbid)
        mp.setattr(TabularPreprocessor, "fit", _forbid)
        mp.setattr(DummyRegressor, "fit", _forbid)
        mp.setattr(Ridge, "fit", _forbid)
        mp.setattr(RandomForestRegressor, "fit", _forbid)
        mp.setattr(HistGradientBoostingRegressor, "fit", _forbid)
        if profile == CoreBaselineProfile.WP05_27CCE63:
            from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor

            mp.setattr(CandidatePreprocessor, "fit", _forbid)
            mp.setattr(CandidatePreprocessor, "_fit_validated", _forbid)

        reloaded = FoodBeveragePipeline(
            storage_config=FoodBeverageStorageConfig(root_dir=short_tmp_dir / "v1")
        )
        seen_record_ids = []
        for _ in range(2):
            batch = reloaded.predict(csv_path=pred_csv, factory_id=FACTORY_A, process_id="bakery")
            assert batch.successful_count == 6
            seen_record_ids.append([p.record_id for p in batch.predictions])
        assert seen_record_ids[0] == seen_record_ids[1]

        with pytest.raises(ValueError, match="No ACTIVE model"):
            reloaded.predict(csv_path=pred_csv, factory_id=FACTORY_B, process_id="bakery")

    post_identities = _snapshot_tree(
        store_root / "lineage_registry", exclude_part="prediction_observations"
    )
    post_splits = _snapshot_tree(store_root / "split_registry")
    post_evals = _snapshot_tree(store_root / "evaluation_registry")
    post_training = _snapshot_tree(store_root / "training_registry")
    assert post_splits == pre_splits
    assert post_evals == pre_evals
    assert post_training == pre_training
    if profile == CoreBaselineProfile.WP05_27CCE63:
        assert post_identities == pre_identities
        obs_files = list(
            (store_root / "lineage_registry").rglob("*prediction_observations*/*.json")
        )
        if not obs_files:
            obs_files = list(
                (store_root / "lineage_registry").rglob("prediction_observations/**/*.json")
            )
        assert len(obs_files) >= 1
        obs_payloads = [json.loads(p.read_text(encoding="utf-8")) for p in obs_files]
        assert any(
            payload.get("scope", {}).get("factory_id") == str(FACTORY_A)
            and len(payload.get("observations", [])) == 6
            and bool(payload.get("prediction_dataset_revision_id"))
            for payload in obs_payloads
        )

    # Section 2 (Promotion authority): reject None and arbitrary scalars (999.0, nan, inf)
    df2 = make_synthetic_bakery_dataframe(n_rows=80, seed=77, include_target=True, batch_offset=300)
    csv2 = short_tmp_dir / "v1_retrain.csv"
    df2.to_csv(csv2, index=False)
    res2 = pipe.train_model(
        csv_path=csv2,
        factory_id=FACTORY_A,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
        intent=TrainingMode.RETRAINING,
        auto_activate_if_accepted=False,
    )
    for bad_mae in (None, 999.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="PROMOTION_COMPARISON_UNAVAILABLE"):
            pipe.promote_model(
                factory_id=FACTORY_A,
                process_id="bakery",
                challenger_result=res2,
                active_model_mae=bad_mae,
            )
    assert (
        pipe.model_registry.get_active(
            scope=res1.registry_entry.version.scope
        ).version.model_version_id
        == res1.registry_entry.version.model_version_id
    )
    assert pipe.model_registry.get(
        scope=res2.registry_entry.version.scope,
        model_version_id=res2.registry_entry.version.model_version_id,
    ).status in {ModelStatus.VALIDATED, ModelStatus.REJECTED}


def test_energy_missing_utilization_parity_and_wp05_block(short_tmp_dir: Path) -> None:
    svc = FoodBeverageEnergyPipelineService(short_tmp_dir / "util")
    contract = build_bakery_energy_dataset_contract(
        confirmation=build_synthetic_energy_confirmation()
    )
    profile = detect_core_baseline_profile()
    fid = uuid4()

    # 1. Missing utilization cell in training & prediction
    train_df = generate_synthetic_bakery_energy_training_frame(
        num_lines=12, batches_per_line=2, seed=42
    )
    train_df.loc[0, "planned_utilization_pct"] = np.nan
    t_csv = short_tmp_dir / "util_missing_train.csv"
    train_df.to_csv(t_csv, index=False)

    pred_df = train_df.drop(columns=["total_electrical_energy_kwh"]).iloc[:3].copy()
    pred_df["batch_id"] = "PRED_" + pred_df["batch_id"].astype(str)
    p_csv = short_tmp_dir / "util_missing_pred.csv"
    pred_df.to_csv(p_csv, index=False)

    # 2. Absent optional utilization column
    absent_df = train_df.drop(columns=["planned_utilization_pct"])
    a_csv = short_tmp_dir / "util_absent_train.csv"
    absent_df.to_csv(a_csv, index=False)

    if profile == CoreBaselineProfile.WP05_27CCE63:
        for bad_csv, purpose in (
            (t_csv, DatasetPurpose.TRAINING),
            (p_csv, DatasetPurpose.PREDICTION),
            (a_csv, DatasetPurpose.TRAINING),
        ):
            with pytest.raises(ValueError, match="WP05_NULL_UTILIZATION_BLOCKED"):
                svc.ingest_and_prepare(
                    factory_id=fid,
                    process_id="bakery",
                    csv_path=bad_csv,
                    purpose=purpose,
                    contract=contract,
                    model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
                )
    else:
        prep_t = svc.ingest_and_prepare(
            factory_id=fid,
            process_id="bakery",
            csv_path=t_csv,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )
        with svc.core.dataset_storage.open_verified(
            factory_id=fid, reference=prep_t.artifact.reference
        ) as s:
            eng_df = pd.read_csv(s)
        expected_kwh = (
            eng_df.loc[0, "machine_rated_power_kw"] * eng_df.loc[0, "planned_operating_duration_hr"]
        )
        assert eng_df.loc[0, "theoretical_nameplate_energy_kwh"] == pytest.approx(expected_kwh)

        prep_p = svc.ingest_and_prepare(
            factory_id=fid,
            process_id="bakery",
            csv_path=p_csv,
            purpose=DatasetPurpose.PREDICTION,
            contract=contract,
            model_version_id=uuid4(),
        )
        assert prep_p.artifact.metadata.row_count == 3

    # 3. Invalid utilization (< 1.0 or > 100.0) rejected on both baselines
    inv_df = generate_synthetic_bakery_energy_training_frame(
        num_lines=4, batches_per_line=2, seed=42
    )
    inv_df.loc[0, "planned_utilization_pct"] = 0.0
    inv_csv = short_tmp_dir / "util_invalid.csv"
    inv_df.to_csv(inv_csv, index=False)
    with pytest.raises(ValueError, match="Semantic validation failed"):
        svc.ingest_and_prepare(
            factory_id=fid,
            process_id="bakery",
            csv_path=inv_csv,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )


def test_historical_rate_waste_v1_contracts_and_numerical_semantics() -> None:
    """Contract-based Waste V1 HistoricalRate numerical checks across Bakery, Dairy, Beverage."""
    v1_families = {c.family for c in default_training_configuration().candidates}
    assert ModelFamily.HISTORICAL_RATE not in v1_families

    conf = make_synthetic_target_confirmation()
    for builder, denom_col, target_col, unit in (
        (build_bakery_dataset_contract, "planned_batch_quantity_kg", "waste_quantity_kg", "kg"),
        (build_dairy_dataset_contract, "planned_batch_quantity_kg", "waste_quantity_kg", "kg"),
        (build_beverage_dataset_contract, "planned_batch_volume_l", "waste_quantity_l", "L"),
    ):
        contract = builder(confirmation=conf)
        assert contract.target.feature.name == target_col
        assert contract.target.feature.unit == unit
        assert contract.target.derived_rate is not None
        assert contract.target.derived_rate.denominator == denom_col
        denom_feat = contract.column_map[denom_col]
        assert denom_feat.unit == unit
        assert denom_feat.required is True
        assert denom_feat.nullable is False
        assert (
            denom_feat.constraints is not None
            and denom_feat.constraints.minimum == 0.0
            and denom_feat.constraints.minimum_inclusive is False
        )

    # Hand-calculated ratio of eligible training sums & exact zero waste
    profile = detect_core_baseline_profile()
    if profile == CoreBaselineProfile.WP05_27CCE63:
        from taqamind.core.automl.candidate_preprocessing import (
            CandidatePreprocessor,
            PreprocessingError,
        )

        from taqamind.core.automl.trainer import MeasuredHistoricalRateEstimator

        est = MeasuredHistoricalRateEstimator()
        est.fit(np.array([[1000.0], [2000.0], [1000.0]]), np.array([20.0, 40.0, 20.0]))
        preds = est.predict(np.array([[1500.0]]))
        assert float(preds[0]) == pytest.approx(30.0)

        est_zero = MeasuredHistoricalRateEstimator()
        est_zero.fit(np.array([[1000.0], [2000.0]]), np.array([0.0, 0.0]))
        assert float(est_zero.predict(np.array([[1500.0]]))[0]) == pytest.approx(0.0)

        for bad_denom in (0.0, -5.0, float("nan"), float("inf")):
            with pytest.raises(PreprocessingError, match="measured positive denominator"):
                est.predict(np.array([[bad_denom]]))

        # Development-only CandidatePreprocessor checks for Bakery, Dairy, Beverage Waste V1
        bakery_df = make_synthetic_bakery_dataframe(n_rows=4, seed=11, include_target=False)
        dairy_df = pd.DataFrame(
            {
                "production_line_id": ["DL-1", "DL-2", "DL-1", "DL-2"],
                "product_category": ["milk", "yogurt", "milk", "cheese"],
                "planned_batch_quantity_kg": [1000.0, 1500.0, 2000.0, 1200.0],
                "planned_processing_temp_c": [72.0, 85.0, 74.0, 68.0],
                "planned_processing_duration_min": [30.0, 45.0, 35.0, 60.0],
            }
        )
        beverage_df = pd.DataFrame(
            {
                "production_line_id": ["BL-1", "BL-2", "BL-1", "BL-2"],
                "product_category": ["juice", "soda", "juice", "water"],
                "planned_batch_volume_l": [5000.0, 8000.0, 6000.0, 10000.0],
                "planned_processing_temp_c": [20.0, 12.0, 22.0, 10.0],
                "planned_processing_duration_min": [40.0, 25.0, 45.0, 20.0],
                "target_ph_level": [3.8, 3.2, 3.9, 7.0],
            }
        )
        for builder, frame, denom_col in (
            (build_bakery_dataset_contract, bakery_df, "planned_batch_quantity_kg"),
            (build_dairy_dataset_contract, dairy_df, "planned_batch_quantity_kg"),
            (build_beverage_dataset_contract, beverage_df, "planned_batch_volume_l"),
        ):
            c = builder(confirmation=conf)
            prep = CandidatePreprocessor.fit(
                frame[list(c.predictor_names)],
                family=ModelFamily.HISTORICAL_RATE,
                contract=c,
                allocation_limit_bytes=64 * 1024 * 1024,
            )
            transformed = prep.transform(frame[list(c.predictor_names)])
            assert transformed.shape == (len(frame), 1)
            np.testing.assert_allclose(transformed[:, 0], frame[denom_col].to_numpy(dtype=float))


def test_energy_caller_supplied_active_mae_rejected_before_training_or_registration(
    short_tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = FoodBeverageEnergyPipelineService(short_tmp_dir / "promo_guard")
    contract = build_bakery_energy_dataset_contract(
        confirmation=build_synthetic_energy_confirmation()
    )
    fid = uuid4()
    train_df = generate_synthetic_bakery_energy_training_frame(
        num_lines=20, batches_per_line=2, seed=42
    )
    train_df["total_electrical_energy_kwh"] = (
        120.0
        + 0.9
        * train_df["machine_rated_power_kw"]
        * train_df["planned_operating_duration_hr"]
        * (train_df["planned_utilization_pct"] / 100.0)
        + 1.8 * train_df["planned_processing_temp_c"]
    )
    t_csv = short_tmp_dir / "promo_guard_train.csv"
    train_df.to_csv(t_csv, index=False)

    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id="bakery",
        csv_path=t_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="Promotion boundary guard test.",
        created_at=prep.context.created_at,
    )
    scope = ModelScope(
        factory_id=fid,
        domain="food_beverage",
        process="bakery",
        task_id=prep.context.task_id,
    )

    def _forbid_train(*args, **kwargs):
        raise AssertionError("trainer.train must not run when active_model_mae is supplied")

    with monkeypatch.context() as mp:
        mp.setattr(ControlledAutoMLTrainer, "train", _forbid_train)
        for bad_mae in (999.0, float("nan"), float("inf")):
            with pytest.raises(ValueError, match="PROMOTION_COMPARISON_UNAVAILABLE"):
                svc.train_and_evaluate(
                    factory_id=fid,
                    process_id="bakery",
                    prepared=prep,
                    contract=contract,
                    policy=policy,
                    active_model_mae=bad_mae,
                )

    assert len(svc.core.model_registry.list_versions(scope=scope)) == 0

    outcome = svc.train_and_evaluate(
        factory_id=fid,
        process_id="bakery",
        prepared=prep,
        contract=contract,
        policy=policy,
        active_model_mae=None,
    )
    assert outcome.evaluation.decision == EvaluationDecision.ACCEPTED
    assert outcome.activated is True
    assert outcome.model_entry.status == ModelStatus.ACTIVE


def test_deterministic_lifecycle_activation_rejection_and_leakage(
    short_tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipe = FoodBeveragePipeline(
        storage_config=FoodBeverageStorageConfig(root_dir=short_tmp_dir / "lifecycle")
    )
    df1 = make_synthetic_bakery_dataframe(n_rows=80, seed=42, include_target=True, batch_offset=0)
    csv1 = short_tmp_dir / "lc_train1.csv"
    df1.to_csv(csv1, index=False)

    # 1. First activation
    res1 = pipe.train_model(
        csv_path=csv1,
        factory_id=FACTORY_A,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
        intent=TrainingMode.INITIAL,
    )
    assert res1.evaluation.decision == EvaluationDecision.ACCEPTED
    assert res1.registry_entry.status == ModelStatus.ACTIVE
    scope = res1.registry_entry.version.scope
    v1_id = res1.registry_entry.version.model_version_id

    # 2. Repeated prediction without retraining
    pred_df = make_synthetic_bakery_dataframe(
        n_rows=6, seed=99, include_target=False, batch_offset=200
    )
    pred_csv = short_tmp_dir / "lc_pred.csv"
    pred_df.to_csv(pred_csv, index=False)

    def _forbid(*args, **kwargs):
        raise AssertionError("Training must not occur during prediction")

    with monkeypatch.context() as mp:
        mp.setattr(ControlledAutoMLTrainer, "train", _forbid)
        mp.setattr(TabularPreprocessor, "fit", _forbid)
        b1 = pipe.predict(csv_path=pred_csv, factory_id=FACTORY_A, process_id="bakery")
        b2 = pipe.predict(csv_path=pred_csv, factory_id=FACTORY_A, process_id="bakery")
    assert b1.successful_count == 6
    assert [p.record_id for p in b1.predictions] == [p.record_id for p in b2.predictions]

    # 3. Rejected challenger (unachievable threshold) cannot activate
    df2 = make_synthetic_bakery_dataframe(n_rows=80, seed=55, include_target=True, batch_offset=300)
    csv2 = short_tmp_dir / "lc_train2_rej.csv"
    df2.to_csv(csv2, index=False)
    res_rej = pipe.train_model(
        csv_path=csv2,
        factory_id=FACTORY_A,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
        intent=TrainingMode.RETRAINING,
        acceptance_policy=AcceptancePolicy(
            minimum_improvement_pct=99.0,
            justification="Strict gate to verify rejection lifecycle.",
            created_at=res1.prepared.context.created_at,
        ),
    )
    assert res_rej.evaluation.decision == EvaluationDecision.REJECTED
    assert res_rej.registry_entry.status == ModelStatus.REJECTED
    assert pipe.model_registry.get_active(scope=scope).version.model_version_id == v1_id
    with pytest.raises(ValueError):
        pipe.model_registry.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=res_rej.registry_entry.version.model_version_id,
                expected_active_model_version_id=v1_id,
                requested_by="test_lifecycle",
                reason="Rejected challenger must not activate.",
            )
        )

    # 4. Accepted-but-not-promoted replacement challenger preserves active v1
    df3 = make_synthetic_bakery_dataframe(n_rows=80, seed=77, include_target=True, batch_offset=600)
    csv3 = short_tmp_dir / "lc_train3_acc.csv"
    df3.to_csv(csv3, index=False)
    res_acc = pipe.train_model(
        csv_path=csv3,
        factory_id=FACTORY_A,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
        intent=TrainingMode.RETRAINING,
        auto_activate_if_accepted=False,
    )
    assert res_acc.evaluation.decision == EvaluationDecision.ACCEPTED
    assert res_acc.registry_entry.status == ModelStatus.VALIDATED
    with pytest.raises(ValueError, match="PROMOTION_COMPARISON_UNAVAILABLE"):
        pipe.promote_model(
            factory_id=FACTORY_A,
            process_id="bakery",
            challenger_result=res_acc,
            active_model_mae=None,
        )
    assert pipe.model_registry.get_active(scope=scope).version.model_version_id == v1_id

    # 5. Target leakage rejection during prediction
    leak_df = make_synthetic_bakery_dataframe(
        n_rows=6, seed=101, include_target=True, batch_offset=900
    )
    leak_csv = short_tmp_dir / "lc_leak_pred.csv"
    leak_df.to_csv(leak_csv, index=False)
    with pytest.raises(ValueError):
        pipe.predict(csv_path=leak_csv, factory_id=FACTORY_A, process_id="bakery")


def test_energy_v2_deterministic_lifecycle_and_leakage(
    short_tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deterministic Energy V2 lifecycle: activation, zero-retrain, rejection, leakage."""
    from taqamind.domains.food_beverage.energy_synthetic import (
        generate_synthetic_bakery_energy_prediction_frame,
    )

    svc = FoodBeverageEnergyPipelineService(short_tmp_dir / "el")
    contract = build_bakery_energy_dataset_contract(
        confirmation=build_synthetic_energy_confirmation()
    )
    fid = uuid4()

    def _make_energy_train_frame(seed: int, prefix: str = "") -> pd.DataFrame:
        df = generate_synthetic_bakery_energy_training_frame(
            num_lines=20, batches_per_line=2, seed=seed
        )
        if prefix:
            df["batch_id"] = prefix + df["batch_id"].astype(str)
            df["production_line_id"] = prefix + df["production_line_id"].astype(str)
        df["total_electrical_energy_kwh"] = (
            120.0
            + 0.9
            * df["machine_rated_power_kw"]
            * df["planned_operating_duration_hr"]
            * (df["planned_utilization_pct"] / 100.0)
            + 1.8 * df["planned_processing_temp_c"]
        )
        return df

    # 1. Valid initial activation
    csv1 = short_tmp_dir / "elc_train1.csv"
    _make_energy_train_frame(seed=42).to_csv(csv1, index=False)
    prep1 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id="bakery",
        csv_path=csv1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    out1 = svc.train_and_evaluate(
        factory_id=fid,
        process_id="bakery",
        prepared=prep1,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="Energy V2 lifecycle initial activation.",
            created_at=prep1.context.created_at,
        ),
    )
    assert out1.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out1.activated is True
    assert out1.model_entry.status == ModelStatus.ACTIVE
    scope = out1.model_entry.version.scope
    v1_id = out1.model_entry.version.model_version_id

    # 2. Repeated prediction without retraining
    pred_df = generate_synthetic_bakery_energy_prediction_frame(num_batches=6, seed=99)
    pred_csv = short_tmp_dir / "elc_pred.csv"
    pred_df.to_csv(pred_csv, index=False)

    def _forbid(*args, **kwargs):
        raise AssertionError("Training or fitting must NEVER occur during prediction!")

    from sklearn.dummy import DummyRegressor
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
    from sklearn.linear_model import Ridge

    profile = detect_core_baseline_profile()
    with monkeypatch.context() as mp:
        mp.setattr(ControlledAutoMLTrainer, "train", _forbid)
        mp.setattr(TabularPreprocessor, "fit", _forbid)
        mp.setattr(DummyRegressor, "fit", _forbid)
        mp.setattr(Ridge, "fit", _forbid)
        mp.setattr(RandomForestRegressor, "fit", _forbid)
        mp.setattr(HistGradientBoostingRegressor, "fit", _forbid)
        if profile == CoreBaselineProfile.WP05_27CCE63:
            from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor

            mp.setattr(CandidatePreprocessor, "fit", _forbid)
            mp.setattr(CandidatePreprocessor, "_fit_validated", _forbid)

        reloaded = FoodBeverageEnergyPipelineService(short_tmp_dir / "el")
        b1 = reloaded.predict(
            factory_id=fid, process_id="bakery", csv_path=pred_csv, contract=contract
        )
        b2 = reloaded.predict(
            factory_id=fid, process_id="bakery", csv_path=pred_csv, contract=contract
        )
    assert b1.successful_count == len(pred_df)
    assert [p.record_id for p in b1.predictions] == [p.record_id for p in b2.predictions]

    # 3. Rejected replacement challenger cannot activate and preserves v1 ACTIVE
    csv2 = short_tmp_dir / "elc_train2_rej.csv"
    df_rej = _make_energy_train_frame(seed=55, prefix="R2_")
    rng_rej = np.random.default_rng(55)
    df_rej["total_electrical_energy_kwh"] = np.maximum(
        10.0,
        df_rej["total_electrical_energy_kwh"] + rng_rej.normal(0.0, 35.0, size=len(df_rej)),
    )
    df_rej.to_csv(csv2, index=False)
    prep2 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id="bakery",
        csv_path=csv2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    out_rej = svc.train_and_evaluate(
        factory_id=fid,
        process_id="bakery",
        prepared=prep2,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=99.0,
            justification="Strict gate to verify Energy V2 rejection.",
            created_at=prep2.context.created_at,
        ),
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=v1_id,
    )
    assert out_rej.evaluation.decision == EvaluationDecision.REJECTED
    assert out_rej.activated is False
    assert out_rej.model_entry.status == ModelStatus.REJECTED
    assert svc.core.model_registry.get_active(scope=scope).version.model_version_id == v1_id
    with pytest.raises(ValueError):
        svc.core.model_registry.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=out_rej.model_entry.version.model_version_id,
                expected_active_model_version_id=v1_id,
                requested_by="test_energy_lifecycle",
                reason="Rejected challenger must not activate.",
            )
        )

    # 4. Accepted-but-not-promoted replacement challenger preserves v1 ACTIVE
    csv3 = short_tmp_dir / "elc_train3_acc.csv"
    _make_energy_train_frame(seed=77, prefix="R3_").to_csv(csv3, index=False)
    prep3 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id="bakery",
        csv_path=csv3,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    out_acc = svc.train_and_evaluate(
        factory_id=fid,
        process_id="bakery",
        prepared=prep3,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="Accepted challenger without authorized replacement promotion.",
            created_at=prep3.context.created_at,
        ),
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=v1_id,
        auto_activate=False,
    )
    assert out_acc.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out_acc.activated is False
    assert out_acc.model_entry.status == ModelStatus.VALIDATED
    with pytest.raises(ValueError, match="PROMOTION_COMPARISON_UNAVAILABLE"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id="bakery",
            prepared=prep3,
            contract=contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=v1_id,
            active_model_mae=1.0,
        )
    assert svc.core.model_registry.get_active(scope=scope).version.model_version_id == v1_id

    # 5. Target leakage rejection during prediction
    with pytest.raises(ValueError, match="must not contain target column"):
        svc.predict(factory_id=fid, process_id="bakery", csv_path=csv1, contract=contract)
