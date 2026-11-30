"""WP05 contract, estimator, resource and historical bundle acceptance tests."""

import base64
import hashlib
import pickle
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.sparse import csr_matrix, isspmatrix_csr
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import ElasticNet, Ridge

from taqamind.core.automl.candidate_bundle import bundle_prediction
from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor, PreprocessingError
from taqamind.core.automl.trainer import (
    CandidateHurdleEstimator,
    ControlledAutoMLTrainer,
    MeasuredHistoricalRateEstimator,
)
from taqamind.core.contracts.enums import DataType, MissingValuePolicy
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.training import ModelFamily
from tests.core.test_automl_and_evaluation import _build_contract

MASS = "planned_mass_kg"
LINE = "line_code"
BUDGET = 64 * 1024**2


def _contract(**updates):
    contract = _build_contract()
    features = tuple(
        feature.model_copy(update=updates[feature.name]) if feature.name in updates else feature
        for feature in contract.features
    )
    return contract.model_copy(update={"features": features})


def _fit(frame, family=ModelFamily.RIDGE, contract=None, *, budget=BUDGET):
    return CandidatePreprocessor.fit(
        frame,
        family=family,
        contract=contract or _build_contract(),
        allocation_limit_bytes=budget,
    )


def _nullable(policy=MissingValuePolicy.ALLOW, *, required=True):
    return {"nullable": True, "missing_policy": policy, "required": required}


@pytest.mark.parametrize("family", list(ModelFamily))
def test_strategy_has_family_specific_dimensions_and_preserves_rows(family):
    frame = pd.DataFrame({MASS: [10, 20, 30], LINE: ["B", "A", "B"]}, index=[9, 9, 3])
    prep = _fit(frame, family)
    result = prep.transform(frame[[LINE, MASS]])
    expected_width = (
        0
        if family == ModelFamily.DUMMY_REGRESSOR
        else 1
        if family == ModelFamily.HISTORICAL_RATE
        else 5
    )
    assert result.shape == (3, expected_width)
    assert result.dtype == np.float64
    assert isspmatrix_csr(result) == (family in {ModelFamily.RIDGE, ModelFamily.ELASTIC_NET})
    assert prep.family == family
    assert len(prep.output_sources) == expected_width
    with pytest.raises(FrozenInstanceError):
        prep.allocation_limit_bytes = 1
    if family == ModelFamily.HISTORICAL_RATE:
        np.testing.assert_array_equal(result[:, 0], [10, 20, 30])


def test_categorical_literal_missing_and_unknown_are_distinct_and_frozen():
    contract = _contract(**{LINE: _nullable()})
    train = pd.DataFrame({MASS: [10, 10, 10], LINE: ["__MISSING__", None, "A"]})
    prep = _fit(train, ModelFamily.HIST_GRADIENT_BOOSTING, contract)
    before = pickle.dumps(prep)
    val = pd.DataFrame({MASS: [11] * 3, LINE: ["__MISSING__", pd.NA, "unseen"]}, index=[8, 2, 2])
    val_before = val.copy()
    transformed = prep.transform(val)
    idx = {name: i for i, name in enumerate(prep.feature_names_out_)}
    assert transformed[0, idx[f"{LINE}:value:1"]] == 1
    assert transformed[1, idx[f"{LINE}:missing"]] == 1
    assert transformed[2, idx[f"{LINE}:unknown"]] == 1
    assert len({tuple(row) for row in transformed}) == 3
    assert pickle.dumps(prep) == before
    pd.testing.assert_frame_equal(val, val_before)


def test_optional_absence_on_fit_keeps_frozen_schema():
    contract = _contract(**{LINE: _nullable(required=False)})
    prep = _fit(pd.DataFrame({MASS: [10, 20]}), ModelFamily.RANDOM_FOREST, contract)
    matrix = prep.transform(pd.DataFrame({MASS: [20, 20], LINE: [None, "new"]}))
    np.testing.assert_array_equal(matrix, [[20, 1, 0], [20, 0, 1]])


