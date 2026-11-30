"""Focused regressions for the WP05 independent review."""

import pickle
import weakref
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError
from sklearn.linear_model import Ridge

from taqamind.core.automl import ControlledAutoMLTrainer, LocalDevelopmentDataProvider
from taqamind.core.automl import trainer as trainer_module
from taqamind.core.automl.candidate_bundle import bundle_prediction
from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    CandidatePreprocessor,
    PreprocessingError,
    apply_scale,
    candidate_implementation_fingerprint,
    stable_scale,
)
from taqamind.core.contracts.enums import MissingValuePolicy
from taqamind.core.contracts.feature import FeatureContract
from taqamind.core.interfaces.candidates import CandidateStatus
from taqamind.core.interfaces.evaluation import AcceptancePolicy
from taqamind.core.interfaces.storage import ArtifactIntegrityError
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    TrainingConfiguration,
)
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter
from tests.core.test_automl_and_evaluation import _setup_split_and_registries
from tests.core.test_wp05_candidate_preprocessing import BUDGET, LINE, MASS, _build_contract


def _with_feature(name, **updates):
    contract = _build_contract()
    raw = contract.model_dump()
    raw["features"] = tuple(
        FeatureContract.model_validate({**feature.model_dump(), **updates})
        if feature.name == name
        else feature
        for feature in contract.features
    )
    return type(contract).model_validate(raw)


@pytest.fixture
def flow(tmp_path):
    (
        contract,
        _,
        _,
        _,
        manifest,
        authorization,
        storage,
        model_storage,
        dataset_registry,
        lineage_registry,
        split_registry,
        usage_registry,
        _,
        _,
    ) = _setup_split_and_registries(tmp_path)
    provider = LocalDevelopmentDataProvider(
        partition_root=tmp_path / "wp05_review",
        storage=storage,
        dataset_registry=dataset_registry,
        lineage_registry=lineage_registry,
        split_registry=split_registry,
        usage_registry=usage_registry,
    )
    return contract, manifest, authorization, provider, model_storage


def _train(flow, model, challenger=ModelFamily.RIDGE):
    contract, _, auth, _, _ = flow
    return model.train(
        authorization=auth,
        contract=contract,
        configuration=TrainingConfiguration(
            candidates=(
                CandidateConfiguration(
                    family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE
                ),
                CandidateConfiguration(family=challenger, role=CandidateRole.CHALLENGER),
            ),
            justification="Check WP05 candidate boundaries.",
        ),
        policy=AcceptancePolicy(minimum_improvement_pct=1, justification="WP05 review."),
    )


def test_nullable_optional_reject_is_invalid_contract():
    with pytest.raises(ValidationError, match="Nullable features cannot use the reject"):
        _with_feature(LINE, required=False, nullable=True, missing_policy=MissingValuePolicy.REJECT)


@pytest.mark.parametrize(
    "error",
    [
        ArtifactIntegrityError("fixture checksum mismatch"),
        ValueError("fixture invalid storage configuration"),
        MemoryError("fixture allocation failure"),
    ],
)
def test_storage_errors_are_not_candidate_failures(flow, monkeypatch, error):
    contract, _, _, provider, storage = flow

    def fail(**kwargs):
        raise error

    monkeypatch.setattr(storage, "put", fail)
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=storage)
    with pytest.raises(type(error), match=str(error)):
        _train(flow, trainer)


def test_xgboost_import_error_after_resolution_propagates(flow, monkeypatch):
    pytest.importorskip("xgboost")
    _, _, _, provider, storage = flow
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=storage)
    original = trainer._build_estimator

    def build(**kwargs):
        if kwargs["candidate"].family == ModelFamily.XGBOOST:
            raise ImportError("fixture estimator initialization")
        return original(**kwargs)

    monkeypatch.setattr(trainer, "_build_estimator", build)
    with pytest.raises(ImportError, match="fixture estimator initialization"):
        _train(flow, trainer, ModelFamily.XGBOOST)


@pytest.mark.parametrize("failure", ["fit", "predict", "serialization"])
def test_failed_candidate_releases_estimator_before_next_candidate(flow, monkeypatch, failure):
    _, _, _, provider, storage = flow
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=storage)
    original = trainer._build_estimator
    original_dump = pickle.dump
    failed_state = None

    def build(**kwargs):
        nonlocal failed_state
        if failed_state is not None:
            assert failed_state() is None
        estimator = original(**kwargs)
        if kwargs["candidate"].family == ModelFamily.DUMMY_REGRESSOR and failure != "serialization":
            failed_state = weakref.ref(estimator)

            def fail(*args, **kwargs):
                raise PreprocessingError(f"fixture {failure} failure")

            setattr(estimator, failure, fail)
        return estimator

    def dump(bundle, stream):
        nonlocal failed_state
        if failure == "serialization" and bundle["family"] == "dummy_regressor":
            failed_state = weakref.ref(bundle["estimator"])
            raise PreprocessingError("fixture serialization budget rejection")
        return original_dump(bundle, stream)

    monkeypatch.setattr(trainer, "_build_estimator", build)
    monkeypatch.setattr(trainer_module.pickle, "dump", dump)
    result = _train(flow, trainer)
    assert [r.status for r in result.results] == [CandidateStatus.FAILED, CandidateStatus.SUCCEEDED]


