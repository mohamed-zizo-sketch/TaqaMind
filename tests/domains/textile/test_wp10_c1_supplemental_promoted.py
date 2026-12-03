"""Promoted permanent Textile Waste WP10-C1 supplemental assurance tests."""

from __future__ import annotations

import functools
import pickle
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge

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
    MeasuredHistoricalRateEstimator,
)
from taqamind.core.contracts import DatasetPurpose, PipelineStage
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    AcceptancePolicy,
    EvaluationDecision,
    ModelFamily,
    ModelScope,
    PredictionStatus,
    RecordScope,
    TrainingMode,
)
from taqamind.core.interfaces.dataset import DatasetState
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.model_registry import (
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.interfaces.training_registry import RecordUsageRole
from taqamind.core.lineage import LocalRecordLineageRegistry, RecordMembershipBuilder
from taqamind.core.mapping.unit_conversion import UnitConverter
from taqamind.core.prediction import prediction_engine
from taqamind.core.preprocessing import TabularPreprocessor as LegacySklearnTabularPreprocessor
from taqamind.core.registry import LocalModelRegistry
from taqamind.core.splitting import LocalRecordUsageRegistry, LocalSplitRegistry
from taqamind.core.workflow import DatasetPreparationBlocked, _identity
from taqamind.domains.textile.common.formulas import (
    compute_knitting_tightness_factor,
    compute_weaving_thread_density_sum,
)
from taqamind.domains.textile.config import build_default_training_configuration
from taqamind.domains.textile.knitting import (
    KNITTING_PROCESS_ID,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.pipeline import (
    PreparedDatasetResult,
    TextilePipelineService,
    resolve_process_spec,
)
from taqamind.domains.textile.weaving import (
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
)


def _policy(minimum_improvement_pct: float = 0.5) -> AcceptancePolicy:
    return AcceptancePolicy(
        minimum_improvement_pct=minimum_improvement_pct,
        justification="WP10-C1 promoted permanent regression policy",
    )


def _protected_usage(service: TextilePipelineService, split: Any) -> frozenset[Any]:
    context = split.context
    scope = RecordScope(
        factory_id=context.factory_id,
        domain=context.domain,
        process=context.process,
        dataset_id=context.dataset_id,
        identity_namespace="production_record",
    )
    return frozenset(
        event
        for event in service.stores.usage_registry.get_history(
            scope=scope, record_ids=split.test.record_ids
        )
        if event.role == RecordUsageRole.PROTECTED_TEST
    )


def _activation_request(scope: ModelScope, version: Any) -> ModelTransitionRequest:
    return ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=version.model_version_id,
        requested_by="wp10-c1-promoted",
        reason="Authorized first activation of a validated synthetic candidate",
    )


@pytest.fixture
def make_textile_case(tmp_path: Path):
    def create(process: str):
        service = TextilePipelineService(tmp_path / "state")
        task, _, contract, _ = resolve_process_spec(process, use_synthetic_confirmation=True)
        factory = uuid4()
        scope = ModelScope(factory_id=factory, domain="textile", process=process, task_id=task)
        configuration = build_default_training_configuration(include_heavy=False)

        def write_training_csv(tag: str, seed: int) -> Path:
            if process == WEAVING_PROCESS_ID:
                frame = generate_synthetic_weaving_training_frame(
                    num_orders=28, batches_per_order=3, seed=seed, zero_inflation_prob=0.25
                )
            else:
                frame = generate_synthetic_knitting_training_frame(
                    num_lots=36, runs_per_lot=3, seed=seed, zero_inflation_prob=0.15
                )
            for column in (*contract.business_keys, *contract.grouping_columns):
                frame[column] = tag + frame[column].astype(str)
            source = tmp_path / f"{tag}.csv"
            frame.to_csv(source, index=False)
            forecast = tmp_path / f"{tag}-forecast.csv"
            frame.head(6).drop(columns=[contract.target.feature.name]).to_csv(forecast, index=False)
            return source

        def prepare(source: Path) -> PreparedDatasetResult:
            return service.ingest_and_prepare(
                factory_id=factory,
                process_id=process,
                csv_path=source,
                purpose=DatasetPurpose.TRAINING,
                contract=contract,
            )

        def train(
            prepared: PreparedDatasetResult,
            *,
            policy: AcceptancePolicy,
            activate: bool,
            predecessor: UUID | None = None,
        ):
            return service.train(
                factory_id=factory,
                process_id=process,
                prepared=prepared,
                contract=contract,
                training_config=configuration,
                policy=policy,
                mode=TrainingMode.INITIAL if predecessor is None else TrainingMode.RETRAINING,
                previous_model_version_id=predecessor,
                activate_if_accepted=activate,
            )

        def predict(source: Path):
            return service.predict(
                factory_id=factory, process_id=process, csv_path=source, contract=contract
            )

        return service, scope, write_training_csv, prepare, train, predict

    return create


@contextmanager
def _install_bundle_fitting_guards(
    monkeypatch: pytest.MonkeyPatch,
    *,
    estimator_cls: type | None = None,
):
    counters: dict[str, int] = {"preprocessor_transform": 0, "estimator_predict": 0}

    def _make_forbidden(label: str):
        def _forbidden(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"FORBIDDEN_DURING_PREDICTION: {label} was invoked.")

        return _forbidden

    with monkeypatch.context() as mp:
        mp.setattr(
            ControlledAutoMLTrainer, "train", _make_forbidden("ControlledAutoMLTrainer.train")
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
            LocalModelRegistry,
            "transition",
            _make_forbidden("LocalModelRegistry.transition"),
        )
        for cls in (
            Ridge,
            HistGradientBoostingRegressor,
            RandomForestRegressor,
            CandidateHurdleEstimator,
            MeasuredHistoricalRateEstimator,
        ):
            mp.setattr(cls, "fit", _make_forbidden(f"{cls.__name__}.fit"))
        for attr in ("register_intent", "register_result"):
            mp.setattr(LocalTrainingRegistry, attr, _make_forbidden(f"Training.{attr}"))
        for attr in ("register_split", "issue_training_authorization"):
            mp.setattr(LocalSplitRegistry, attr, _make_forbidden(f"Split.{attr}"))
        mp.setattr(LocalEvaluationRegistry, "register_evaluation", _make_forbidden("Eval.register"))
        mp.setattr(ProtectedFinalEvaluator, "evaluate", _make_forbidden("ProtectedFinalEvaluator"))
        mp.setattr(LocalProtectedTestDataProvider, "open_test", _make_forbidden("Provider.open"))
        mp.setattr(LocalRecordUsageRegistry, "record_usage", _make_forbidden("Usage.record_usage"))
        mp.setattr(RecordMembershipBuilder, "build_and_register", _make_forbidden("Lineage.build"))
        mp.setattr(LocalRecordLineageRegistry, "register_identity", _make_forbidden("Lineage.id"))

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


def test_derived_formulas_are_row_and_order_independent() -> None:
    """Textile derived Waste formulas must be deterministic and order-independent."""
    epi = pd.Series([60.0, 70.0, np.nan, -5.0])
    ppi = pd.Series([50.0, 55.0, 40.0, 40.0])
    w_res = compute_weaving_thread_density_sum(epi, ppi)
    assert w_res.iloc[0] == 110.0
    assert w_res.iloc[1] == 125.0
    assert pd.isna(w_res.iloc[2])
    assert pd.isna(w_res.iloc[3])
    w_rev = compute_weaving_thread_density_sum(epi.iloc[::-1], ppi.iloc[::-1])
    pd.testing.assert_series_equal(w_res, w_rev.iloc[::-1])

    tex = pd.Series([25.0, 36.0, 0.0, -4.0, np.nan])
    stitch = pd.Series([2.5, 3.0, 2.5, 2.5, 2.5])
    k_res = compute_knitting_tightness_factor(tex, stitch)
    assert k_res.iloc[0] == pytest.approx(20.0)
    assert k_res.iloc[1] == pytest.approx(20.0)
    assert pd.isna(k_res.iloc[2])
    assert pd.isna(k_res.iloc[3])
    assert pd.isna(k_res.iloc[4])
    k_rev = compute_knitting_tightness_factor(tex.iloc[::-1], stitch.iloc[::-1])
    pd.testing.assert_series_equal(k_res, k_rev.iloc[::-1])


@pytest.mark.parametrize(
    ("injection_stage", "replace_converter", "forbidden_stage"),
    [
        (DatasetState.INGESTED, False, DatasetState.MAPPED),
        (DatasetState.INGESTED, True, DatasetState.MAPPED),
        (DatasetState.MAPPED, False, DatasetState.ENGINEERED),
    ],
)
def test_c1_unit_profile_cannot_drift_during_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    injection_stage: DatasetState,
    replace_converter: bool,
    forbidden_stage: DatasetState,
) -> None:
    """Mid-publication unit-converter drift aborts downstream stages and recovers cleanly."""
    service = TextilePipelineService(tmp_path / "state")
    _, _, contract, _ = resolve_process_spec(WEAVING_PROCESS_ID, use_synthetic_confirmation=True)
    path = tmp_path / "source.csv"
    generate_synthetic_weaving_training_frame(num_orders=4, batches_per_order=2, seed=42).to_csv(
        path, index=False
    )
    baseline = service.ingest_and_prepare(
        factory_id=uuid4(),
        process_id=WEAVING_PROCESS_ID,
        csv_path=path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        register_lineage=False,
    )
    services = service._compose(WEAVING_PROCESS_ID)
    registry = services.dataset_registry
    register = registry.register
    context = baseline.context.model_copy(update={"execution_id": uuid4()})
    descriptor = build_preparation_descriptor(services)

    def register_with_change(*, factory_id, artifact):
        publication = register(factory_id=factory_id, artifact=artifact)
        if artifact.metadata.state == injection_stage:
            if replace_converter:
                services.mapper._unit_converter = UnitConverter()
            else:
                services.mapper._unit_converter._textile_measurements = False
        if (
            artifact.metadata.state == DatasetState.MAPPED
            and injection_stage == DatasetState.INGESTED
        ):
            if replace_converter:
                services.mapper._unit_converter = UnitConverter(textile_measurements=True)
            else:
                services.mapper._unit_converter._textile_measurements = True
        return publication

    options = {
        "context": context,
        "raw_artifact": baseline.raw_artifact,
        "contract": contract,
        "mapping": baseline.mapping,
    }
    with monkeypatch.context() as fault:
        fault.setattr(registry, "register", register_with_change)
        try:
            services.workflow().prepare_dataset(**options)
        except (AttributeError, ValueError):
            pass

    with pytest.raises(RegistryNotFoundError):
        registry.get(
            factory_id=context.factory_id,
            dataset_revision_id=_identity(context, forbidden_stage.value),
        )
    assert build_preparation_descriptor(services) == descriptor
    recovered, _ = services.workflow().prepare_dataset(**options)
    assert (
        recovered.reference.factory_id
        == baseline.engineered_artifact.reference.factory_id
        == context.factory_id
    )
    assert recovered.reference.format == baseline.engineered_artifact.reference.format
    assert recovered.reference.size_bytes == baseline.engineered_artifact.reference.size_bytes
    assert (
        recovered.reference.content_sha256 == baseline.engineered_artifact.reference.content_sha256
    )
    assert recovered.reference.artifact_id != baseline.engineered_artifact.reference.artifact_id
    assert recovered.metadata.revision_id == _identity(context, DatasetState.ENGINEERED.value)
    assert recovered.metadata.revision_id != baseline.engineered_artifact.metadata.revision_id


