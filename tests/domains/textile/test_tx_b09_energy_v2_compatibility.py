"""TX-B09: Comprehensive Textile Energy V2 WP05 compatibility and integrity suite."""

from __future__ import annotations

import functools
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from taqamind.core.automl import LocalProtectedTestDataProvider
from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor
from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.resource_policy import resolve_internal_csv_policy
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactIntegrityError,
    EvaluationDecision,
    ModelScope,
    ModelStatus,
    PredictionStatus,
    RecordScope,
    RegistryNotFoundError,
    TrainingMode,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
)
from taqamind.domains.textile.common.formulas import (
    compute_knitting_tightness_factor,
    compute_theoretical_nameplate_energy_kwh,
    compute_weaving_thread_density_sum,
)
from taqamind.domains.textile.common.units import GRAMS_TO_KG, INCHES_TO_CM, YARDS_TO_METERS
from taqamind.domains.textile.energy_pipeline import TextileEnergyPipelineService
from taqamind.domains.textile.knitting.contracts import (
    KNITTING_PROCESS_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
)
from taqamind.domains.textile.knitting.energy_contracts import (
    build_knitting_energy_dataset_contract,
    build_knitting_energy_derived_specs,
    build_synthetic_knitting_energy_confirmation,
)
from taqamind.domains.textile.knitting.energy_synthetic import (
    generate_synthetic_knitting_energy_prediction_frame,
    generate_synthetic_knitting_energy_training_frame,
)
from taqamind.domains.textile.knitting.synthetic import generate_synthetic_knitting_training_frame
from taqamind.domains.textile.pipeline import TextilePipelineService
from taqamind.domains.textile.weaving.contracts import (
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
)
from taqamind.domains.textile.weaving.energy_contracts import (
    build_synthetic_weaving_energy_confirmation,
    build_weaving_energy_dataset_contract,
    build_weaving_energy_derived_specs,
)
from taqamind.domains.textile.weaving.energy_synthetic import (
    generate_synthetic_weaving_energy_prediction_frame,
    generate_synthetic_weaving_energy_training_frame,
)
from taqamind.domains.textile.weaving.synthetic import generate_synthetic_weaving_training_frame