def _bundle(prep, estimator, contract):
    return {
        "bundle_version": 1,
        "preprocessing_version": prep.version,
        "preprocessing_profile": prep.profile.value,
        "family": prep.family.value,
        "predictor_names": contract.predictor_names,
        "target_name": contract.target.feature.name,
        "contract_version": str(contract.version),
        "must_be_non_negative": True,
        "feature_names_out": prep.feature_names_out_,
        "output_sources": prep.output_sources,
        "matrix_format": prep.matrix_format,
        "matrix_dtype": prep.matrix_dtype,
        "allocation_limit_bytes": prep.allocation_limit_bytes,
        "preprocessor": prep,
        "estimator": estimator,
    }


@pytest.mark.parametrize("change", [{"scale": (1.0,)}, {"imputation": 100.0}])
def test_malformed_numeric_fitted_state_is_rejected_with_controlled_error(change):
    contract = _build_contract()
    frame = pd.DataFrame({MASS: [10.0, 20.0], LINE: ["a", "b"]})
    fitted = CandidatePreprocessor.fit(
        frame, family=ModelFamily.RIDGE, contract=contract, allocation_limit_bytes=BUDGET
    )
    estimator = Ridge(solver="lsqr").fit(fitted.transform(frame), [1.0, 2.0])
    malformed = replace(fitted, states=(replace(fitted.states[0], **change), fitted.states[1]))
    with pytest.raises(PreprocessingError, match="fitted"):
        bundle_prediction(
            _bundle(malformed, estimator, contract),
            frame,
            contract=contract,
            family=ModelFamily.RIDGE,
        )


def test_effective_fingerprint_is_not_double_namespaced():
    effective = candidate_implementation_fingerprint()
    trainer = ControlledAutoMLTrainer(
        development_data_provider=None, model_storage=None, implementation_sha256=effective
    )
    assert trainer.implementation_sha256 == effective


def test_each_authorized_column_is_converted_once_per_partition(flow, monkeypatch):
    _, _, _, provider, storage = flow
    converter_calls = []
    original = ContractTypeConverter.convert

    def convert(self, series, **kwargs):
        converter_calls.append(series.name)
        return original(self, series, **kwargs)

    monkeypatch.setattr(ContractTypeConverter, "convert", convert)
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=storage)
    # Count only ML columns; split boundary revalidation also converts grouping columns.
    assert len(_train(flow, trainer).successful_results) == 2
    measured = {name: converter_calls.count(name) for name in (MASS, LINE, "scrap_kg")}
    assert measured == {MASS: 2, LINE: 2, "scrap_kg": 2}


def test_scale_for_adjacent_large_values_preserves_measured_spread():
    high = np.finfo(float).max
    low = np.nextafter(high, 0)
    scale = stable_scale(np.array([low, high]))
    assert scale[0] * scale[1] == pytest.approx((high - low) / 2)
    assert np.isfinite(apply_scale(np.array([low, high]), scale)).all()


@pytest.mark.parametrize(
    "family",
    [
        ModelFamily.DUMMY_REGRESSOR,
        ModelFamily.HISTORICAL_RATE,
        ModelFamily.RIDGE,
        ModelFamily.RANDOM_FOREST,
    ],
)
def test_absence_and_missing_semantics_on_fit_and_transform(family):
    complete = pd.DataFrame({MASS: [10.0, 20.0], LINE: ["a", "b"]})
    absent = complete.drop(columns=MASS)
    partial = complete.assign(**{MASS: [10.0, None]})
    missing = complete.assign(**{MASS: [None, None]})

    def fit(frame, contract):
        return CandidatePreprocessor.fit(
            frame, family=family, contract=contract, allocation_limit_bytes=BUDGET
        )

    rejected = _with_feature(MASS, required=False)
    fitted = fit(complete, rejected)
    for invalid in (absent, partial, missing):
        with pytest.raises(PreprocessingError, match="Missing"):
            fit(invalid, rejected)
        with pytest.raises(PreprocessingError, match="Missing"):
            fitted.transform(invalid)

    allowed = _with_feature(
        MASS, required=False, nullable=True, missing_policy=MissingValuePolicy.ALLOW
    )
    fitted = fit(complete, allowed)
    for frame in (absent, partial, missing):
        if family == ModelFamily.RIDGE:
            with pytest.raises(PreprocessingError, match="finite"):
                fit(frame, allowed)
            with pytest.raises(PreprocessingError, match="finite"):
                fitted.transform(frame)
        else:
            result = fitted.transform(frame)
            assert result.shape[0] == 2
            if family != ModelFamily.DUMMY_REGRESSOR:
                assert np.isnan(result[-1, 0])

    imputed = _with_feature(
        MASS, required=False, nullable=True, missing_policy=MissingValuePolicy.IMPUTE
    )
    fitted = fit(partial, imputed)
    result = fitted.transform(absent)
    if family == ModelFamily.HISTORICAL_RATE:
        assert np.isnan(result[:, 0]).all()
    elif family != ModelFamily.DUMMY_REGRESSOR:
        if hasattr(result, "toarray"):
            result = result.toarray()
        np.testing.assert_array_equal(result[:, 0], [10.0, 10.0])
        with pytest.raises(PreprocessingError, match="no observed"):
            fit(missing, imputed)

    required = _with_feature(MASS, nullable=True, missing_policy=MissingValuePolicy.ALLOW)
    with pytest.raises(PreprocessingError, match="Missing resolved"):
        fit(absent, required)
    with pytest.raises(PreprocessingError, match="Missing resolved"):
        fit(complete, required).transform(absent)