def test_positive_control_fitting_guards_catch_attempted_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive control confirming class-level fitting guards fail fast on fit attempts."""
    X = np.array([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]])
    y = np.array([1.0, 2.0, 3.0])

    with _install_bundle_fitting_guards(monkeypatch):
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


@pytest.mark.parametrize(
    "family",
    [ModelFamily.HURDLE_REGRESSION, ModelFamily.HISTORICAL_RATE],
)
def test_hurdle_and_historical_rate_zero_fitting_bundle_inference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    family: ModelFamily,
) -> None:
    """Focused zero-fitting bundle check for hurdle and historical-rate estimators."""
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
    with _install_bundle_fitting_guards(monkeypatch, estimator_cls=type(estimator)) as counters:
        y_hat = bundle_prediction(reloaded_bundle, pr_df, contract=contract, family=family)

    assert counters["preprocessor_transform"] == 1
    assert counters["estimator_predict"] == 1
    assert y_hat.shape == (len(pred_df),)
    assert np.isfinite(y_hat).all()


@pytest.mark.parametrize("process", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_authorized_evaluation_replay_reuses_receipt_without_new_protected_access(
    process: str, monkeypatch: pytest.MonkeyPatch, make_textile_case
) -> None:
    """Authorized evaluation receipt is reused across replay without re-opening test data."""
    calls: Counter[str] = Counter()
    provider = LocalProtectedTestDataProvider
    prepare_impl = provider.prepare
    open_impl = provider.open_test

    def counted_prepare(self, **kwargs):
        calls["prepare"] += 1
        return prepare_impl(self, **kwargs)

    def counted_open(self, **kwargs):
        calls["open_test"] += 1
        return open_impl(self, **kwargs)

    monkeypatch.setattr(provider, "prepare", counted_prepare)
    monkeypatch.setattr(provider, "open_test", counted_open)
    service, scope, source, prepare, train, _ = make_textile_case(process)
    acceptance = _policy()
    path = source("approved", 42)
    preview = prepare(path)
    completed = train(preview, policy=acceptance, activate=False)
    assert completed.evaluation.decision == EvaluationDecision.ACCEPTED
    assert completed.evaluation.evidence is not None
    assert calls == {"prepare": 1, "open_test": 1}
    ledger = _protected_usage(service, completed.split_manifest)
    assert len(ledger) == len(completed.split_manifest.test.record_ids) > 0

    before_activation = train(preview, policy=acceptance, activate=False)
    assert before_activation.reused
    assert before_activation.evaluation == completed.evaluation
    assert _protected_usage(service, completed.split_manifest) == ledger
    assert calls == {"prepare": 1, "open_test": 1}

    service.stores.model_registry.transition(
        request=_activation_request(scope, completed.model_version)
    )
    new_preview = prepare(path)
    assert new_preview.context.execution_id != preview.context.execution_id
    after_activation = train(new_preview, policy=acceptance, activate=True)
    assert after_activation.reused and after_activation.activated
    assert after_activation.evaluation == completed.evaluation
    assert after_activation.model_version == completed.model_version
    assert _protected_usage(service, completed.split_manifest) == ledger
    assert calls == {"prepare": 1, "open_test": 1}


def test_two_validated_weaving_candidates_have_one_first_activation_winner(
    make_textile_case,
) -> None:
    """Concurrent FIRST_ACTIVATION transitions yield exactly one ACTIVE winner."""
    service, scope, source, prepare, train, _ = make_textile_case(WEAVING_PROCESS_ID)
    registry = service.stores.model_registry
    acceptance = _policy()
    versions = []
    for tag in ("cohort-a", "cohort-b"):
        result = train(prepare(source(tag, 42)), policy=acceptance, activate=False)
        assert result.evaluation.decision == EvaluationDecision.ACCEPTED
        versions.append(
            registry.get(
                scope=scope, model_version_id=result.model_version.model_version_id
            ).version
        )
        assert registry.get_active(scope=scope) is None

    rendezvous = Barrier(2, timeout=20)

    def activate(version):
        request = _activation_request(scope, version)
        rendezvous.wait()
        try:
            return registry.transition(request=request)
        except RegistryConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(activate, versions))
    assert sum(result is None for result in outcomes) == 1
    winners = [result for result in outcomes if result is not None]
    assert len(winners) == 1
    assert registry.get_active_snapshot(scope=scope).active_generation == 1
    assert len(registry.list_transitions(scope=scope)) == 1


@pytest.mark.parametrize("process", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_fresh_authorized_challenger_evaluation_uses_one_protected_access(
    process: str, monkeypatch: pytest.MonkeyPatch, make_textile_case
) -> None:
    """Fresh retraining challenger uses one protected evaluation and preserves active model."""
    service, scope, source, prepare, train, _ = make_textile_case(process)
    acceptance = _policy()
    initial = train(prepare(source("baseline", 42)), policy=acceptance, activate=True)
    assert initial.activated
    earlier = service.stores.model_registry.get_active_snapshot(scope=scope)
    fresh = prepare(source("challenger", 77))

    calls: Counter[str] = Counter()
    provider_type = LocalProtectedTestDataProvider
    evaluation_impl = ProtectedFinalEvaluator.evaluate
    open_impl = provider_type.open_test

    def counted_evaluation(self, **kwargs):
        calls["evaluate"] += 1
        return evaluation_impl(self, **kwargs)

    def counted_open(self, **kwargs):
        calls["open_test"] += 1
        return open_impl(self, **kwargs)

    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", counted_evaluation)
    monkeypatch.setattr(provider_type, "open_test", counted_open)
    challenger = train(
        fresh,
        policy=acceptance,
        activate=True,
        predecessor=initial.model_version.model_version_id,
    )
    assert not challenger.reused and not challenger.activated
    assert challenger.evaluation.evidence is not None
    assert calls == {"evaluate": 1, "open_test": 1}
    assert len(_protected_usage(service, challenger.split_manifest)) == len(
        challenger.split_manifest.test.record_ids
    )
    assert service.stores.model_registry.get_active_snapshot(scope=scope) == earlier


@pytest.mark.parametrize(
    ("decision", "improvement", "activate"),
    [(EvaluationDecision.ACCEPTED, 0.5, False), (EvaluationDecision.REJECTED, 99.9, True)],
    ids=["accepted-opt-out", "rejected"],
)
def test_initial_candidate_does_not_transition_without_applicable_activation(
    decision: EvaluationDecision, improvement: float, activate: bool, make_textile_case
) -> None:
    """Initial training leaves active model unset when opt-out or evaluation rejected."""
    service, scope, source, prepare, train, _ = make_textile_case(WEAVING_PROCESS_ID)
    acceptance = _policy(improvement)
    result = train(prepare(source("initial", 42)), policy=acceptance, activate=activate)
    registry = service.stores.model_registry
    assert result.evaluation.decision == decision
    assert not result.activated
    assert registry.get_active(scope=scope) is None
    assert registry.list_transitions(scope=scope) == ()


def test_training_publication_failure_surfaces_without_candidate_or_activation(
    monkeypatch: pytest.MonkeyPatch, make_textile_case
) -> None:
    """Training publication failure surfaces before candidate registration or activation."""
    service, scope, source, prepare, train, _ = make_textile_case(WEAVING_PROCESS_ID)
    acceptance = _policy()
    prepared = prepare(source("initial", 42))

    def fail_register_result(*, factory_id, key, result):
        raise RegistryConflictError("Simulated provenance registration failure.")

    monkeypatch.setattr(service.stores.training_registry, "register_result", fail_register_result)
    with pytest.raises(RegistryConflictError, match="Simulated provenance registration failure"):
        train(prepared, policy=acceptance, activate=True)
    registry = service.stores.model_registry
    assert registry.list_versions(scope=scope) == ()
    assert registry.get_active(scope=scope) is None
    assert registry.list_transitions(scope=scope) == ()


@pytest.mark.parametrize("process", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_completed_retraining_replay_preserves_active_prediction(
    process: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_textile_case
) -> None:
    """Completed challenger retraining replay skips fitting and keeps predictions identical."""
    service, scope, source, prepare, train, predict = make_textile_case(process)
    registry = service.stores.model_registry
    acceptance = _policy()
    first = train(prepare(source("base", 42)), policy=acceptance, activate=True)
    assert first.activated
    active_version = first.model_version.model_version_id
    snapshot = registry.get_active_snapshot(scope=scope)
    transitions = registry.list_transitions(scope=scope)
    source("challenger", 77)
    forecast = tmp_path / "challenger-forecast.csv"

    before = predict(forecast)
    assert before.model.model_version_id == active_version
    assert all(p.status == PredictionStatus.SUCCEEDED for p in before.predictions)

    prepared = prepare(tmp_path / "challenger.csv")
    challenger = train(prepared, policy=acceptance, activate=True, predecessor=active_version)
    assert not challenger.reused and not challenger.activated
    assert challenger.model_version.previous_model_version_id == active_version

    monkeypatch.setattr(
        service.stores.trainer,
        "train",
        lambda *args, **kwargs: pytest.fail("Completed retraining replay must not fit."),
    )
    new_preview = prepare(tmp_path / "challenger.csv")
    for replay in (prepared, new_preview):
        result = train(replay, policy=acceptance, activate=True, predecessor=active_version)
        assert result.reused
        assert result.reuse_mode == "completed_workflow"
        assert result.model_version.model_version_id == challenger.model_version.model_version_id
        assert registry.get_active_snapshot(scope=scope) == snapshot
        assert registry.list_transitions(scope=scope) == transitions

    after = predict(forecast)
    assert after.model.model_version_id == active_version
    expected = [p.predicted_value for p in before.predictions]
    assert [p.predicted_value for p in after.predictions] == pytest.approx(
        expected, rel=1e-12, abs=1e-12
    )


def test_malformed_prediction_input_fails_before_inference_and_model_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Malformed prediction inputs stop before trainer, bundle scoring, or observation writes."""
    root = tmp_path / "storage"
    service = TextilePipelineService(root)
    factory = uuid4()
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    train_df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    inputs = generate_synthetic_weaving_prediction_frame(num_batches=6, seed=99)
    train_csv = tmp_path / "train.csv"
    train_df.to_csv(train_csv, index=False)
    acceptance = _policy()
    prep = service.ingest_and_prepare(
        factory_id=factory,
        process_id=WEAVING_PROCESS_ID,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    result = service.train(
        factory_id=factory,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=acceptance,
        activate_if_accepted=True,
    )
    assert result.activated and result.model_version is not None
    scope = result.model_version.scope
    active = service.stores.model_registry.get_active_snapshot(scope=scope)

    def unexpected(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("Malformed prediction must stop before fitting, scoring, or observation.")

    monkeypatch.setattr(ControlledAutoMLTrainer, "train", unexpected)
    monkeypatch.setattr(prediction_engine, "bundle_prediction", unexpected)
    monkeypatch.setattr(
        type(service.stores.lineage_registry), "register_prediction_observations", unexpected
    )

    measured = "planned_beam_length_yds"
    key = contract.business_keys[0]
    missing_path = tmp_path / "missing.csv"
    inputs.drop(columns=[measured]).to_csv(missing_path, index=False)
    with pytest.raises(
        ValueError, match=r"Required canonical columns are missing.*planned_beam_length_yds"
    ):
        service.predict(
            factory_id=factory,
            process_id=WEAVING_PROCESS_ID,
            csv_path=missing_path,
            contract=contract,
        )
    assert service.stores.model_registry.get_active_snapshot(scope=scope) == active

    negative = inputs.copy()
    negative.loc[negative.index[0], measured] = -10
    duplicate = inputs.copy()
    duplicate.loc[duplicate.index[1], key] = duplicate.loc[duplicate.index[0], key]
    for frame, issue_code, column in (
        (negative, "CONSTRAINT_RANGE_VIOLATION", measured),
        (duplicate, "DUPLICATE_BUSINESS_KEY", key),
    ):
        path = tmp_path / f"{issue_code}.csv"
        frame.to_csv(path, index=False)
        with pytest.raises(DatasetPreparationBlocked) as stopped:
            service.predict(
                factory_id=factory,
                process_id=WEAVING_PROCESS_ID,
                csv_path=path,
                contract=contract,
            )
        assert stopped.value.result.stage == PipelineStage.SEMANTIC_VALIDATION
        assert stopped.value.result.report is not None
        assert any(
            issue.code == issue_code and column in issue.columns
            for issue in stopped.value.result.report.issues
        )
        assert service.stores.model_registry.get_active_snapshot(scope=scope) == active