def _hash_dir(root: Path, *, exclude_parts: set[str] | None = None) -> dict[str, str]:
    excluded = exclude_parts or set()
    manifest: dict[str, str] = {}
    if not root.exists():
        return manifest
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(part in excluded for part in p.relative_to(root).parts):
            continue
        if p.name.endswith(".lock") or p.name == "index.sqlite3":
            continue
        manifest[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return manifest


def _energy_contract(process_id: str, *, confirmed: bool = True):
    if process_id == WEAVING_PROCESS_ID:
        conf = build_synthetic_weaving_energy_confirmation() if confirmed else None
        return build_weaving_energy_dataset_contract(confirmation=conf)
    conf = build_synthetic_knitting_energy_confirmation() if confirmed else None
    return build_knitting_energy_dataset_contract(confirmation=conf)


def _energy_frames(process_id: str, *, seed: int = 42, n_groups: int = 18):
    if process_id == WEAVING_PROCESS_ID:
        train_df = generate_synthetic_weaving_energy_training_frame(
            num_orders=n_groups, batches_per_order=3, seed=seed
        )
        pred_df = generate_synthetic_weaving_energy_prediction_frame(num_batches=6, seed=seed + 50)
        return train_df, pred_df
    train_df = generate_synthetic_knitting_energy_training_frame(
        num_lots=n_groups, runs_per_lot=3, seed=seed
    )
    pred_df = generate_synthetic_knitting_energy_prediction_frame(num_runs=6, seed=seed + 50)
    return train_df, pred_df


# ---------------------------------------------------------------------------
# TX-B09-A: Declarative Energy feature engineering & numerical equivalence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b09_a_declarative_specs_numerical_equivalence_and_poisoned_recalc(
    tmp_path: Path, process_id: str
) -> None:
    specs = (
        build_weaving_energy_derived_specs()
        if process_id == WEAVING_PROCESS_ID
        else build_knitting_energy_derived_specs()
    )
    assert len(specs) == 2
    for spec in specs:
        assert spec.is_restricted_row_local is True
        assert spec.compute is None
        assert spec.transform is not None

    # Hand-calculated valid cases (10 kW * 2 h * 80% = 16 kWh; 10 * 2 * 100% = 20 kWh)
    nameplate_spec = next(s for s in specs if s.feature_name == "theoretical_nameplate_energy_kwh")
    assert nameplate_spec.transform is not None
    df_calc = pd.DataFrame(
        {
            "machine_rated_power_kw": [10.0, 10.0, 5.5],
            "planned_operating_duration_hr": [2.0, 2.0, 8.0],
            "planned_utilization_pct": [80.0, 100.0, 85.0],
        }
    )
    decl_res = nameplate_spec.transform.evaluate(df_calc)
    legacy_res = compute_theoretical_nameplate_energy_kwh(
        df_calc["machine_rated_power_kw"],
        df_calc["planned_operating_duration_hr"],
        df_calc["planned_utilization_pct"],
    )
    assert np.allclose(decl_res.to_numpy(dtype=float), [16.0, 20.0, 37.4], rtol=1e-12, atol=1e-12)
    assert np.allclose(
        decl_res.to_numpy(dtype=float), legacy_res.to_numpy(dtype=float), rtol=1e-12, atol=1e-12
    )

    # Case B: Missing utilization cell propagates pd.NA under WP05 (no silent 100% fabrication).
    df_missing = pd.DataFrame(
        {
            "machine_rated_power_kw": [10.0, 10.0],
            "planned_operating_duration_hr": [2.0, 2.0],
            "planned_utilization_pct": [80.0, np.nan],
        }
    )
    decl_missing = nameplate_spec.transform.evaluate(df_missing)
    assert float(decl_missing.iloc[0]) == pytest.approx(16.0)
    assert pd.isna(decl_missing.iloc[1])

    # Boolean / nonfinite rejection in RowLocalExpr
    with pytest.raises(ValueError, match="Boolean"):
        nameplate_spec.transform.evaluate(
            pd.DataFrame(
                {
                    "machine_rated_power_kw": [True],
                    "planned_operating_duration_hr": [2.0],
                    "planned_utilization_pct": [80.0],
                }
            )
        )
    with pytest.raises(OverflowError):
        nameplate_spec.transform.evaluate(
            pd.DataFrame(
                {
                    "machine_rated_power_kw": [1e308],
                    "planned_operating_duration_hr": [1e308],
                    "planned_utilization_pct": [80.0],
                }
            )
        )

    # Poisoned precomputed derived columns dropped and recalculated in both TRAINING & PREDICTION
    service = TextileEnergyPipelineService(tmp_path / f"store_{process_id}")
    factory_id = uuid4()
    contract = _energy_contract(process_id, confirmed=True)
    train_df, pred_df = _energy_frames(process_id, seed=42, n_groups=10)

    for purpose, base_df in (
        (DatasetPurpose.TRAINING, train_df),
        (DatasetPurpose.PREDICTION, pred_df),
    ):
        poisoned = base_df.copy()
        poisoned["theoretical_nameplate_energy_kwh"] = 999999.0
        other_col = (
            "total_thread_density_per_inch"
            if process_id == WEAVING_PROCESS_ID
            else "knitting_tightness_factor"
        )
        poisoned[other_col] = 888888.0
        csv_path = tmp_path / f"{process_id}_{purpose.value}_poisoned.csv"
        poisoned.to_csv(csv_path, index=False)

        prep = service.ingest_and_prepare(
            factory_id=factory_id,
            process_id=process_id,
            csv_path=csv_path,
            purpose=purpose,
            contract=contract,
            model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
        )
        csv_policy = resolve_internal_csv_policy(None)
        eng_df = read_verified_csv(
            storage=service.core.dataset_storage,
            factory_id=factory_id,
            reference=prep.artifact.reference,
            reader=SafeCsvReader(resource_policy=csv_policy),
            policy=csv_policy,
        )
        expected_np = compute_theoretical_nameplate_energy_kwh(
            base_df["machine_rated_power_kw"],
            base_df["planned_operating_duration_hr"],
            base_df["planned_utilization_pct"],
        )
        assert np.allclose(
            eng_df["theoretical_nameplate_energy_kwh"].astype(float).to_numpy(),
            expected_np.to_numpy(dtype=float),
            rtol=1e-10,
            atol=1e-10,
        )
        if process_id == WEAVING_PROCESS_ID:
            expected_other = compute_weaving_thread_density_sum(
                base_df["warp_ends_per_inch"], base_df["weft_picks_per_inch"]
            )
        else:
            expected_other = compute_knitting_tightness_factor(
                base_df["yarn_count_tex_1"], base_df["stitch_length_mm"]
            )
        assert np.allclose(
            eng_df[other_col].astype(float).to_numpy(),
            expected_other.to_numpy(dtype=float),
            rtol=1e-10,
            atol=1e-10,
        )


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b09_a_utilization_cases_c_d_e_f_blocked_properly(
    tmp_path: Path, process_id: str
) -> None:
    service = TextileEnergyPipelineService(tmp_path / f"store_{process_id}")
    factory_id = uuid4()
    contract = _energy_contract(process_id, confirmed=True)
    train_df, _ = _energy_frames(process_id, seed=11, n_groups=8)

    # Case C: Absent optional planned_utilization_pct column -> WP05 MISSING_DERIVED_DEPENDENCIES
    df_absent = train_df.drop(columns=["planned_utilization_pct"])
    p_absent = tmp_path / f"{process_id}_absent_util.csv"
    df_absent.to_csv(p_absent, index=False)
    with pytest.raises(ValueError, match="MISSING_DERIVED_DEPENDENCIES"):
        service.ingest_and_prepare(
            factory_id=factory_id,
            process_id=process_id,
            csv_path=p_absent,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )

    # Cases D, E, F: Invalid ("abc"), Zero (0.0), Out-of-range (150.0) -> semantic validation fails
    for label, bad_val in (("invalid_str", "abc"), ("zero", 0.0), ("gt_100", 150.0)):
        df_bad = train_df.copy()
        df_bad["planned_utilization_pct"] = df_bad["planned_utilization_pct"].astype(object)
        df_bad.iloc[0, df_bad.columns.get_loc("planned_utilization_pct")] = bad_val
        p_bad = tmp_path / f"{process_id}_{label}.csv"
        df_bad.to_csv(p_bad, index=False)
        with pytest.raises(ValueError, match="Semantic validation failed"):
            service.ingest_and_prepare(
                factory_id=factory_id,
                process_id=process_id,
                csv_path=p_bad,
                purpose=DatasetPurpose.TRAINING,
                contract=contract,
            )