@pytest.mark.parametrize("values", [[0.0, 0.0], [5.0, 5.0], [1e308, -1e308]])
def test_finite_scale_edge_inputs(values):
    frame = np.asarray(values)
    assert np.isfinite(apply_scale(frame, stable_scale(frame))).all()


def test_subnormal_scale_and_out_of_range_transform():
    tiny = np.nextafter(0.0, 1.0)
    scale = stable_scale(np.array([tiny, 2 * tiny]))
    np.testing.assert_array_equal(apply_scale(np.array([tiny, 2 * tiny]), scale), [2.0, 4.0])
    with pytest.raises(PreprocessingError, match="unsupported value"):
        apply_scale(np.array([1.0]), scale)


def test_measured_rate_overflow_is_controlled():
    model = trainer_module.MeasuredHistoricalRateEstimator()
    with pytest.raises(PreprocessingError, match="aggregate"):
        model.fit(np.array([[1e308], [1e308]]), np.array([1.0, 1.0]))
    model.fit(np.array([[1.0]]), np.array([1e308]))
    with pytest.raises(PreprocessingError, match="prediction is not finite"):
        model.predict(np.array([[2.0]]))


@pytest.mark.parametrize("family", [ModelFamily.HISTORICAL_RATE, ModelFamily.HURDLE_REGRESSION])
def test_versioned_bundle_rejects_profile_specific_invalid_state(family):
    contract = _build_contract()
    frame = pd.DataFrame({MASS: [10.0, 20.0, 30.0], LINE: ["a", "b", "a"]})
    prep = CandidatePreprocessor.fit(
        frame, family=family, contract=contract, allocation_limit_bytes=BUDGET
    )
    matrix = prep.transform(frame)
    if family == ModelFamily.HISTORICAL_RATE:
        estimator = trainer_module.MeasuredHistoricalRateEstimator().fit(
            matrix, np.array([1.0, 2.0, 3.0])
        )
        prep = replace(prep, states=(replace(prep.states[0], scale=(2.0, 1.0)),))
    else:
        estimator = trainer_module.CandidateHurdleEstimator(
            numerical_columns=prep.numerical_columns, random_state=1, max_iter=10
        ).fit(matrix, np.array([0.0, 2.0, 0.0]))
        estimator._probability_scales = ((1.0,),)
    with pytest.raises(PreprocessingError, match="fitted"):
        bundle_prediction(
            _bundle(prep, estimator, contract), frame, contract=contract, family=family
        )


def test_explicit_effective_and_raw_override_are_distinguished():
    raw = "f" * 64
    effective = candidate_implementation_fingerprint(raw)
    with pytest.raises(ValueError, match="Effective implementation fingerprint"):
        ControlledAutoMLTrainer(
            development_data_provider=None, model_storage=None, implementation_sha256=raw
        )
    trainer = ControlledAutoMLTrainer(
        development_data_provider=None,
        model_storage=None,
        implementation_sha256=effective,
        implementation_override_sha256=raw,
    )
    assert trainer.implementation_sha256 == effective


def test_previous_wp05_bundle_keeps_its_serialized_scaling():
    assert PREPROCESSING_VERSION > 1
    contract = _build_contract()
    frame = pd.DataFrame({MASS: [10.0, 20.0], LINE: ["a", "b"]})
    prep = CandidatePreprocessor.fit(
        frame, family=ModelFamily.RIDGE, contract=contract, allocation_limit_bytes=BUDGET
    )
    older = replace(prep, version=1)
    estimator = Ridge(solver="lsqr").fit(older.transform(frame), [1.0, 2.0])
    saved = pickle.loads(pickle.dumps(_bundle(older, estimator, contract)))
    np.testing.assert_allclose(
        bundle_prediction(saved, frame, contract=contract, family=ModelFamily.RIDGE),
        estimator.predict(older.transform(frame)),
    )
