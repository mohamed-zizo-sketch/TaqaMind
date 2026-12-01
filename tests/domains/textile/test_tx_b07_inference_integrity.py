"""TX-B07: Train-once, predict-many comprehensive WP05 inference integrity & immutability suite."""

from __future__ import annotations

import functools
import hashlib
import pickle
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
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
from taqamind.core.contracts import DatasetPurpose, TaskType
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactIntegrityError,
    CandidateConfiguration,
    CandidateRole,
    DataAccessDeniedError,
    EvaluationDecision,
    ModelFamily,
    ModelParameter,
    ModelScope,
    PredictionIdentityStatus,
    PredictionStatus,
    RecordScope,
    RegressionMetric,
    TrainingBudget,
    TrainingConfiguration,
    calculate_prediction_observation_id,
)
from taqamind.core.lineage import (
    FINGERPRINT_VERSION_V3,
    LocalRecordLineageRegistry,
    RecordMembershipBuilder,
    canonicalize_column,
    hash_canonical_v3_row,
)
from taqamind.core.prediction import LocalActiveModelProvider
from taqamind.core.preprocessing import TabularPreprocessor as LegacySklearnTabularPreprocessor
from taqamind.core.registry import LocalModelRegistry
from taqamind.core.splitting import LocalRecordUsageRegistry, LocalSplitRegistry
from taqamind.domains.textile.config import build_default_training_configuration
from taqamind.domains.textile.knitting import (
    KNITTING_DATASET_ID,
    KNITTING_PROCESS_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
    generate_synthetic_knitting_prediction_frame,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.pipeline import TextilePipelineService
from taqamind.domains.textile.weaving import (
    WEAVING_DATASET_ID,
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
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


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _capture_immutable_registry_manifest(root: Path) -> dict[str, str]:
    """Capture sorted relative_path -> SHA-256 across all non-prediction persistent stores.

    Excludes:
    - ``prediction_observations/`` (legitimate REM02 prediction writes),
    - ``.lock`` files and SQLite transient/cache files (``-wal``, ``-shm``, ``-journal``,
      ``index.sqlite3``, verified separately via ``inspect_scope_inventory``).
    """
    manifest: dict[str, str] = {}
    for store_name in _IMMUTABLE_STORE_DIRS:
        base = root / store_name
        if not base.exists():
            continue
        for file_path in sorted(base.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(root).as_posix()
            parts = set(file_path.relative_to(root).parts)
            if "prediction_observations" in parts:
                continue
            name = file_path.name
            if (
                name.endswith(".lock")
                or name.endswith("-wal")
                or name.endswith("-shm")
                or name.endswith("-journal")
                or name == "index.sqlite3"
            ):
                continue
            manifest[rel] = _sha256_file(file_path)
    return manifest


def _extract_fitted_bundle_snapshot(bundle: dict[str, Any]) -> dict[str, Any]:
    """Extract deterministic semantic state from a verified WP05 candidate bundle."""
    prep: CandidatePreprocessor = bundle["preprocessor"]
    est = bundle["estimator"]
    est_state: dict[str, Any] = {
        "class": type(est).__qualname__,
        "n_features_in_": getattr(est, "n_features_in_", None),
    }
    if hasattr(est, "coef_"):
        est_state["coef_"] = np.asarray(est.coef_, dtype=float).tolist()
    if hasattr(est, "intercept_"):
        est_state["intercept_"] = np.asarray(est.intercept_, dtype=float).tolist()
    if hasattr(est, "rate_"):
        est_state["rate_"] = float(est.rate_)
    if hasattr(est, "_const_prob"):
        est_state["_const_prob"] = float(est._const_prob)
    if hasattr(est, "_probability_scales"):
        est_state["_probability_scales"] = tuple(est._probability_scales)
    if hasattr(est, "estimators_"):
        est_state["n_estimators_fitted"] = len(est.estimators_)
    if hasattr(est, "_predictors"):
        est_state["n_hgb_predictors"] = len(est._predictors)

    return {
        "bundle_version": bundle["bundle_version"],
        "preprocessing_version": bundle["preprocessing_version"],
        "preprocessing_profile": bundle["preprocessing_profile"],
        "family": bundle["family"],
        "predictor_names": bundle["predictor_names"],
        "feature_names_out": bundle["feature_names_out"],
        "output_sources": bundle["output_sources"],
        "matrix_format": bundle["matrix_format"],
        "preprocessor_states": [
            (s.feature.name, s.start, s.categorical, s.categories, s.imputation, s.scale)
            for s in prep.states
        ],
        "estimator_state": est_state,
    }


@contextmanager
def _install_inference_guards(
    monkeypatch: pytest.MonkeyPatch,
    *,
    estimator_cls: type | None = None,
):
    """Install class-level fail-fast fitting & lifecycle mutation guards + positive counters."""
    counters: dict[str, int] = {
        "open_bundle": 0,
        "preprocessor_transform": 0,
        "estimator_predict": 0,
    }

    def _make_forbidden(label: str):
        def _forbidden(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"FORBIDDEN_DURING_PREDICTION: {label} was invoked.")

        return _forbidden

    with monkeypatch.context() as mp:
        # 1. Trainer & preprocessing fitting guards (class-level -> survive reload).
        mp.setattr(
            ControlledAutoMLTrainer, "train", _make_forbidden("ControlledAutoMLTrainer.train")
        )
        mp.setattr(
            ControlledAutoMLTrainer,
            "_fit_candidate",
            _make_forbidden("ControlledAutoMLTrainer._fit_candidate"),
        )
        mp.setattr(CandidatePreprocessor, "fit", _make_forbidden("CandidatePreprocessor.fit"))
        mp.setattr(
            CandidatePreprocessor,
            "_fit_validated",
            _make_forbidden("CandidatePreprocessor._fit_validated"),
        )
        mp.setattr(TabularPreprocessor, "fit", _make_forbidden("TabularPreprocessor.fit"))
        mp.setattr(
            LegacySklearnTabularPreprocessor,
            "fit",
            _make_forbidden("LegacySklearnTabularPreprocessor.fit"),
        )
        mp.setattr(
            LegacySklearnTabularPreprocessor,
            "fit_transform",
            _make_forbidden("LegacySklearnTabularPreprocessor.fit_transform"),
        )

        # 2. Concrete estimator fitting guards across all WP05 allowlisted families.
        for cls in _CONCRETE_ESTIMATOR_CLASSES:
            mp.setattr(cls, "fit", _make_forbidden(f"{cls.__name__}.fit"))
            if hasattr(cls, "partial_fit"):
                mp.setattr(cls, "partial_fit", _make_forbidden(f"{cls.__name__}.partial_fit"))

        # 3. Registry, evaluation, and lifecycle mutation guards (class-level -> survive reload).
        mp.setattr(
            LocalTrainingRegistry,
            "register_intent",
            _make_forbidden("LocalTrainingRegistry.register_intent"),
        )
        mp.setattr(
            LocalTrainingRegistry,
            "register_result",
            _make_forbidden("LocalTrainingRegistry.register_result"),
        )
        mp.setattr(
            LocalSplitRegistry,
            "register_split",
            _make_forbidden("LocalSplitRegistry.register_split"),
        )
        mp.setattr(
            LocalSplitRegistry,
            "register_leakage_validation",
            _make_forbidden("LocalSplitRegistry.register_leakage_validation"),
        )
        mp.setattr(
            LocalSplitRegistry,
            "issue_training_authorization",
            _make_forbidden("LocalSplitRegistry.issue_training_authorization"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "register_selection",
            _make_forbidden("LocalEvaluationRegistry.register_selection"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "reserve_test_access",
            _make_forbidden("LocalEvaluationRegistry.reserve_test_access"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "mark_test_exposed",
            _make_forbidden("LocalEvaluationRegistry.mark_test_exposed"),
        )
        mp.setattr(
            LocalEvaluationRegistry,
            "register_evaluation",
            _make_forbidden("LocalEvaluationRegistry.register_evaluation"),
        )
        mp.setattr(
            ProtectedFinalEvaluator,
            "evaluate",
            _make_forbidden("ProtectedFinalEvaluator.evaluate"),
        )
        mp.setattr(
            LocalProtectedTestDataProvider,
            "prepare",
            _make_forbidden("LocalProtectedTestDataProvider.prepare"),
        )
        mp.setattr(
            LocalProtectedTestDataProvider,
            "open_test",
            _make_forbidden("LocalProtectedTestDataProvider.open_test"),
        )
        mp.setattr(
            LocalRecordUsageRegistry,
            "record_usage",
            _make_forbidden("LocalRecordUsageRegistry.record_usage"),
        )
        mp.setattr(
            LocalRecordUsageRegistry,
            "record_usage_if_test_unexposed",
            _make_forbidden("LocalRecordUsageRegistry.record_usage_if_test_unexposed"),
        )
        mp.setattr(
            LocalModelRegistry,
            "register_candidate",
            _make_forbidden("LocalModelRegistry.register_candidate"),
        )
        mp.setattr(
            LocalModelRegistry,
            "apply_evaluation",
            _make_forbidden("LocalModelRegistry.apply_evaluation"),
        )
        mp.setattr(
            LocalModelRegistry,
            "transition",
            _make_forbidden("LocalModelRegistry.transition"),
        )
        mp.setattr(
            RecordMembershipBuilder,
            "build_and_register",
            _make_forbidden("RecordMembershipBuilder.build_and_register"),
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
                    _make_forbidden(f"LocalRecordLineageRegistry.{hist_method}"),
                )

        # 4. Positive inference instrumentation (real execution preserved).
        orig_open_bundle = LocalActiveModelProvider.open_bundle

        @contextmanager
        def _spy_open_bundle(self, *args: Any, **kwargs: Any):
            counters["open_bundle"] += 1
            with orig_open_bundle(self, *args, **kwargs) as stream:
                yield stream

        mp.setattr(LocalActiveModelProvider, "open_bundle", _spy_open_bundle)

        orig_transform = CandidatePreprocessor.transform

        @functools.wraps(orig_transform)
        def _spy_transform(self, *args: Any, **kwargs: Any):
            counters["preprocessor_transform"] += 1
            return orig_transform(self, *args, **kwargs)

        mp.setattr(CandidatePreprocessor, "transform", _spy_transform)

        if estimator_cls is not None:
            orig_predict = estimator_cls.predict

            @functools.wraps(orig_predict)
            def _spy_predict(self, *args: Any, **kwargs: Any):
                counters["estimator_predict"] += 1
                return orig_predict(self, *args, **kwargs)

            mp.setattr(estimator_cls, "predict", _spy_predict)

        yield counters


def _train_and_activate_fixture(
    service: TextilePipelineService,
    tmp_path: Path,
    *,
    factory_id,
    process_id: str,
    tag: str = "init",
):
    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        dataset_id = WEAVING_DATASET_ID
        train_df = generate_synthetic_weaving_training_frame(
            num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
        )
        pred_df = generate_synthetic_weaving_prediction_frame(num_batches=6, seed=99)
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        dataset_id = KNITTING_DATASET_ID
        train_df = generate_synthetic_knitting_training_frame(
            num_lots=36, runs_per_lot=3, seed=42, zero_inflation_prob=0.15
        )
        pred_df = generate_synthetic_knitting_prediction_frame(num_runs=6, seed=77)

    train_csv = tmp_path / f"{process_id}_{tag}_train.csv"
    pred_csv = tmp_path / f"{process_id}_{tag}_pred.csv"
    train_df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)

    policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="TX-B07 fixture.")
    prep = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    train_res = service.train(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy,
        activate_if_accepted=True,
    )
    assert train_res.evaluation.decision == EvaluationDecision.ACCEPTED
    assert train_res.activated
    assert train_res.model_version is not None
    rec_scope = RecordScope(
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        dataset_id=dataset_id,
        identity_namespace="production_record",
    )
    model_scope = ModelScope(
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        task_id=prep.context.task_id,
    )
    return contract, rec_scope, model_scope, train_df, pred_df, pred_csv, prep, train_res


def test_positive_control_fitting_guards_catch_attempted_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TX-B07 Section 7: Positive control proving class-level fitting guards fail fast."""
    X = np.array([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]])
    y = np.array([1.0, 2.0, 3.0])

    with _install_inference_guards(monkeypatch):
        with pytest.raises(AssertionError, match="CandidatePreprocessor.fit"):
            CandidatePreprocessor.fit(
                None, family=ModelFamily.RIDGE, contract=None, allocation_limit_bytes=1
            )  # type: ignore[arg-type]
        with pytest.raises(AssertionError, match="CandidatePreprocessor._fit_validated"):
            CandidatePreprocessor._fit_validated(
                None, family=ModelFamily.RIDGE, contract=None, allocation_limit_bytes=1
            )  # type: ignore[arg-type]
        with pytest.raises(AssertionError, match="Ridge.fit"):
            Ridge().fit(X, y)
        with pytest.raises(AssertionError, match="HistGradientBoostingRegressor.fit"):
            HistGradientBoostingRegressor().fit(X, y)
        with pytest.raises(AssertionError, match="RandomForestRegressor.fit"):
            RandomForestRegressor().fit(X, y)
        with pytest.raises(AssertionError, match="CandidateHurdleEstimator.fit"):
            CandidateHurdleEstimator(numerical_columns=(0,), random_state=42, max_iter=10).fit(X, y)
        with pytest.raises(AssertionError, match="MeasuredHistoricalRateEstimator.fit"):
            MeasuredHistoricalRateEstimator().fit(X, y)
        with pytest.raises(AssertionError, match="ControlledAutoMLTrainer.train"):
            ControlledAutoMLTrainer.train(None)  # type: ignore[call-arg]
        with pytest.raises(AssertionError, match="LocalModelRegistry.transition"):
            LocalModelRegistry.transition(None)  # type: ignore[call-arg]


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_train_once_predict_many_full_lifecycle_immutability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_id: str
) -> None:
    """TX-B07 Sections 7-12, 17 & TX-B06-F01/F02: Full train-once, predict-many verification."""
    store_dir = tmp_path / f"store_{process_id}"
    service = TextilePipelineService(store_dir)
    factory_id = uuid4()
    contract, rec_scope, model_scope, train_df, pred_df, pred_csv_1, prep_train, train_res = (
        _train_and_activate_fixture(service, tmp_path, factory_id=factory_id, process_id=process_id)
    )
    assert train_res.model_version is not None
    active_before = service.stores.model_registry.get_active(scope=model_scope)
    assert active_before is not None

    # Load verified bundle BEFORE prediction to capture fitted state & concrete estimator class.
    bundle_ctx = prep_train.context.model_copy(
        update={
            "purpose": DatasetPurpose.PREDICTION,
            "model_version_id": active_before.version.model_version_id,
        }
    )
    with service.stores.active_model_provider.open_bundle(
        context=bundle_ctx, entry=active_before, contract=contract
    ) as stream:
        bundle_before = pickle.loads(stream.read())
    estimator_cls = type(bundle_before["estimator"])
    bundle_snapshot_before = _extract_fitted_bundle_snapshot(bundle_before)
    model_sha_before = active_before.version.artifact.content_sha256

    # Capture non-empty authoritative registry manifest BEFORE predictions.
    manifest_before = _capture_immutable_registry_manifest(store_dir)
    for required_store in (
        "lineage_registry/",
        "split_registry/",
        "usage_registry/",
        "training_registry/",
        "evaluation_registry/",
        "model_registry/",
        "model_storage/",
    ):
        assert any(k.startswith(required_store) for k in manifest_before), (
            f"Expected persisted records in {required_store} before prediction."
        )
    inv_before = service.stores.lineage_registry.inspect_scope_inventory(scope=rec_scope)
    versions_before = service.stores.model_registry.list_versions(scope=model_scope)

    # Prepare distinct prediction CSVs: reordered, historical keys, changed predictors, nullable.
    target_col = contract.target.feature.name
    reordered_df = pred_df.iloc[::-1][list(reversed(pred_df.columns))].reset_index(drop=True)
    reordered_csv = tmp_path / f"{process_id}_reordered.csv"
    reordered_df.to_csv(reordered_csv, index=False)

    hist_df = train_df.iloc[:4].drop(columns=[target_col]).copy()
    hist_csv = tmp_path / f"{process_id}_hist.csv"
    hist_df.to_csv(hist_csv, index=False)

    changed_df = hist_df.copy()
    chg_col = "planned_beam_length_yds" if process_id == WEAVING_PROCESS_ID else "planned_qty_kg"
    changed_df[chg_col] = changed_df[chg_col].astype(float) + 20.0
    changed_csv = tmp_path / f"{process_id}_changed.csv"
    changed_df.to_csv(changed_csv, index=False)

    nullable_df = pred_df.iloc[:3].copy()
    for feat in contract.features:
        if feat.name in nullable_df.columns and feat.nullable and not feat.required:
            nullable_df.loc[0, feat.name] = None
            break
    nullable_csv = tmp_path / f"{process_id}_nullable.csv"
    nullable_df.to_csv(nullable_csv, index=False)

    # Execute all prediction scenarios under active class-level guards!
    with _install_inference_guards(monkeypatch, estimator_cls=estimator_cls) as counters:
        # 1. Initial prediction on new keys.
        b1 = service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=pred_csv_1, contract=contract
        )
        # 2. Repeated prediction on identical registered ENGINEERED artifact (cached obs verify).
        b1_same_art = service.stores.prediction_engine.predict(
            context=b1.context,
            artifact=b1.input_artifact,
            contract=contract,
            model=b1.model,
        )
        assert b1_same_art.prediction_id != b1.prediction_id
        assert [p.observation_id for p in b1_same_art.predictions] == [
            p.observation_id for p in b1.predictions
        ]
        # 3. Re-upload identical CSV (new revision ID + revision-bound observations).
        b1_reupload = service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=pred_csv_1, contract=contract
        )
        assert (
            b1_reupload.input_artifact.metadata.revision_id
            != b1.input_artifact.metadata.revision_id
        )
        # 4. Reordered rows & columns.
        b_reord = service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=reordered_csv, contract=contract
        )
        # 5. Existing historical business keys.
        b_hist = service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=hist_csv, contract=contract
        )
        # 6. Changed predictor values on historical keys.
        b_chg = service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=changed_csv, contract=contract
        )
        # 7. Legitimate nullable predictor batch.
        b_null = service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=nullable_csv, contract=contract
        )
        # 8. Full service reload from disk + repeated prediction (class-level guards still active!).
        reloaded = TextilePipelineService(store_dir)
        b_reload = reloaded.predict(
            factory_id=factory_id, process_id=process_id, csv_path=pred_csv_1, contract=contract
        )

    # Positive inference check: all 8 calls loaded bundle, transformed, and predicted.
    assert counters["open_bundle"] == 8
    assert counters["preprocessor_transform"] == 8
    assert counters["estimator_predict"] == 8

    for batch in (b1, b1_same_art, b1_reupload, b_reord, b_hist, b_chg, b_null, b_reload):
        assert batch.model.model_version_id == active_before.version.model_version_id
        assert all(p.status == PredictionStatus.SUCCEEDED for p in batch.predictions)
        assert all(
            p.predicted_value is not None
            and np.isfinite(p.predicted_value)
            and p.predicted_value >= 0.0
            for p in batch.predictions
        )

    # Independent expected prediction comparison directly from verified bundle (zero fitting!).
    csv_policy = reloaded.stores.core.internal_csv_policy
    verified_eng_df = read_verified_csv(
        storage=reloaded.stores.dataset_storage,
        factory_id=factory_id,
        reference=b1.input_artifact.reference,
        reader=SafeCsvReader().bounded_by(csv_policy),
        policy=csv_policy,
    )
    converted_df = convert_dataframe_by_contract(verified_eng_df, contract=contract)
    expected_y = bundle_prediction(
        bundle_before,
        converted_df,
        contract=contract,
        family=active_before.version.candidate.family,
    )
    if bundle_before.get("must_be_non_negative", False):
        expected_y = np.maximum(0.0, expected_y)
    assert np.allclose(
        [p.predicted_value for p in b1.predictions], expected_y, rtol=1e-12, atol=1e-12
    )
    assert np.allclose(
        [p.predicted_value for p in b_reload.predictions], expected_y, rtol=1e-12, atol=1e-12
    )
    assert np.allclose(
        [p.predicted_value for p in b_reord.predictions], expected_y[::-1], rtol=1e-12, atol=1e-12
    )

    # Authoritative registry immutability (byte-for-byte SHA-256 manifest + API state).
    manifest_after = _capture_immutable_registry_manifest(store_dir)
    assert manifest_after == manifest_before

    inv_after = reloaded.stores.lineage_registry.inspect_scope_inventory(scope=rec_scope)
    assert inv_after.is_consistent
    assert inv_after.identity_count == inv_before.identity_count
    assert inv_after.version_count == inv_before.version_count

    active_after = reloaded.stores.model_registry.get_active(scope=model_scope)
    assert active_after == active_before
    assert active_after.version.artifact.content_sha256 == model_sha_before
    assert reloaded.stores.model_registry.list_versions(scope=model_scope) == versions_before

    # Fitted model bundle learned-state immutability.
    with reloaded.stores.active_model_provider.open_bundle(
        context=bundle_ctx, entry=active_after, contract=contract
    ) as stream:
        bundle_after = pickle.loads(stream.read())
    assert _extract_fitted_bundle_snapshot(bundle_after) == bundle_snapshot_before


@pytest.mark.parametrize(
    ("family", "params"),
    [
        (ModelFamily.RIDGE, (ModelParameter(name="alpha", value=1.0),)),
        (
            ModelFamily.HIST_GRADIENT_BOOSTING,
            (
                ModelParameter(name="max_iter", value=40),
                ModelParameter(name="max_depth", value=4),
                ModelParameter(name="learning_rate", value=0.1),
            ),
        ),
        (
            ModelFamily.RANDOM_FOREST,
            (
                ModelParameter(name="n_estimators", value=20),
                ModelParameter(name="max_depth", value=6),
            ),
        ),
    ],
)
def test_representative_model_families_zero_fitting_bundle_inference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    family: ModelFamily,
    params: tuple[ModelParameter, ...],
) -> None:
    """TX-B07 Section 13: Focused zero-fitting bundle verification across model families."""
    service = TextilePipelineService(tmp_path / f"store_{family.value}")
    factory_id = uuid4()
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    train_df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    pred_df = generate_synthetic_weaving_prediction_frame(num_batches=5, seed=123)
    train_csv = tmp_path / f"{family.value}_train.csv"
    pred_csv = tmp_path / f"{family.value}_pred.csv"
    train_df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)

    policy = AcceptancePolicy(minimum_improvement_pct=0.01, justification="Family bundle test.")
    prep = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    cfg = TrainingConfiguration(
        task_type=TaskType.REGRESSION,
        primary_metric=RegressionMetric.MAE,
        secondary_metrics=(RegressionMetric.RMSE,),
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
                parameters=(ModelParameter(name="strategy", value="median"),),
            ),
            CandidateConfiguration(
                family=family,
                role=CandidateRole.CHALLENGER,
                parameters=params,
            ),
        ),
        budget=TrainingBudget(max_trials=2, max_training_seconds=60, max_parallel_jobs=1),
        random_seed=42,
        justification=f"Focused {family.value} bundle verification.",
    )
    train_res = service.train(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep,
        contract=contract,
        training_config=cfg,
        policy=policy,
        activate_if_accepted=False,
    )
    challenger = train_res.training_run.best_challenger
    assert challenger is not None
    assert challenger.model_reference is not None
    with service.stores.model_storage.open_verified(
        factory_id=factory_id, reference=challenger.model_reference
    ) as stream:
        bundle = pickle.loads(stream.read())

    est_cls = type(bundle["estimator"])
    prep_pred = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=pred_csv,
        purpose=DatasetPurpose.PREDICTION,
        contract=contract,
        model_version_id=uuid4(),
    )
    csv_policy = service.stores.core.internal_csv_policy
    eng_df = read_verified_csv(
        storage=service.stores.dataset_storage,
        factory_id=factory_id,
        reference=prep_pred.engineered_artifact.reference,
        reader=SafeCsvReader().bounded_by(csv_policy),
        policy=csv_policy,
    )
    conv_df = convert_dataframe_by_contract(eng_df, contract=contract)

    with _install_inference_guards(monkeypatch, estimator_cls=est_cls) as counters:
        y_hat = bundle_prediction(bundle, conv_df, contract=contract, family=family)

    assert counters["preprocessor_transform"] == 1
    assert counters["estimator_predict"] == 1
    assert y_hat.shape == (len(pred_df),)
    assert np.isfinite(y_hat).all()


@pytest.mark.parametrize(
    "family",
    [ModelFamily.HURDLE_REGRESSION, ModelFamily.HISTORICAL_RATE],
)
def test_hurdle_and_historical_rate_zero_fitting_bundle_inference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    family: ModelFamily,
) -> None:
    """TX-B07 Section 13: Focused zero-fitting bundle check for hurdle & historical-rate."""
    service = TextilePipelineService(tmp_path / f"store_iso_{family.value}")
    factory_id = uuid4()
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    train_df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    pred_df = generate_synthetic_weaving_prediction_frame(num_batches=5, seed=123)
    train_csv = tmp_path / f"{family.value}_iso_train.csv"
    pred_csv = tmp_path / f"{family.value}_iso_pred.csv"
    train_df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)

    prep_train = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    prep_pred = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=pred_csv,
        purpose=DatasetPurpose.PREDICTION,
        contract=contract,
        model_version_id=uuid4(),
    )
    csv_policy = service.stores.core.internal_csv_policy
    reader = SafeCsvReader().bounded_by(csv_policy)
    tr_df = convert_dataframe_by_contract(
        read_verified_csv(
            storage=service.stores.dataset_storage,
            factory_id=factory_id,
            reference=prep_train.engineered_artifact.reference,
            reader=reader,
            policy=csv_policy,
        ),
        contract=contract,
    )
    pr_df = convert_dataframe_by_contract(
        read_verified_csv(
            storage=service.stores.dataset_storage,
            factory_id=factory_id,
            reference=prep_pred.engineered_artifact.reference,
            reader=reader,
            policy=csv_policy,
        ),
        contract=contract,
    )

    preprocessor = CandidatePreprocessor.fit(
        tr_df,
        family=family,
        contract=contract,
        allocation_limit_bytes=32 * 1024 * 1024,
    )
    X_tr = preprocessor.transform(tr_df)
    y_tr = tr_df[contract.target.feature.name].to_numpy(dtype=float)
    estimator = (
        CandidateHurdleEstimator(
            numerical_columns=preprocessor.numerical_columns, random_state=42, max_iter=200
        )
        if family == ModelFamily.HURDLE_REGRESSION
        else MeasuredHistoricalRateEstimator()
    )
    estimator.fit(X_tr, y_tr)
    bundle = {
        "bundle_version": 1,
        "preprocessing_version": preprocessor.version,
        "preprocessing_profile": preprocessor.profile.value,
        "output_sources": preprocessor.output_sources,
        "matrix_format": preprocessor.matrix_format,
        "matrix_dtype": preprocessor.matrix_dtype,
        "allocation_limit_bytes": preprocessor.allocation_limit_bytes,
        "preprocessor": preprocessor,
        "estimator": estimator,
        "family": family.value,
        "target_name": contract.target.feature.name,
        "predictor_names": tuple(contract.predictor_names),
        "feature_names_out": preprocessor.feature_names_out_,
        "contract_version": str(contract.version),
        "must_be_non_negative": True,
    }
    reloaded_bundle = pickle.loads(pickle.dumps(bundle))
    with _install_inference_guards(monkeypatch, estimator_cls=type(estimator)) as counters:
        y_hat = bundle_prediction(reloaded_bundle, pr_df, contract=contract, family=family)

    assert counters["preprocessor_transform"] == 1
    assert counters["estimator_predict"] == 1
    assert y_hat.shape == (len(pred_df),)
    assert np.isfinite(y_hat).all()


def test_tx_b06_f03_model_independent_observation_identity(tmp_path: Path) -> None:
    """TX-B06-F03: Observation IDs are revision-bound and model-independent per WP05 REM02."""
    service = TextilePipelineService(tmp_path / "store_f03")
    factory_id = uuid4()
    contract, rec_scope, _, _, _, pred_csv, _, train_res = _train_and_activate_fixture(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID
    )
    assert train_res.model_version is not None
    model_id_a = train_res.model_version.model_version_id
    model_id_b = uuid4()

    prep = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=pred_csv,
        purpose=DatasetPurpose.PREDICTION,
        contract=contract,
        model_version_id=model_id_a,
    )
    obs_a = service.stores.membership_builder.resolve_prediction_observations(
        scope=rec_scope,
        artifact=prep.engineered_artifact,
        contract=contract,
        context=prep.context,
    )
    ctx_b = prep.context.model_copy(update={"model_version_id": model_id_b})
    obs_b = service.stores.membership_builder.resolve_prediction_observations(
        scope=rec_scope,
        artifact=prep.engineered_artifact,
        contract=contract,
        context=ctx_b,
    )
    assert [o.observation_id for o in obs_a.observations] == [
        o.observation_id for o in obs_b.observations
    ]
    for obs in obs_a.observations:
        recomputed = calculate_prediction_observation_id(
            scope=rec_scope,
            prediction_dataset_revision_id=prep.engineered_artifact.metadata.revision_id,
            row_position=obs.row_position,
            prediction_input_sha256=obs.prediction_input_sha256,
            prediction_fingerprint_version=obs.prediction_fingerprint_version,
        )
        assert obs.observation_id == recomputed


def test_tx_b06_f04_precise_invalid_input_rejections_and_zero_mutations(tmp_path: Path) -> None:
    """TX-B06-F04: Precise exception classes/codes and zero lifecycle mutations on rejections."""
    store_dir = tmp_path / "store_f04"
    service = TextilePipelineService(store_dir)
    factory_a = uuid4()
    factory_b = uuid4()
    contract, _, _, _, pred_df, pred_csv, _, train_res = _train_and_activate_fixture(
        service, tmp_path, factory_id=factory_a, process_id=WEAVING_PROCESS_ID
    )
    assert train_res.model_version is not None
    manifest_before = _capture_immutable_registry_manifest(store_dir)

    # 1. Missing required predictor -> exact issue code MISSING_REQUIRED_COLUMNS / Mapping failed.
    df_missing = pred_df.drop(columns=["planned_beam_length_yds"])
    csv_missing = tmp_path / "missing.csv"
    df_missing.to_csv(csv_missing, index=False)
    with pytest.raises(
        (RuntimeError, ValueError), match="planned_beam_length_yds|Missing required"
    ):
        service.predict(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            csv_path=csv_missing,
            contract=contract,
        )

    # 2. Negative physical measurement -> exact semantic validation failure.
    df_neg = pred_df.copy()
    df_neg.loc[0, "planned_beam_length_yds"] = -5.0
    csv_neg = tmp_path / "neg.csv"
    df_neg.to_csv(csv_neg, index=False)
    with pytest.raises(RuntimeError, match="Semantic validation blocked/failed"):
        service.predict(
            factory_id=factory_a, process_id=WEAVING_PROCESS_ID, csv_path=csv_neg, contract=contract
        )

    # 3. Duplicate canonical business key -> exact issue code DUPLICATE_BUSINESS_KEY.
    df_dup = pred_df.copy()
    df_dup.loc[1, "batch_record_id"] = df_dup.loc[0, "batch_record_id"]
    csv_dup = tmp_path / "dup.csv"
    df_dup.to_csv(csv_dup, index=False)
    with pytest.raises(RuntimeError, match="DUPLICATE_BUSINESS_KEY"):
        service.predict(
            factory_id=factory_a, process_id=WEAVING_PROCESS_ID, csv_path=csv_dup, contract=contract
        )

    # 4. Incompatible contract -> ValueError.
    k_contract = build_knitting_dataset_contract(
        confirmation=build_synthetic_knitting_confirmation()
    )
    with pytest.raises(ValueError, match="mismatch|process|dataset_id"):
        service.predict(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            csv_path=pred_csv,
            contract=k_contract,
        )

    # 5. Missing active model (Factory B) -> RuntimeError("No active model").
    with pytest.raises(RuntimeError, match="No active model"):
        service.predict(
            factory_id=factory_b,
            process_id=WEAVING_PROCESS_ID,
            csv_path=pred_csv,
            contract=contract,
        )

    # 6. Wrong requested model_version_id -> ValueError("is not active").
    with pytest.raises(ValueError, match="is not active"):
        service.predict(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            csv_path=pred_csv,
            contract=contract,
            model_version_id=uuid4(),
        )

    # 7. Unregistered dataset artifact -> DataAccessDeniedError.
    prep = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=pred_csv,
        purpose=DatasetPurpose.PREDICTION,
        contract=contract,
        model_version_id=train_res.model_version.model_version_id,
    )
    unreg_art = prep.engineered_artifact.model_copy(
        update={
            "metadata": prep.engineered_artifact.metadata.model_copy(
                update={"revision_id": uuid4()}
            )
        }
    )
    with pytest.raises(DataAccessDeniedError, match="provenance check failed"):
        service.stores.prediction_engine.predict(
            context=prep.context,
            artifact=unreg_art,
            contract=contract,
            model=train_res.model_version.identity,
        )

    # 8. Tampered dataset artifact -> ArtifactIntegrityError.
    eng_id = prep.engineered_artifact.reference.artifact_id
    eng_path = next((store_dir / "dataset_storage").rglob(f"*{eng_id}*"))
    orig_eng = eng_path.read_bytes()
    try:
        eng_path.write_bytes(orig_eng + b"\ncorrupt")
        with pytest.raises(ArtifactIntegrityError):
            service.stores.prediction_engine.predict(
                context=prep.context,
                artifact=prep.engineered_artifact,
                contract=contract,
                model=train_res.model_version.identity,
            )
    finally:
        eng_path.write_bytes(orig_eng)

    # 9. Tampered model artifact -> ArtifactIntegrityError.
    model_id = train_res.model_version.artifact.artifact_id
    model_path = next((store_dir / "model_storage").rglob(f"*{model_id}*"))
    orig_model = model_path.read_bytes()
    try:
        model_path.write_bytes(orig_model + b"corrupt")
        with pytest.raises(ArtifactIntegrityError):
            service.predict(
                factory_id=factory_a,
                process_id=WEAVING_PROCESS_ID,
                csv_path=pred_csv,
                contract=contract,
            )
    finally:
        model_path.write_bytes(orig_model)

    # Zero mutation to training, split, usage, evaluation, historical lineage, or model registries!
    assert _capture_immutable_registry_manifest(store_dir) == manifest_before


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b06_f05_direct_lexical_identity_and_v3_fingerprints(
    tmp_path: Path, process_id: str
) -> None:
    """TX-B06-F05: Direct verified CSV check of lexical IDs and authoritative V3 fingerprints."""
    service = TextilePipelineService(tmp_path / f"store_f05_{process_id}")
    factory_id = uuid4()
    contract, rec_scope, _, _, pred_df, _, _, _ = _train_and_activate_fixture(
        service, tmp_path, factory_id=factory_id, process_id=process_id
    )
    key_col = contract.business_keys[0]
    lexical_ids = ["00042", "00007", "NA", "NULL", "001", "1"]
    df_lex = pred_df.iloc[:6].copy().reset_index(drop=True)
    df_lex[key_col] = lexical_ids
    csv_lex = tmp_path / f"{process_id}_lexical.csv"
    df_lex.to_csv(csv_lex, index=False)

    batch = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_lex, contract=contract
    )
    assert len(batch.predictions) == len(lexical_ids)

    # Read actual registered ENGINEERED artifact directly via approved verified CSV interface.
    csv_policy = service.stores.core.internal_csv_policy
    eng_df = read_verified_csv(
        storage=service.stores.dataset_storage,
        factory_id=factory_id,
        reference=batch.input_artifact.reference,
        reader=SafeCsvReader().bounded_by(csv_policy),
        policy=csv_policy,
    )
    assert eng_df[key_col].tolist() == lexical_ids

    obs_batch = service.stores.lineage_registry.get_prediction_observations(
        scope=rec_scope,
        dataset_revision_id=batch.input_artifact.metadata.revision_id,
    )
    assert len(obs_batch.observations) == len(lexical_ids)

    # Verify authoritative V3 business-key fingerprints using approved Core canonicalizer.
    key_feature = contract.column_map[key_col]
    canon_key = canonicalize_column(eng_df[key_col], key_feature)
    expected_bks: list[str] = []
    for idx, (pred, obs) in enumerate(zip(batch.predictions, obs_batch.observations, strict=True)):
        assert pred.row_position == idx
        assert obs.row_position == idx
        assert pred.observation_id == obs.observation_id
        assert obs.resolution_status == PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE
        expected_bk = hash_canonical_v3_row(
            namespace="business_key",
            fields=[(key_col, canon_key.v3_encoded[idx])],
            version=FINGERPRINT_VERSION_V3,
        )
        assert obs.business_key_sha256 == expected_bk
        expected_bks.append(expected_bk)

    # All 6 lexical IDs (including "001" vs "1" and "NA" vs "NULL") MUST be strictly distinct!
    assert len(set(expected_bks)) == 6
    assert len({o.observation_id for o in obs_batch.observations}) == 6