# ---------------------------------------------------------------------------
# TX-B09-B: Verified CSV, lexical IDs, and Textile physical unit conversions
# ---------------------------------------------------------------------------


def test_tx_b09_b_safe_csv_lexical_ids_and_unit_conversions(tmp_path: Path) -> None:
    service = TextileEnergyPipelineService(tmp_path / "store_units")
    factory_id = uuid4()

    # 1. Weaving: yd -> m, in -> cm, plus lexical ID preservation ("00042", "NA", "001", "1")
    w_contract = _energy_contract(WEAVING_PROCESS_ID, confirmed=True)
    w_df, _ = _energy_frames(WEAVING_PROCESS_ID, seed=7, n_groups=4)
    w_df = w_df.iloc[:6].copy()
    lexical_ids = ["00042", "00007", "NA", "NULL", "001", "1"]
    w_df["batch_record_id"] = lexical_ids
    orig_beam_yd = w_df["planned_beam_length_m"].astype(float).copy()
    orig_width_in = (w_df["fabric_width_cm"].astype(float) / INCHES_TO_CM).copy()
    w_df["fabric_width_cm"] = orig_width_in
    w_csv = tmp_path / "w_imperial.csv"
    w_df.to_csv(w_csv, index=False)

    prep_w = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=w_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=w_contract,
        explicit_source_units={
            "planned_beam_length_m": "yd",
            "fabric_width_cm": "in",
        },
    )
    csv_policy = resolve_internal_csv_policy(None)
    eng_w = read_verified_csv(
        storage=service.core.dataset_storage,
        factory_id=factory_id,
        reference=prep_w.artifact.reference,
        reader=SafeCsvReader(resource_policy=csv_policy),
        policy=csv_policy,
    )
    assert eng_w["batch_record_id"].tolist() == lexical_ids
    assert np.allclose(
        eng_w["planned_beam_length_m"].astype(float).to_numpy(),
        (orig_beam_yd * YARDS_TO_METERS).to_numpy(),
        rtol=1e-9,
        atol=1e-9,
    )
    assert np.allclose(
        eng_w["fabric_width_cm"].astype(float).to_numpy(),
        (orig_width_in * INCHES_TO_CM).to_numpy(),
        rtol=1e-9,
        atol=1e-9,
    )

    # Unsupported unit conversion rejected (pieces -> m, tex -> unitless warp_count_ne)
    for bad_units in ({"planned_beam_length_m": "pieces"}, {"warp_count_ne": "tex"}):
        with pytest.raises(ValueError, match="UNIT_CONVERSION_UNSUPPORTED"):
            service.ingest_and_prepare(
                factory_id=factory_id,
                process_id=WEAVING_PROCESS_ID,
                csv_path=w_csv,
                purpose=DatasetPurpose.TRAINING,
                contract=w_contract,
                explicit_source_units=bad_units,
            )

    # 2. Knitting: g -> kg
    k_contract = _energy_contract(KNITTING_PROCESS_ID, confirmed=True)
    k_df, _ = _energy_frames(KNITTING_PROCESS_ID, seed=8, n_groups=4)
    k_df = k_df.iloc[:6].copy()
    orig_qty_g = (k_df["planned_qty_kg"].astype(float) * 1000.0).copy()
    k_df["planned_qty_kg"] = orig_qty_g
    k_csv = tmp_path / "k_grams.csv"
    k_df.to_csv(k_csv, index=False)

    prep_k = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=KNITTING_PROCESS_ID,
        csv_path=k_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=k_contract,
        explicit_source_units={"planned_qty_kg": "g"},
    )
    eng_k = read_verified_csv(
        storage=service.core.dataset_storage,
        factory_id=factory_id,
        reference=prep_k.artifact.reference,
        reader=SafeCsvReader(resource_policy=csv_policy),
        policy=csv_policy,
    )
    assert np.allclose(
        eng_k["planned_qty_kg"].astype(float).to_numpy(),
        (orig_qty_g * GRAMS_TO_KG).to_numpy(),
        rtol=1e-9,
        atol=1e-9,
    )

    # 3. Malformed CSVs rejected (duplicate header, row-width mismatch)
    dup_csv = tmp_path / "dup_header.csv"
    dup_csv.write_text("a,a\r\n1,2\r\n", encoding="utf-8")
    with pytest.raises(ValueError, match="CSV_DUPLICATE_HEADER|Ingestion failed"):
        service.ingest_and_prepare(
            factory_id=factory_id,
            process_id=WEAVING_PROCESS_ID,
            csv_path=dup_csv,
            purpose=DatasetPurpose.TRAINING,
            contract=w_contract,
        )