@pytest.mark.parametrize("bad", ["bad", "inf", -np.inf, True, 1 + 2j])
def test_invalid_numerics_are_rejected_not_imputed(bad):
    contract = _contract(**{MASS: _nullable(MissingValuePolicy.IMPUTE)})
    prep = _fit(pd.DataFrame({MASS: [10, 20], LINE: ["A", "A"]}), contract=contract)
    with pytest.raises(PreprocessingError, match="Invalid values"):
        prep.transform(pd.DataFrame({MASS: [bad], LINE: ["A"]}))


def test_missing_policy_numeric_native_and_finite_profiles():
    frame = pd.DataFrame({MASS: pd.Series([10, pd.NA], dtype="Float64"), LINE: ["A", "A"]})
    with pytest.raises(PreprocessingError, match="Missing values rejected"):
        _fit(frame)
    contract = _contract(**{MASS: _nullable()})
    with pytest.raises(PreprocessingError, match="requires finite"):
        _fit(frame, contract=contract)
    rf = _fit(frame, ModelFamily.RANDOM_FOREST, contract)
    model_input = rf.transform(frame)
    assert np.isnan(model_input[1, 0])
    model = RandomForestRegressor(n_estimators=2, random_state=3).fit(model_input, [1.0, 3.0])
    assert np.isfinite(model.predict(model_input)).all()
    impute = _contract(**{MASS: _nullable(MissingValuePolicy.IMPUTE)})
    np.testing.assert_array_equal(
        _fit(frame, ModelFamily.RANDOM_FOREST, impute).transform(frame)[:, 0], [10, 10]
    )
    with pytest.raises(PreprocessingError, match="no observed training value"):
        _fit(frame.assign(**{MASS: pd.NA}), contract=impute)


def test_required_derived_absence_and_duplicate_column_fail_before_fit():
    contract = _contract(**{MASS: {"origin": "derived"}})
    with pytest.raises(PreprocessingError, match="Missing resolved predictor"):
        _fit(pd.DataFrame({LINE: ["A"]}), contract=contract)
    frame = pd.DataFrame([[10, 20, "A"]], columns=[MASS, MASS, LINE])
    with pytest.raises(PreprocessingError, match="duplicate column"):
        _fit(frame)


def test_feature_identifier_collision_does_not_alias_numeric_column():
    contract = _build_contract()
    original = contract.get_feature(MASS)
    conflicting = original.model_copy(update={"name": f"{LINE}__a"})
    contract = contract.model_copy(update={"features": (*contract.features, conflicting)})
    frame = pd.DataFrame({MASS: [10, 20], LINE: ["a", "a"], conflicting.name: [3.0, 7.0]})
    prep = _fit(frame, ModelFamily.RANDOM_FOREST, contract)
    assert len(set(prep.feature_names_out_)) == 5
    assert prep.output_sources == (MASS, LINE, LINE, LINE, conflicting.name)


def test_numeric_scaling_is_train_only_and_sparse_without_dense_handoff(monkeypatch):
    train = pd.DataFrame({MASS: [10.0, 20.0, 30.0], LINE: ["A", "B", "A"]})
    prep = _fit(train)
    val = pd.DataFrame({MASS: [120.0, 130.0], LINE: ["other", "A"]}, index=[17, 9])
    before = pickle.dumps(prep)
    matrix = prep.transform(val)
    expected_std = np.sqrt(200 / 3)
    np.testing.assert_allclose(
        matrix[:, 0].toarray().ravel(), np.array([120.0, 130.0]) / expected_std
    )
    assert pickle.dumps(prep) == before

    def deny_dense(*args, **kwargs):
        pytest.fail("The linear profile unexpectedly densified its input.")

    monkeypatch.setattr(csr_matrix, "toarray", deny_dense)
    X = prep.transform(train)
    for estimator in (Ridge(solver="lsqr"), ElasticNet()):
        y = [1.0, 2.0, 3.0]
        assert np.isfinite(estimator.fit(X, y).predict(X)).all()


