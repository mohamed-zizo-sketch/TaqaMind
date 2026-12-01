"""TX-B09-H: Energy V2 hardening — missing utilization, inference integrity, and reuse recovery."""

from __future__ import annotations

import functools
import hashlib
import math
import pickle
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import ElasticNet, LogisticRegression, Ridge

from taqamind.core.automl import (
    ControlledAutoMLTrainer,
    LocalEvaluationRegistry,
    LocalProtectedTestDataProvider,
    LocalTrainingRegistry,
    TabularPreprocessor,
)
from taqamind.core.automl.candidate_bundle import bundle_prediction
from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor
from taqamind.core.automl.data_access import convert_dataframe_by_contract
from taqamind.core.automl.trainer import (
    CandidateHurdleEstimator,
    HistoricalRateEstimator,
    HurdleRegressorEstimator,
    MeasuredHistoricalRateEstimator,
)
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.resource_policy import resolve_internal_csv_policy
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    AcceptancePolicy,
    CandidateStatus,
    DataAccessDeniedError,
    EvaluationDecision,
    ModelStatus,
    PredictionStatus,
    RegistryNotFoundError,
)
from taqamind.core.lineage import LocalRecordLineageRegistry, RecordMembershipBuilder
from taqamind.core.preprocessing import TabularPreprocessor as LegacySklearnTabularPreprocessor
from taqamind.core.registry import LocalModelArtifactStorage, LocalModelRegistry
from taqamind.core.splitting import LocalRecordUsageRegistry, LocalSplitRegistry
from taqamind.domains.textile.energy_pipeline import (
    PreparedEnergyDataset,
    TextileEnergyPipelineService,
)
from taqamind.domains.textile.knitting.contracts import KNITTING_PROCESS_ID
from taqamind.domains.textile.knitting.energy_contracts import (
    build_knitting_energy_dataset_contract,
    build_synthetic_knitting_energy_confirmation,
)
from taqamind.domains.textile.knitting.energy_synthetic import (
    generate_synthetic_knitting_energy_prediction_frame,
    generate_synthetic_knitting_energy_training_frame,
)
from taqamind.domains.textile.weaving.contracts import WEAVING_PROCESS_ID
from taqamind.domains.textile.weaving.energy_contracts import (
    build_synthetic_weaving_energy_confirmation,
    build_weaving_energy_dataset_contract,
)
from taqamind.domains.textile.weaving.energy_synthetic import (
    generate_synthetic_weaving_energy_prediction_frame,
    generate_synthetic_weaving_energy_training_frame,
)

try:
    from xgboost import XGBRegressor
except ImportError:  # pragma: no cover - optional dependency
    XGBRegressor = None

_CONCRETE_ESTIMATOR_CLASSES: tuple[type, ...] = (
    DummyRegressor,
    MeasuredHistoricalRateEstimator,
    HistoricalRateEstimator,
    Ridge,
    ElasticNet,
    RandomForestRegressor,
    HistGradientBoostingRegressor,
    CandidateHurdleEstimator,
    HurdleRegressorEstimator,
    LogisticRegression,
) + ((XGBRegressor,) if XGBRegressor is not None else ())

_IMMUTABLE_STORE_DIRS: tuple[str, ...] = (
    "lineage_registry",
    "split_registry",
    "usage_registry",
    "training_registry",
    "evaluation_registry",
    "model_registry",
    "model_storage",
    "dev_partitions",
    "test_partitions",
)