# ---------------------------------------------------------------------------
# TX-B09-C, D, E, F: Training identity/reuse, REM02, zero-retraining, promotion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b09_full_lifecycle_reuse_rem02_inference_and_fail_closed_promotion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_id: str,
) -> None:
    store_dir = tmp_path / f"store_{process_id}"
    service = TextileEnergyPipelineService(store_dir)
    factory_id = uuid4()
    contract = _energy_contract(process_id, confirmed=True)
    train_df1, pred_df = _energy_frames(process_id, seed=42, n_groups=18)

    t0 = datetime.now(UTC) - timedelta(hours=1)
    csv1 = tmp_path / f"{process_id}_train1.csv"
    pred_csv = tmp_path / f"{process_id}_pred.csv"
    train_df1.to_csv(csv1, index=False)
    pred_df.to_csv(pred_csv, index=False)

    prep1 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="TX-B09 E2E policy.",
        created_at=t0 - timedelta(minutes=5),
    )

    # 1. Initial training & FIRST_ACTIVATION
    out1 = service.train_and_evaluate(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep1,
        contract=contract,
        policy=policy,
    )
    assert out1.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out1.activated is True
    assert out1.reused is False
    assert out1.reuse_mode == "fresh"
    assert out1.promotion_status == "initially_activated"
    assert out1.model_entry.status == ModelStatus.ACTIVE
    assert out1.reuse_key is not None
    assert out1.reuse_key.contract_sha256 == calculate_contract_fingerprint(contract)
    assert out1.reuse_key.implementation_sha256 == service.core.trainer.implementation_sha256
    assert out1.reuse_key.training_configuration_sha256 == (
        calculate_training_configuration_fingerprint(service.default_training_config(), policy)
    )

    # Verify split fingerprint matches authoritative Core function
    rec_scope = RecordScope(
        factory_id=factory_id,
        domain=out1.manifest.context.domain,
        process=out1.manifest.context.process,
        dataset_id=out1.manifest.context.dataset_id,
        identity_namespace="production_record",
    )
    membership = service.core.lineage_registry.get_membership(
        scope=rec_scope, dataset_revision_id=prep1.artifact.metadata.revision_id
    )
    assert out1.reuse_key.split_sha256 == calculate_split_fingerprint(out1.manifest, membership)

    # 2. Completed-workflow reuse on identical re-prepared CSV (zero fitting, zero protected eval)
    prep1_retry = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    fit_calls = 0
    eval_calls = 0
    orig_train = ControlledAutoMLTrainer.train
    orig_eval = ProtectedFinalEvaluator.evaluate

    def _spy_train(*args, **kwargs):
        nonlocal fit_calls
        fit_calls += 1
        return orig_train(*args, **kwargs)

    def _spy_eval(*args, **kwargs):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(*args, **kwargs)

    monkeypatch.setattr(ControlledAutoMLTrainer, "train", _spy_train)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", _spy_eval)

    out1_retry = service.train_and_evaluate(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep1_retry,
        contract=contract,
        policy=policy,
    )
    assert fit_calls == 0
    assert eval_calls == 0
    assert out1_retry.reused is True
    assert out1_retry.reuse_mode == "completed_workflow"
    assert out1_retry.activated is False
    assert out1_retry.promotion_status == "completed_workflow_reuse"
    assert out1_retry.model_entry.version.model_version_id == (
        out1.model_entry.version.model_version_id
    )
    assert len(service.core.model_registry.list_versions(scope=out1.model_entry.version.scope)) == 1

    monkeypatch.setattr(ControlledAutoMLTrainer, "train", orig_train)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", orig_eval)

    # 3. Positive control + zero-retraining inference + REM02 historical lineage immutability
    lineage_before = _hash_dir(
        store_dir / "lineage_registry", exclude_parts={"prediction_observations"}
    )
    assert lineage_before, "Historical lineage manifest must be non-empty."
    training_before = _hash_dir(store_dir / "training_registry")
    models_before = _hash_dir(store_dir / "model_registry")

    transform_calls = 0
    orig_transform = CandidatePreprocessor.transform

    def _spy_transform(self, *args, **kwargs):
        nonlocal transform_calls
        transform_calls += 1
        return orig_transform(self, *args, **kwargs)

    def _forbid(*args, **kwargs):
        raise AssertionError("Fitting/training/evaluation forbidden during prediction!")

    monkeypatch.setattr(CandidatePreprocessor, "transform", _spy_transform)
    monkeypatch.setattr(CandidatePreprocessor, "fit", _forbid)
    monkeypatch.setattr(CandidatePreprocessor, "_fit_validated", _forbid)
    monkeypatch.setattr(ControlledAutoMLTrainer, "train", _forbid)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", _forbid)

    # Positive control: guard catches attempted fit
    with pytest.raises(AssertionError, match="forbidden"):
        CandidatePreprocessor.fit(None, None)  # type: ignore[arg-type]

    reloaded = TextileEnergyPipelineService(store_dir)
    batch1 = reloaded.predict(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=pred_csv,
        contract=contract,
    )
    batch2 = reloaded.predict(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=pred_csv,
        contract=contract,
    )
    assert transform_calls >= 2
    assert batch1.successful_count == len(pred_df)
    assert all(p.status == PredictionStatus.SUCCEEDED for p in batch1.predictions)
    preds1 = np.array([p.predicted_value for p in batch1.predictions], dtype=float)
    preds2 = np.array([p.predicted_value for p in batch2.predictions], dtype=float)
    assert np.array_equal(preds1, preds2)
    assert np.allclose(preds1, preds2, rtol=1e-12, atol=1e-12)

    # Historical lineage, training registry, and model registry byte-for-byte unchanged
    assert (
        _hash_dir(store_dir / "lineage_registry", exclude_parts={"prediction_observations"})
        == lineage_before
    )
    assert _hash_dir(store_dir / "training_registry") == training_before
    assert _hash_dir(store_dir / "model_registry") == models_before

    # Restore training/eval methods before retraining & fail-closed promotion test
    monkeypatch.undo()

    # 4. Challenger retraining -> fail-closed promotion + active model continuity
    train_df2, _ = _energy_frames(process_id, seed=99, n_groups=18)
    id_col = "batch_record_id" if process_id == WEAVING_PROCESS_ID else "run_id"
    grp_col = "order_id" if process_id == WEAVING_PROCESS_ID else "order_lot_id"
    train_df2[id_col] = "V2_" + train_df2[id_col].astype(str)
    train_df2[grp_col] = "V2_" + train_df2[grp_col].astype(str)
    csv2 = tmp_path / f"{process_id}_train2.csv"
    train_df2.to_csv(csv2, index=False)

    t1 = datetime.now(UTC) - timedelta(minutes=5)
    prep2 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t1,
    )
    protected_opens = 0
    orig_open_test = LocalProtectedTestDataProvider.open_test

    @functools.wraps(orig_open_test)
    def _count_open_test(*args, **kwargs):
        nonlocal protected_opens
        protected_opens += 1
        return orig_open_test(*args, **kwargs)

    monkeypatch.setattr(LocalProtectedTestDataProvider, "open_test", _count_open_test)

    out2 = service.train_and_evaluate(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep2,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B09 challenger policy.",
            created_at=t1 - timedelta(minutes=5),
        ),
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=out1.model_entry.version.model_version_id,
    )
    assert protected_opens == 1
    assert out2.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out2.activated is False
    assert out2.promotion_status == "blocked_no_comparable_evidence"
    assert out2.promotion_reason is not None and "CIR-TEXTILE-004" in out2.promotion_reason
    assert out2.model_entry.status == ModelStatus.VALIDATED
    assert out2.model_entry.version.version_number == 2

    scope = out1.model_entry.version.scope
    active_after = service.core.model_registry.get_active(scope=scope)
    assert active_after is not None
    assert active_after.version.model_version_id == out1.model_entry.version.model_version_id
    assert (
        active_after.version.artifact.content_sha256
        == out1.model_entry.version.artifact.content_sha256
    )

    # Active-model prediction continuity after blocked challenger promotion
    batch_after = service.predict(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=pred_csv,
        contract=contract,
    )
    preds_after = np.array([p.predicted_value for p in batch_after.predictions], dtype=float)
    assert np.array_equal(preds_after, preds1)
    assert np.allclose(preds_after, preds1, rtol=1e-12, atol=1e-12)