def test_integer_representability_and_extreme_median():
    integer = _contract(**{MASS: {"data_type": DataType.INTEGER}})
    frame = pd.DataFrame({MASS: [2**53 + 1, 2**53 + 4], LINE: ["A", "A"]})
    with pytest.raises(PreprocessingError, match="exactly in float64"):
        _fit(frame, contract=integer)
    frame = pd.DataFrame({MASS: [1.6e308, 1.7e308, None], LINE: ["A"] * 3})
    contract = _contract(**{MASS: _nullable(MissingValuePolicy.IMPUTE)})
    prep = _fit(frame, ModelFamily.HIST_GRADIENT_BOOSTING, contract)
    np.testing.assert_allclose(prep.transform(frame)[2, 0], 1.65e308)


def test_resource_rejection_precedes_vocabulary_or_dense_matrix_amplification(monkeypatch):
    frame = pd.DataFrame({MASS: np.arange(1000), LINE: [str(i) for i in range(1000)]})
    with pytest.raises(PreprocessingError, match="allocation estimate"):
        _fit(frame, ModelFamily.HIST_GRADIENT_BOOSTING, budget=120_000)
    with pytest.raises(PreprocessingError, match="allocation estimate"):
        _fit(frame, ModelFamily.DUMMY_REGRESSOR, budget=10)
    prep = _fit(frame, ModelFamily.HIST_GRADIENT_BOOSTING)

    def deny_matrix(*args, **kwargs):
        pytest.fail("Out-of-budget dense matrix allocated.")

    monkeypatch.setattr("taqamind.core.automl.candidate_preprocessing.np.zeros", deny_matrix)
    with pytest.raises(PreprocessingError, match="allocation estimate"):
        replace(prep, allocation_limit_bytes=1).transform(frame)


def test_historical_rate_uses_only_measured_pairs_and_denies_invalid_inference():
    train = pd.DataFrame({MASS: [10.0, None, 0, -1], LINE: ["A"] * 4})
    contract = _contract(**{MASS: _nullable(MissingValuePolicy.IMPUTE)})
    prep = _fit(train, ModelFamily.HISTORICAL_RATE, contract)
    matrix = prep.transform(train)
    assert np.isnan(matrix[1, 0])
    rate = MeasuredHistoricalRateEstimator().fit(matrix, np.array([2.0, 18.0, 5.0, 10.0]))
    assert rate.rate_ == pytest.approx(0.2)
    assert (
        rate.eligible_count_,
        rate.missing_denominator_count_,
        rate.zero_denominator_count_,
        rate.negative_denominator_count_,
    ) == (1, 1, 1, 1)
    np.testing.assert_array_equal(rate.predict(np.array([[15.0]])), [3.0])
    with pytest.raises(PreprocessingError, match="positive denominator"):
        rate.predict(np.array([[0.0]]))
    with pytest.raises(PreprocessingError, match="no eligible"):
        rate.fit(matrix[1:], np.array([18.0, 5.0, 10.0]))
    with pytest.raises(PreprocessingError, match="valid aligned"):
        rate.fit(matrix, np.array([2.0, np.nan, 5.0, 10.0]))


@pytest.mark.parametrize("targets", [[0] * 8, [2] * 8, [0, 2] * 4])
def test_hurdle_component_paths_preserve_positive_subset(targets):
    X = np.arange(8.0, dtype=float).reshape(-1, 1)
    fitted = CandidateHurdleEstimator(numerical_columns=(0,), random_state=2, max_iter=10)
    fitted.fit(X, np.array(targets))
    values = fitted.predict(X)
    assert values.shape == (8,)
    if not any(targets):
        np.testing.assert_array_equal(values, np.zeros(8))
    elif all(targets):
        np.testing.assert_array_equal(values, np.full(8, 2.0))
    else:
        assert np.all((values > 0) & (values < 2))
        assert fitted._reg.constant_.item() == 2


