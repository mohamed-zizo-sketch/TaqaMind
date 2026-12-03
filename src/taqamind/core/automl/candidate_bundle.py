"""Validation and transformation for candidate bundles from verified model storage."""

from typing import Any, BinaryIO

import numpy as np
import pandas as pd
from scipy.sparse import isspmatrix_csr
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import ElasticNet, Ridge

from taqamind.core.automl.candidate_preprocessing import (
    READABLE_PREPROCESSING_VERSIONS,
    CandidatePreprocessor,
    _ValidatedPredictors,
    predictor_schema,
    preprocessing_identity,
)
from taqamind.core.automl.trainer import CandidateHurdleEstimator, MeasuredHistoricalRateEstimator
from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.candidates import CandidateModelReference
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.storage import ArtifactIntegrity, verify_artifact_integrity
from taqamind.core.interfaces.training import ModelFamily

_ESTIMATORS = {
    ModelFamily.DUMMY_REGRESSOR: DummyRegressor,
    ModelFamily.HISTORICAL_RATE: MeasuredHistoricalRateEstimator,
    ModelFamily.RIDGE: Ridge,
    ModelFamily.ELASTIC_NET: ElasticNet,
    ModelFamily.RANDOM_FOREST: RandomForestRegressor,
    ModelFamily.HIST_GRADIENT_BOOSTING: HistGradientBoostingRegressor,
    ModelFamily.HURDLE_REGRESSION: CandidateHurdleEstimator,
}
_NEW_FIELDS = frozenset(
    {
        "bundle_version",
        "preprocessing_version",
        "preprocessing_profile",
        "output_sources",
        "matrix_format",
        "matrix_dtype",
        "allocation_limit_bytes",
    }
)


def read_verified_model_payload(stream: BinaryIO, *, reference: CandidateModelReference) -> bytes:
    """Read a bounded snapshot for an internally generated, registered model."""
    remaining = reference.size_bytes + 1
    payload = bytes(stream.read(remaining))
    remaining -= len(payload)
    if remaining > 0 and (chunk := stream.read(remaining)):
        # A provider may return short reads. Keep the regular file path copy-free.
        buffer = bytearray(payload)
        while chunk:
            buffer.extend(chunk)
            remaining -= len(chunk)
            chunk = stream.read(remaining) if remaining > 0 else b""
        payload = bytes(buffer)
    verify_artifact_integrity(
        reference=reference,
        integrity=ArtifactIntegrity(
            size_bytes=len(payload), content_sha256=calculate_bytes_sha256(payload)
        ),
    )
    return payload


def validate_candidate_bundle(
    bundle: dict[str, Any],
    *,
    contract: DatasetContract,
    family: ModelFamily,
) -> tuple[CandidatePreprocessor, Any] | None:
    """Validate trusted decoded fitted state without scoring protected data."""
    if not isinstance(bundle, dict) or not {"preprocessor", "estimator"} <= bundle.keys():
        raise DataAccessDeniedError("Model bundle is missing fitted components.")
    preprocessor = bundle["preprocessor"]
    estimator = bundle["estimator"]
    is_new = (
        isinstance(preprocessor, CandidatePreprocessor)
        or isinstance(estimator, (MeasuredHistoricalRateEstimator, CandidateHurdleEstimator))
        or bool(_NEW_FIELDS & bundle.keys())
    )
    if not is_new:
        # Verified legacy domain/custom bundles predate the versioned Core schema.
        return None
    if (
        type(bundle.get("bundle_version")) is not int
        or bundle["bundle_version"] != 1
        or type(preprocessor) is not CandidatePreprocessor
        or type(preprocessor.version) is not int
        or preprocessor.version not in READABLE_PREPROCESSING_VERSIONS
        or type(preprocessor.family) is not ModelFamily
        or preprocessor.family != family
    ):
        raise DataAccessDeniedError("Unsupported or inconsistent model bundle version or family.")

    preprocessor.validate_fitted_schema(contract)
    target_minimum = contract.target.feature.constraints.minimum
    metadata = {
        "preprocessing_version": preprocessor.version,
        "preprocessing_profile": preprocessing_identity()["profiles"][family.value],
        "family": family.value,
        "predictor_names": tuple(contract.predictor_names),
        "target_name": contract.target.feature.name,
        "contract_version": str(contract.version),
        "must_be_non_negative": target_minimum is not None and target_minimum >= 0,
        "feature_names_out": preprocessor.feature_names_out_,
        "output_sources": preprocessor.output_sources,
        "matrix_format": preprocessor.matrix_format,
        "matrix_dtype": preprocessor.matrix_dtype,
        "allocation_limit_bytes": preprocessor.allocation_limit_bytes,
    }
    if (
        any(
            type(bundle.get(key)) is not type(value)
            or (type(value) is tuple and any(type(item) is not str for item in bundle[key]))
            or bundle[key] != value
            for key, value in metadata.items()
        )
        or preprocessor.profile.value != metadata["preprocessing_profile"]
        or preprocessor.source_schema != predictor_schema(contract)
        or type(preprocessor.allocation_limit_bytes) is not int
        or preprocessor.allocation_limit_bytes <= 0
    ):
        raise DataAccessDeniedError(
            "Model bundle preprocessing metadata does not match the contract."
        )

    if family == ModelFamily.XGBOOST:
        from xgboost import XGBRegressor

        expected_estimator = XGBRegressor
    else:
        expected_estimator = _ESTIMATORS[family]
    width = len(preprocessor.feature_names_out_)
    if type(estimator) is not expected_estimator or (
        family != ModelFamily.DUMMY_REGRESSOR
        and getattr(estimator, "n_features_in_", None) != width
    ):
        raise DataAccessDeniedError(
            "Model estimator does not match its fitted preprocessing schema."
        )

    if family == ModelFamily.HURDLE_REGRESSION:
        estimator.validate_fitted_state(preprocessor.numerical_columns, width)

    return preprocessor, estimator


def predict_validated_bundle(fitted, frame: pd.DataFrame | _ValidatedPredictors) -> np.ndarray:
    """Transform against one previously verified fitted state."""
    preprocessor, estimator = fitted
    width = len(preprocessor.feature_names_out_)
    matrix = (
        preprocessor._transform_validated(frame)
        if isinstance(frame, _ValidatedPredictors)
        else preprocessor.transform(frame)
    )
    is_csr = isspmatrix_csr(matrix)
    if (
        matrix.shape != (len(frame), width)
        or matrix.dtype != np.float64
        or is_csr != (preprocessor.matrix_format == "csr")
        or (not is_csr and not isinstance(matrix, np.ndarray))
    ):
        raise DataAccessDeniedError("Model input matrix violates the fitted preprocessing schema.")
    prediction = np.asarray(estimator.predict(matrix), dtype=float)
    if prediction.shape != (len(frame),) or not np.isfinite(prediction).all():
        raise DataAccessDeniedError("Versioned model predictions must be finite and row-aligned.")
    return prediction


def bundle_prediction(
    bundle: dict[str, Any],
    frame: pd.DataFrame,
    *,
    contract: DatasetContract,
    family: ModelFamily,
) -> np.ndarray:
    """Use the candidate's saved fitted state with the original compatibility path."""
    fitted = validate_candidate_bundle(bundle, contract=contract, family=family)
    if fitted is None:
        return np.asarray(
            bundle["estimator"].predict(bundle["preprocessor"].transform(frame)), dtype=float
        )
    return predict_validated_bundle(fitted, frame)