# ---------------------------------------------------------------------------
# Scope validation, invalid retraining refs, corrupt artifacts, Waste/Energy isolation
# ---------------------------------------------------------------------------


def test_tx_b09_scope_guards_retraining_refs_and_energy_waste_separation(tmp_path: Path) -> None:
    shared_store = tmp_path / "shared_store"
    energy_svc = TextileEnergyPipelineService(shared_store)
    waste_svc = TextilePipelineService(shared_store)
    factory_a = uuid4()
    factory_b = uuid4()

    w_energy_contract = _energy_contract(WEAVING_PROCESS_ID, confirmed=True)
    w_energy_df, _ = _energy_frames(WEAVING_PROCESS_ID, seed=13, n_groups=16)
    e_csv = tmp_path / "e_train.csv"
    w_energy_df.to_csv(e_csv, index=False)

    t0 = datetime.now(UTC) - timedelta(minutes=30)
    prep_e = energy_svc.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=e_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=w_energy_contract,
        created_at=t0,
    )

    # Wrong factory_id / process_id rejected upfront
    with pytest.raises(ValueError, match="factory_id"):
        energy_svc.train_and_evaluate(
            factory_id=factory_b,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_e,
            contract=w_energy_contract,
        )
    with pytest.raises(ValueError, match="process_id"):
        energy_svc.train_and_evaluate(
            factory_id=factory_a,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep_e,
            contract=w_energy_contract,
        )

    # Invalid / missing previous_model_version_id in RETRAINING rejected upfront
    with pytest.raises(ValueError, match="previous_model_version_id"):
        energy_svc.train_and_evaluate(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_e,
            contract=w_energy_contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=None,
        )
    with pytest.raises(RegistryNotFoundError):
        energy_svc.train_and_evaluate(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_e,
            contract=w_energy_contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=uuid4(),
        )

    # Train Energy V2 AND Waste V1 in the SAME shared storage root -> task scopes strictly isolated
    out_e = energy_svc.train_and_evaluate(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_e,
        contract=w_energy_contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="shared store energy",
            created_at=t0 - timedelta(minutes=5),
        ),
    )
    assert out_e.activated is True

    waste_contract = build_weaving_dataset_contract(
        confirmation=build_synthetic_weaving_confirmation()
    )
    waste_df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    w_csv = tmp_path / "w_waste_train.csv"
    waste_df.to_csv(w_csv, index=False)
    prep_w = waste_svc.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=w_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=waste_contract,
    )
    out_w = waste_svc.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_w,
        contract=waste_contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=0.01,
            justification="shared store waste",
            created_at=prep_w.context.created_at,
        ),
    )
    assert out_w.activated is True
    assert out_w.model_version is not None
    assert out_w.model_version.identity.task_id != out_e.model_entry.version.identity.task_id

    # Verify Energy & Waste active models coexist independently in shared storage
    e_active = energy_svc.core.model_registry.get_active(
        scope=ModelScope.from_identity(out_e.model_entry.version.identity)
    )
    w_active = waste_svc.stores.model_registry.get_active(
        scope=ModelScope.from_identity(out_w.model_version.identity)
    )
    assert e_active is not None and w_active is not None
    assert e_active.version.model_version_id == out_e.model_entry.version.model_version_id
    assert w_active.version.model_version_id == out_w.model_version.model_version_id

    # Corrupt model artifact triggers ArtifactIntegrityError on open_verified
    art_id = out_e.model_entry.version.artifact.artifact_id
    art_path = next(shared_store.rglob(f"*{art_id}*"))
    art_path.write_bytes(b"corrupted-model-bytes")
    with pytest.raises(ArtifactIntegrityError):
        with energy_svc.core.model_storage.open_verified(
            factory_id=factory_a, reference=out_e.model_entry.version.artifact
        ):
            pass