def _capture_immutable_store_manifest(store_dir: Path) -> dict[str, dict[str, str]]:
    """Hash all authoritative immutable store files, excluding prediction_observations/locks."""
    out: dict[str, dict[str, str]] = {}
    for dirname in _IMMUTABLE_STORE_DIRS:
        sub = store_dir / dirname
        files: dict[str, str] = {}
        if sub.exists():
            for p in sorted(sub.rglob("*")):
                if not p.is_file():
                    continue
                if dirname == "lineage_registry" and "prediction_observations" in p.parts:
                    continue
                if p.name.endswith(".lock") or p.name == "index.sqlite3":
                    continue
                files[p.relative_to(sub).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
        out[dirname] = files
    return out


def _energy_contract(process_id: str):
    if process_id == WEAVING_PROCESS_ID:
        return build_weaving_energy_dataset_contract(
            confirmation=build_synthetic_weaving_energy_confirmation()
        )
    return build_knitting_energy_dataset_contract(
        confirmation=build_synthetic_knitting_energy_confirmation()
    )


def _energy_frames(process_id: str, *, seed: int = 42, n_groups: int = 18):
    if process_id == WEAVING_PROCESS_ID:
        return (
            generate_synthetic_weaving_energy_training_frame(
                num_orders=n_groups, batches_per_order=3, seed=seed
            ),
            generate_synthetic_weaving_energy_prediction_frame(num_batches=6, seed=seed + 50),
        )
    return (
        generate_synthetic_knitting_energy_training_frame(
            num_lots=n_groups, runs_per_lot=3, seed=seed
        ),
        generate_synthetic_knitting_energy_prediction_frame(num_runs=6, seed=seed + 50),
    )


@contextmanager
def _install_energy_inference_guards(
    monkeypatch: pytest.MonkeyPatch,
    *,
    estimator_cls: type,
):
    """Install TX-B07-grade class-level fitting & lifecycle mutation guards + positive counters."""
    counters: dict[str, int] = {
        "open_bundle": 0,
        "preprocessor_transform": 0,
        "estimator_predict": 0,
    }

    def _forbid(label: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"FORBIDDEN_DURING_PREDICTION: {label} was invoked.")

        return _fn

    with monkeypatch.context() as mp:
        mp.setattr(ControlledAutoMLTrainer, "train", _forbid("ControlledAutoMLTrainer.train"))
        mp.setattr(
            ControlledAutoMLTrainer,
            "_fit_candidate",
            _forbid("ControlledAutoMLTrainer._fit_candidate"),
        )
        mp.setattr(CandidatePreprocessor, "fit", _forbid("CandidatePreprocessor.fit"))
        mp.setattr(
            CandidatePreprocessor, "_fit_validated", _forbid("CandidatePreprocessor._fit_validated")
        )
        mp.setattr(TabularPreprocessor, "fit", _forbid("TabularPreprocessor.fit"))
        mp.setattr(
            LegacySklearnTabularPreprocessor, "fit", _forbid("LegacySklearnTabularPreprocessor.fit")
        )
        mp.setattr(
            LegacySklearnTabularPreprocessor,
            "fit_transform",
            _forbid("LegacySklearnTabularPreprocessor.fit_transform"),
        )

        for cls in _CONCRETE_ESTIMATOR_CLASSES:
            mp.setattr(cls, "fit", _forbid(f"{cls.__name__}.fit"))
            if hasattr(cls, "partial_fit"):
                mp.setattr(cls, "partial_fit", _forbid(f"{cls.__name__}.partial_fit"))

        mp.setattr(
            LocalTrainingRegistry,
            "register_intent",
            _forbid("LocalTrainingRegistry.register_intent"),
        )
        mp.setattr(
            LocalTrainingRegistry,
            "register_result",
            _forbid("LocalTrainingRegistry.register_result"),
        )
        mp.setattr(
            LocalSplitRegistry, "register_split", _forbid("LocalSplitRegistry.register_split")
        )
        mp.setattr(
            LocalSplitRegistry,
            "register_leakage_validation",
            _forbid("LocalSplitRegistry.register_leakage_validation"),
        )
        mp.setattr(
            LocalSplitRegistry,
            "issue_training_authorization",
            _forbid("LocalSplitRegistry.issue_training_authorization"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "register_selection",
            _forbid("LocalEvaluationRegistry.register_selection"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "reserve_test_access",
            _forbid("LocalEvaluationRegistry.reserve_test_access"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "mark_test_exposed",
            _forbid("LocalEvaluationRegistry.mark_test_exposed"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "register_evaluation",
            _forbid("LocalEvaluationRegistry.register_evaluation"),
        )
        mp.setattr(ProtectedFinalEvaluator, "evaluate", _forbid("ProtectedFinalEvaluator.evaluate"))
        mp.setattr(
            LocalProtectedTestDataProvider,
            "prepare",
            _forbid("LocalProtectedTestDataProvider.prepare"),
        )
        mp.setattr(
            LocalProtectedTestDataProvider,
            "open_test",
            _forbid("LocalProtectedTestDataProvider.open_test"),
        )
        mp.setattr(
            LocalRecordUsageRegistry,
            "record_usage",
            _forbid("LocalRecordUsageRegistry.record_usage"),
        )
        mp.setattr(
            LocalRecordUsageRegistry,
            "record_usage_if_test_unexposed",
            _forbid("LocalRecordUsageRegistry.record_usage_if_test_unexposed"),
        )
        mp.setattr(
            LocalModelRegistry,
            "register_candidate",
            _forbid("LocalModelRegistry.register_candidate"),
        )
        mp.setattr(
            LocalModelRegistry, "apply_evaluation", _forbid("LocalModelRegistry.apply_evaluation")
        )
        mp.setattr(LocalModelRegistry, "transition", _forbid("LocalModelRegistry.transition"))
        mp.setattr(
            RecordMembershipBuilder,
            "build_and_register",
            _forbid("RecordMembershipBuilder.build_and_register"),
        )
        for hist_method in (
            "register_identity",
            "register_version",
            "register_membership",
            "register_batch",
        ):
            if hasattr(LocalRecordLineageRegistry, hist_method):
                mp.setattr(
                    LocalRecordLineageRegistry,
                    hist_method,
                    _forbid(f"LocalRecordLineageRegistry.{hist_method}"),
                )

        # Positive authorized execution counters
        orig_open = LocalModelArtifactStorage.open_verified
        orig_transform = CandidatePreprocessor.transform
        orig_predict = estimator_cls.predict

        @functools.wraps(orig_open)
        def _count_open(self, *args: Any, **kwargs: Any):
            counters["open_bundle"] += 1
            return orig_open(self, *args, **kwargs)

        @functools.wraps(orig_transform)
        def _count_transform(self, *args: Any, **kwargs: Any):
            counters["preprocessor_transform"] += 1
            return orig_transform(self, *args, **kwargs)

        @functools.wraps(orig_predict)
        def _count_predict(self, *args: Any, **kwargs: Any):
            counters["estimator_predict"] += 1
            return orig_predict(self, *args, **kwargs)

        mp.setattr(LocalModelArtifactStorage, "open_verified", _count_open)
        mp.setattr(CandidatePreprocessor, "transform", _count_transform)
        mp.setattr(estimator_cls, "predict", _count_predict)
        yield counters


# ---------------------------------------------------------------------------
# TX-B09-F02: Missing utilization runtime characterization (Scenarios A-F)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b09_f02_missing_utilization_runtime_characterization(
    tmp_path: Path, process_id: str
) -> None:
    """Characterize missing utilization cells across prepare, Profile.RATE, training, & predict."""
    csv_policy = resolve_internal_csv_policy(None)
    contract = _energy_contract(process_id)
    base_train, base_pred = _energy_frames(process_id, seed=42, n_groups=18)
    t0 = datetime.now(UTC) - timedelta(hours=1)
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="TX-B09-F02 missing utilization characterization",
        created_at=t0 - timedelta(minutes=5),
    )

    # Case B1: Missing utilization in ALL partitions (including validation) ->
    # 1) Cleaning preserves missingness; feature engineering propagates pd.NA (no 100% fallback).
    # 2) Profile.RATE NEVER imputes missing denominators; MeasuredHistoricalRateEstimator fails
    #    closed on validation rows with missing denominator, while ridge/hgb train normally.
    svc_b = TextileEnergyPipelineService(tmp_path / f"store_b_{process_id}")
    fid_b = uuid4()
    train_b = base_train.copy()
    # Put NaN on every 3rd row so train, validation, and test partitions all contain missing cells.
    train_b.loc[train_b.index % 3 == 0, "planned_utilization_pct"] = np.nan
    csv_b = tmp_path / f"{process_id}_b_all_splits.csv"
    train_b.to_csv(csv_b, index=False)

    prep_b = svc_b.ingest_and_prepare(
        factory_id=fid_b,
        process_id=process_id,
        csv_path=csv_b,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    eng_b = read_verified_csv(
        storage=svc_b.core.dataset_storage,
        factory_id=fid_b,
        reference=prep_b.artifact.reference,
        reader=SafeCsvReader(resource_policy=csv_policy),
        policy=csv_policy,
    )
    expected_na = int(train_b["planned_utilization_pct"].isna().sum())
    assert int(pd.to_numeric(eng_b["planned_utilization_pct"], errors="coerce").isna().sum()) == (
        expected_na
    )
    assert (
        int(pd.to_numeric(eng_b["theoretical_nameplate_energy_kwh"], errors="coerce").isna().sum())
        == expected_na
    )

    out_b = svc_b.train_and_evaluate(
        factory_id=fid_b,
        process_id=process_id,
        prepared=prep_b,
        contract=contract,
        policy=policy,
    )
    by_family = {
        str(out_b.training_run.configuration.get_candidate(r.candidate_id).family): r
        for r in out_b.training_run.results
    }
    # MeasuredHistoricalRateEstimator must NOT fabricate/impute missing validation denominators!
    assert by_family["historical_rate"].status != CandidateStatus.SUCCEEDED
    assert by_family["ridge"].status == CandidateStatus.SUCCEEDED
    assert by_family["hist_gradient_boosting"].status == CandidateStatus.SUCCEEDED
    assert out_b.activated is True

    # Prediction with missing utilization cells on active ridge model:
    # - ridge imputes predictor via fitted training median -> non-null finite nonnegative kWh
    # - derived_rate cannot divide by missing theoretical_nameplate_energy_kwh -> value is None
    pred_b = base_pred.copy()
    pred_b.loc[pred_b.index[:2], "planned_utilization_pct"] = np.nan
    pred_b_csv = tmp_path / f"{process_id}_b_pred.csv"
    pred_b.to_csv(pred_b_csv, index=False)

    batch_b = svc_b.predict(
        factory_id=fid_b, process_id=process_id, csv_path=pred_b_csv, contract=contract
    )
    assert len(batch_b.predictions) == len(pred_b)
    assert batch_b.successful_count == len(pred_b)
    for idx, pred in enumerate(batch_b.predictions):
        assert pred.status == PredictionStatus.SUCCEEDED
        assert pred.predicted_value is not None
        assert math.isfinite(pred.predicted_value)
        assert pred.predicted_value >= 0.0
        if idx < 2:
            assert pred.derived_rate is None or pred.derived_rate.value is None
        else:
            assert pred.derived_rate is not None and pred.derived_rate.value is not None


# ---------------------------------------------------------------------------
# TX-B09-F03 & TX-B09-F04: TX-B07-grade Energy V2 inference integrity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b09_f03_f04_comprehensive_energy_inference_integrity_and_physical_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_id: str,
) -> None:
    """Verify zero-retraining, positive bundle execution, 7 scenarios, & full store immutability."""
    store_dir = tmp_path / f"store_inf_{process_id}"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = _energy_contract(process_id)
    train_df, pred_df = _energy_frames(process_id, seed=42, n_groups=18)
    t0 = datetime.now(UTC) - timedelta(hours=1)

    train_csv = tmp_path / f"{process_id}_train.csv"
    pred_csv = tmp_path / f"{process_id}_pred.csv"
    train_df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)

    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=process_id,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out = svc.train_and_evaluate(
        factory_id=fid,
        process_id=process_id,
        prepared=prep,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B09-F03 inference integrity",
            created_at=t0 - timedelta(minutes=5),
        ),
    )
    assert out.activated is True
    active_entry = svc.core.model_registry.get_active(scope=out.model_entry.version.scope)
    assert active_entry is not None

    # Inspect actual persisted fitted bundle to get concrete estimator class
    with svc.core.model_storage.open_verified(
        factory_id=fid, reference=active_entry.version.artifact
    ) as stream:
        bundle = pickle.load(stream)
    estimator_cls = type(bundle["estimator"])

    # Capture non-empty immutable store manifest across all 9 directories
    manifest_before = _capture_immutable_store_manifest(store_dir)
    for req_dir in (
        "lineage_registry",
        "split_registry",
        "usage_registry",
        "training_registry",
        "evaluation_registry",
        "model_registry",
        "model_storage",
    ):
        assert manifest_before[req_dir], f"Expected non-empty authoritative store '{req_dir}'."

    # Prepare additional scenario CSVs:
    # 1) Existing historical business keys (without target column)
    hist_keys_df = train_df.drop(columns=["total_electrical_energy_kwh"]).iloc[:4].copy()
    hist_keys_csv = tmp_path / f"{process_id}_hist_keys.csv"
    hist_keys_df.to_csv(hist_keys_csv, index=False)

    # 2) Changed predictors on new business keys
    changed_df = pred_df.copy()
    id_col = "batch_record_id" if process_id == WEAVING_PROCESS_ID else "run_id"
    changed_df[id_col] = "CHG_" + changed_df[id_col].astype(str)
    changed_df["planned_operating_duration_hr"] = (
        changed_df["planned_operating_duration_hr"].astype(float) + 2.5
    )
    changed_csv = tmp_path / f"{process_id}_changed.csv"
    changed_df.to_csv(changed_csv, index=False)

    # 3) Identical CSV copy (re-ingestion)
    pred_copy_csv = tmp_path / f"{process_id}_pred_copy.csv"
    pred_copy_csv.write_bytes(pred_csv.read_bytes())

    with _install_energy_inference_guards(monkeypatch, estimator_cls=estimator_cls) as counters:
        # Positive controls: guards catch attempted fitting & mutation
        with pytest.raises(AssertionError, match="FORBIDDEN_DURING_PREDICTION"):
            CandidatePreprocessor.fit(None, None)  # type: ignore[arg-type]
        with pytest.raises(AssertionError, match="FORBIDDEN_DURING_PREDICTION"):
            estimator_cls().fit(np.zeros((2, 2)), np.zeros(2))

        # Fresh service reload + multiple predictions + all 7 scenarios
        reloaded = TextileEnergyPipelineService(store_dir)
        b1 = reloaded.predict(
            factory_id=fid, process_id=process_id, csv_path=pred_csv, contract=contract
        )
        b2 = reloaded.predict(
            factory_id=fid, process_id=process_id, csv_path=pred_copy_csv, contract=contract
        )
        b_hist = reloaded.predict(
            factory_id=fid, process_id=process_id, csv_path=hist_keys_csv, contract=contract
        )
        b_chg = reloaded.predict(
            factory_id=fid, process_id=process_id, csv_path=changed_csv, contract=contract
        )

        # Same registered ENGINEERED artifact retry directly via CorePredictionEngine.predict
        prep_pred = reloaded.ingest_and_prepare(
            factory_id=fid,
            process_id=process_id,
            csv_path=pred_csv,
            purpose=DatasetPurpose.PREDICTION,
            contract=contract,
            model_version_id=active_entry.version.model_version_id,
        )
        b_same_art_1 = reloaded.core.prediction_engine.predict(
            context=prep_pred.context,
            artifact=prep_pred.artifact,
            contract=contract,
            model=active_entry.version.identity,
        )
        b_same_art_2 = reloaded.core.prediction_engine.predict(
            context=prep_pred.context,
            artifact=prep_pred.artifact,
            contract=contract,
            model=active_entry.version.identity,
        )

        # Positive execution counters verified
        assert counters["open_bundle"] >= 6
        assert counters["preprocessor_transform"] >= 6
        assert counters["estimator_predict"] >= 6

        # Compare numerical predictions against direct bundle_prediction on verified engineered CSV
        csv_policy = resolve_internal_csv_policy(None)
        eng_pred_df = read_verified_csv(
            storage=reloaded.core.dataset_storage,
            factory_id=fid,
            reference=prep_pred.artifact.reference,
            reader=SafeCsvReader(resource_policy=csv_policy),
            policy=csv_policy,
        )
        typed_df = convert_dataframe_by_contract(eng_pred_df, contract=contract)
        direct_preds = np.asarray(
            bundle_prediction(
                bundle,
                typed_df,
                contract=contract,
                family=active_entry.version.candidate.family,
            ),
            dtype=float,
        )
        if bundle.get("must_be_non_negative", False):
            direct_preds = np.maximum(0.0, direct_preds)

    # Physical output & exact numerical parity checks (TX-B09-F04)
    for batch, expected_len in (
        (b1, len(pred_df)),
        (b2, len(pred_df)),
        (b_hist, len(hist_keys_df)),
        (b_chg, len(changed_df)),
        (b_same_art_1, len(pred_df)),
        (b_same_art_2, len(pred_df)),
    ):
        assert len(batch.predictions) == expected_len
        assert batch.successful_count == expected_len
        assert batch.model.model_version_id == active_entry.version.model_version_id
        assert [p.row_position for p in batch.predictions] == list(range(expected_len))
        for p in batch.predictions:
            assert p.status == PredictionStatus.SUCCEEDED
            assert p.predicted_value is not None
            assert math.isfinite(p.predicted_value)
            assert p.predicted_value >= 0.0

    p1 = np.array([p.predicted_value for p in b1.predictions], dtype=float)
    p2 = np.array([p.predicted_value for p in b2.predictions], dtype=float)
    ps1 = np.array([p.predicted_value for p in b_same_art_1.predictions], dtype=float)
    ps2 = np.array([p.predicted_value for p in b_same_art_2.predictions], dtype=float)
    assert np.array_equal(p1, p2)
    assert np.array_equal(p1, ps1)
    assert np.array_equal(ps1, ps2)
    assert np.allclose(p1, direct_preds, rtol=1e-12, atol=1e-12)

    # Full 9-directory immutable store manifest byte-for-byte unchanged
    assert _capture_immutable_store_manifest(store_dir) == manifest_before


# ---------------------------------------------------------------------------
# TX-B09-F05: Training reuse recovery states (A-D), policy & scope provenance
# ---------------------------------------------------------------------------


def test_tx_b09_f05_training_reuse_states_policy_governance_and_scope_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify States A/B/C/D, non-retrospective policy, config mismatch, & 5 scope guards."""
    store_dir = tmp_path / "store_f05"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = _energy_contract(WEAVING_PROCESS_ID)
    train_df, _ = _energy_frames(WEAVING_PROCESS_ID, seed=42, n_groups=18)
    csv_path = tmp_path / "f05_train.csv"
    train_df.to_csv(csv_path, index=False)

    t0 = datetime.now(UTC) - timedelta(hours=1)
    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )

    # 1. All 5 scope mismatches + unregistered/tampered artifact provenance rejected upfront
    with pytest.raises(ValueError, match="factory_id"):
        svc.train_and_evaluate(
            factory_id=uuid4(),
            process_id=WEAVING_PROCESS_ID,
            prepared=prep,
            contract=contract,
        )
    with pytest.raises(ValueError, match="process_id"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep,
            contract=contract,
        )
    with pytest.raises(ValueError, match="task_id"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context.model_copy(update={"task_id": "wrong_task"}),
                artifact=prep.artifact,
            ),
            contract=contract,
        )
    with pytest.raises(ValueError, match="dataset_id"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context.model_copy(update={"dataset_id": "wrong_dataset"}),
                artifact=prep.artifact,
            ),
            contract=contract,
        )
    with pytest.raises(ValueError, match="DatasetPurpose.TRAINING"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context.model_copy(
                    update={"purpose": DatasetPurpose.PREDICTION, "model_version_id": uuid4()}
                ),
                artifact=prep.artifact,
            ),
            contract=contract,
        )
    # Unregistered revision_id rejected by dataset_registry provenance check
    with pytest.raises(RegistryNotFoundError):
        forged_meta = prep.artifact.metadata.model_copy(update={"revision_id": uuid4()})
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context,
                artifact=prep.artifact.model_copy(update={"metadata": forged_meta}),
            ),
            contract=contract,
        )

    # 2. State A: Persisted training result WITHOUT completed evaluation ->
    #    simulate crash right before evaluation, then verify retry reuses training (0 fits),
    #    executes mandatory protected evaluation (1 eval), and blocks auto-activation.
    policy_a = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="TX-B09-F05 State A policy",
        created_at=t0 - timedelta(minutes=5),
    )
    orig_eval = ProtectedFinalEvaluator.evaluate

    def _crash_before_eval(*args: Any, **kwargs: Any):
        raise RuntimeError("Simulated crash before protected evaluation")

    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", _crash_before_eval)
    with pytest.raises(RuntimeError, match="Simulated crash before protected evaluation"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep,
            contract=contract,
            policy=policy_a,
        )
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", orig_eval)

    # Retry State A -> must NOT refit, MUST run protected evaluation, MUST NOT auto-activate
    fit_calls = 0
    eval_calls = 0
    orig_train = ControlledAutoMLTrainer.train

    def _spy_train(*args: Any, **kwargs: Any):
        nonlocal fit_calls
        fit_calls += 1
        return orig_train(*args, **kwargs)

    def _spy_eval(*args: Any, **kwargs: Any):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(*args, **kwargs)

    monkeypatch.setattr(ControlledAutoMLTrainer, "train", _spy_train)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", _spy_eval)

    prep_retry_a = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out_state_a = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_retry_a,
        contract=contract,
        policy=policy_a,
        auto_activate=True,
    )
    assert fit_calls == 0
    assert eval_calls == 1
    assert out_state_a.reused is True
    assert out_state_a.reuse_mode == "training_result_only"
    assert out_state_a.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out_state_a.activated is False
    assert out_state_a.promotion_status == "reuse_activation_blocked"
    assert out_state_a.model_entry.status == ModelStatus.VALIDATED

    # 3. State B / D: Fully completed workflow retry -> 0 fits, 0 evals, unchanged versions
    prep_retry_d = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out_state_d = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_retry_d,
        contract=contract,
        policy=policy_a,
    )
    assert fit_calls == 0
    assert eval_calls == 1
    assert out_state_d.reused is True
    assert out_state_d.reuse_mode == "completed_workflow"
    assert out_state_d.activated is False
    assert out_state_d.promotion_status == "completed_workflow_reuse"
    assert (
        out_state_d.model_entry.version.model_version_id
        == out_state_a.model_entry.version.model_version_id
    )
    assert out_state_d.request_dataset_revision_id == prep_retry_d.artifact.metadata.revision_id
    assert out_state_d.request_execution_id == prep_retry_d.context.execution_id
    assert out_state_d.evaluation.selection.policy.policy_id == policy_a.policy_id
    assert (
        len(svc.core.model_registry.list_versions(scope=out_state_a.model_entry.version.scope)) == 1
    )

    # 4. Changed policy/config does NOT reuse incompatible training result
    changed_policy = AcceptancePolicy(
        minimum_improvement_pct=2.5,
        justification="Different threshold policy",
        created_at=t0 - timedelta(minutes=5),
    )
    prep_diff = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    monkeypatch.setattr(ControlledAutoMLTrainer, "train", orig_train)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", orig_eval)
    # Different policy produces a fresh training run (does not reuse policy_a's result)
    # Note: same historical records are already test-exposed by State A, so protected eval fails
    # closed on reuse of test-exposed records — proving non-reuse + single-use test protection!
    with pytest.raises((ValueError, RuntimeError)):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_diff,
            contract=contract,
            policy=changed_policy,
        )

    # 5. State C: Completed evaluation WITHOUT model registration -> fail-closed (CIR-TEXTILE-005)
    svc_c = TextileEnergyPipelineService(tmp_path / "store_state_c")
    fid_c = uuid4()
    prep_c = svc_c.ingest_and_prepare(
        factory_id=fid_c,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    orig_reg_cand = LocalModelRegistry.register_candidate

    def _crash_on_reg(*args: Any, **kwargs: Any):
        raise RuntimeError("Simulated crash after evaluation before model registration")

    monkeypatch.setattr(LocalModelRegistry, "register_candidate", _crash_on_reg)
    with pytest.raises(RuntimeError, match="Simulated crash after evaluation"):
        svc_c.train_and_evaluate(
            factory_id=fid_c,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_c,
            contract=contract,
            policy=policy_a,
        )
    monkeypatch.setattr(LocalModelRegistry, "register_candidate", orig_reg_cand)

    # Retry State C: training result exists, evaluation already consumed single-use protected test,
    # and no model was registered -> fails closed (CIR-TEXTILE-005) rather than re-exposing test!
    prep_c_retry = svc_c.ingest_and_prepare(
        factory_id=fid_c,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    with pytest.raises(DataAccessDeniedError, match="already exposed"):
        svc_c.train_and_evaluate(
            factory_id=fid_c,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_c_retry,
            contract=contract,
            policy=policy_a,
        )