def test_trusted_historical_fixture_preserves_exact_legacy_transformation_and_prediction():
    fixture = Path(__file__).parent / "fixtures/wp05_legacy_ridge.pickle.b64"
    payload = base64.b64decode(fixture.read_text(encoding="ascii").strip(), validate=True)
    assert hashlib.sha256(payload).hexdigest() == (
        "4a0cf0bd3ed7e38ccbc4d525671205c893e5b01fdeb43b81c5d0778b39b30497"
    )
    bundle = pickle.loads(payload)
    frame = pd.DataFrame({MASS: [15.0, 25.0], LINE: ["A", "unknown"]})
    np.testing.assert_array_equal(
        bundle["preprocessor"].transform(frame), [[15.0, 1.0, 0.0], [25.0, 0.0, 0.0]]
    )
    np.testing.assert_allclose(
        bundle_prediction(bundle, frame, contract=_build_contract(), family=ModelFamily.RIDGE),
        [1.9557218584346745, 3.7025257249766144],
    )


def test_versioned_bundle_rejects_downgrade_and_wrong_estimator():
    contract = _build_contract()
    frame = pd.DataFrame({MASS: [10.0, 20.0], LINE: ["A", "B"]})
    prep = _fit(frame)
    bundle = {
        "bundle_version": 1,
        "preprocessing_version": prep.version,
        "preprocessing_profile": prep.profile.value,
        "output_sources": prep.output_sources,
        "matrix_format": prep.matrix_format,
        "matrix_dtype": prep.matrix_dtype,
        "allocation_limit_bytes": BUDGET,
        "preprocessor": prep,
        "estimator": Ridge(solver="lsqr").fit(prep.transform(frame), [1.0, 2.0]),
        "family": "ridge",
        "target_name": "scrap_kg",
        "contract_version": str(contract.version),
        "must_be_non_negative": True,
        "predictor_names": contract.predictor_names,
        "feature_names_out": prep.feature_names_out_,
    }
    restored = pickle.loads(pickle.dumps(bundle))
    assert bundle_prediction(
        restored, frame, contract=contract, family=ModelFamily.RIDGE
    ).shape == (2,)
    for version in (None, 2):
        with pytest.raises(DataAccessDeniedError, match="version or family"):
            bundle_prediction(
                bundle | {"bundle_version": version},
                frame,
                contract=contract,
                family=ModelFamily.RIDGE,
            )
    with pytest.raises(DataAccessDeniedError, match="estimator"):
        bundle_prediction(
            bundle | {"estimator": ElasticNet().fit(prep.transform(frame), [1.0, 2.0])},
            frame,
            contract=contract,
            family=ModelFamily.RIDGE,
        )
    with pytest.raises(DataAccessDeniedError, match="metadata"):
        bundle_prediction(
            bundle | {"output_sources": ()}, frame, contract=contract, family=ModelFamily.RIDGE
        )


def test_trusted_implementation_override_is_namespaced_and_deterministic():
    def build(override):
        return ControlledAutoMLTrainer(
            development_data_provider=None,
            model_storage=None,
            implementation_override_sha256=override,
        ).implementation_sha256

    previous = "b" * 64
    assert build(previous) != previous
    assert build(previous) == build(previous)
    assert len({build(previous), build("a" * 64), build(None)}) == 3


@pytest.mark.parametrize("family", [ModelFamily.RIDGE, ModelFamily.RANDOM_FOREST])
def test_categorical_imputation_preserves_missing_identity(family):
    contract = _contract(**{LINE: _nullable(MissingValuePolicy.IMPUTE)})
    train = pd.DataFrame({MASS: [10] * 4, LINE: ["b", "b", "a", None]})
    prep = _fit(train, family, contract)
    matrix = prep.transform(pd.DataFrame({MASS: [10] * 3, LINE: [None, "b", "other"]}))
    matrix = matrix.toarray() if isspmatrix_csr(matrix) else matrix
    np.testing.assert_array_equal(matrix[:, 1:], [[0, 1, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])