def test_tx_b09_knitting_waste_and_energy_shared_storage_separation(tmp_path: Path) -> None:
    """Confirm Knitting Energy V2 and Knitting Waste V1 task scopes remain independent."""
    shared_store = tmp_path / "shared_knit"
    energy_svc = TextileEnergyPipelineService(shared_store)
    waste_svc = TextilePipelineService(shared_store)
    factory_id = uuid4()
    t0 = datetime.now(UTC) - timedelta(minutes=20)

    k_e_contract = _energy_contract(KNITTING_PROCESS_ID, confirmed=True)
    k_e_df, _ = _energy_frames(KNITTING_PROCESS_ID, seed=19, n_groups=16)
    e_csv = tmp_path / "ke.csv"
    k_e_df.to_csv(e_csv, index=False)
    prep_e = energy_svc.ingest_and_prepare(
        factory_id=factory_id,
        process_id=KNITTING_PROCESS_ID,
        csv_path=e_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=k_e_contract,
        created_at=t0,
    )
    out_e = energy_svc.train_and_evaluate(
        factory_id=factory_id,
        process_id=KNITTING_PROCESS_ID,
        prepared=prep_e,
        contract=k_e_contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="knit shared energy",
            created_at=t0 - timedelta(minutes=5),
        ),
    )
    assert out_e.activated is True

    k_w_contract = build_knitting_dataset_contract(
        confirmation=build_synthetic_knitting_confirmation()
    )
    k_w_df = generate_synthetic_knitting_training_frame(num_lots=30, runs_per_lot=3, seed=42)
    w_csv = tmp_path / "kw.csv"
    k_w_df.to_csv(w_csv, index=False)
    prep_w = waste_svc.ingest_and_prepare(
        factory_id=factory_id,
        process_id=KNITTING_PROCESS_ID,
        csv_path=w_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=k_w_contract,
    )
    out_w = waste_svc.train(
        factory_id=factory_id,
        process_id=KNITTING_PROCESS_ID,
        prepared=prep_w,
        contract=k_w_contract,
    )
    assert out_w.activated is True
    assert out_w.model_version is not None
    assert out_w.model_version.identity.task_id != out_e.model_entry.version.identity.task_id

    # Verify DeterministicFeatureEngineer configuration fingerprint sensitivity
    eng_w = DeterministicFeatureEngineer(
        energy_svc.core.dataset_storage, derived_specs=build_weaving_energy_derived_specs()
    )
    eng_k = DeterministicFeatureEngineer(
        energy_svc.core.dataset_storage, derived_specs=build_knitting_energy_derived_specs()
    )
    assert eng_w._configuration_sha256 != eng_k._configuration_sha256
