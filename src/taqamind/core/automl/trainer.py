"""Core P1.7 ControlledAutoMLTrainer and leak-free TabularPreprocessor."""

from __future__ import annotations

import math
import pickle
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from typing import Any, Self
from uuid import uuid4

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import ElasticNet, LogisticRegression, Ridge

from taqamind.core.automl._metrics import compute_regression_metrics
from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    CandidatePreprocessor,
    PreprocessingError,
    _predictor_snapshot_bytes,
    _validate_predictors,
    _ValidatedPredictors,
    apply_scale,
    candidate_implementation_fingerprint,
    predictor_schema,
    stable_scale,
    valid_fitted_scale,
)
from taqamind.core.automl.data_access import (
    convert_dataframe_by_contract,
    read_partition_dataframe,
)
from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.enums import DataType
from taqamind.core.ingestion.resource_policy import CsvResourcePolicy, resolve_internal_csv_policy
from taqamind.core.interfaces.candidates import (
    CandidateModelReference,
    CandidateResult,
    CandidateStatus,
    TrainingExecutionProvenance,
    TrainingRunResult,
)
from taqamind.core.interfaces.data_access import DevelopmentDataProvider
from taqamind.core.interfaces.evaluation import AcceptancePolicy
from taqamind.core.interfaces.leakage import TrainingAuthorization
from taqamind.core.interfaces.ml import ModelTrainer
from taqamind.core.interfaces.results import ExecutionError, StageTiming
from taqamind.core.interfaces.storage import ModelArtifactStorage
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    DevelopmentSplit,
    ModelFamily,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    calculate_contract_fingerprint,
    calculate_training_configuration_fingerprint,
)
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter


class TabularPreprocessor:
    """Domain-agnostic tabular preprocessor fit strictly on the training partition."""

    def __init__(self, *, contract: DatasetContract) -> None:
        self._predictor_names = tuple(contract.predictor_names)
        self._feature_types = {
            f.name: f.data_type for f in contract.features if f.name in self._predictor_names
        }
        self.numeric_cols_: tuple[str, ...] = ()
        self.categorical_cols_: tuple[str, ...] = ()
        self.numeric_medians_: dict[str, float] = {}
        self.categorical_values_: dict[str, tuple[str, ...]] = {}
        self.feature_names_out_: tuple[str, ...] = ()
        self.fitted_: bool = False

    def fit(self, df: pd.DataFrame) -> Self:
        numeric_cols: list[str] = []
        categorical_cols: list[str] = []
        for col in self._predictor_names:
            dtype = self._feature_types.get(col)
            if dtype in {DataType.INTEGER, DataType.FLOAT, DataType.BOOLEAN}:
                numeric_cols.append(col)
            else:
                categorical_cols.append(col)

        self.numeric_cols_ = tuple(numeric_cols)
        self.categorical_cols_ = tuple(categorical_cols)
        self.numeric_medians_ = {}
        for col in self.numeric_cols_:
            series = (
                pd.to_numeric(df[col], errors="coerce")
                if col in df.columns
                else pd.Series(dtype=float)
            )
            med = float(series.median()) if not series.dropna().empty else 0.0
            self.numeric_medians_[col] = med if np.isfinite(med) else 0.0

        self.categorical_values_ = {}
        out_names: list[str] = list(self.numeric_cols_)
        for col in self.categorical_cols_:
            if col in df.columns:
                vals = sorted({str(v) for v in df[col].fillna("__MISSING__").astype(str).tolist()})
            else:
                vals = ["__MISSING__"]
            self.categorical_values_[col] = tuple(vals)
            for v in vals:
                out_names.append(f"{col}__{v}")

        self.feature_names_out_ = tuple(out_names)
        self.fitted_ = True
        return self

    def transform(self, df: pd.DataFrame) -> np.ndarray:
        if not self.fitted_:
            raise RuntimeError("TabularPreprocessor must be fit before calling transform.")
        n_rows = len(df)
        cols: list[np.ndarray] = []

        for col in self.numeric_cols_:
            if col in df.columns:
                arr = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)
            else:
                arr = np.full(n_rows, self.numeric_medians_[col], dtype=float)
            arr = np.where(np.isfinite(arr), arr, self.numeric_medians_[col])
            cols.append(arr)

        for col in self.categorical_cols_:
            raw = (
                df[col].fillna("__MISSING__").astype(str).tolist()
                if col in df.columns
                else ["__MISSING__"] * n_rows
            )
            raw_arr = np.array(raw, dtype=object)
            for val in self.categorical_values_[col]:
                cols.append((raw_arr == val).astype(float))

        if not cols:
            return np.zeros((n_rows, 0), dtype=float)
        return np.column_stack(cols)


class HistoricalRateEstimator:
    """Baseline estimator predicting target = historical_rate * denominator."""

    def __init__(self, *, denominator_index: int) -> None:
        self._denominator_index = denominator_index
        self.rate_: float = 0.0

    def fit(self, X: np.ndarray, y: np.ndarray) -> Self:
        denom = X[:, self._denominator_index]
        mask = np.isfinite(denom) & (denom > 0)
        if np.any(mask):
            denom_sum = float(np.sum(denom[mask]))
            self.rate_ = float(np.sum(y[mask]) / denom_sum) if denom_sum > 0 else 0.0
        else:
            self.rate_ = 0.0
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        denom = np.maximum(0.0, X[:, self._denominator_index])
        return np.maximum(0.0, self.rate_ * denom)


class HurdleRegressorEstimator:
    """Two-stage zero-inflated hurdle regressor: P(y > 0) * E[y | y > 0]."""

    def __init__(self, *, random_state: int = 42, max_iter: int = 200) -> None:
        self._random_state = random_state
        self._max_iter = max_iter
        self._clf: LogisticRegression | None = None
        self._const_prob: float = 0.0
        self._reg: HistGradientBoostingRegressor | DummyRegressor | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> Self:
        y_pos_mask = y > 0
        n_pos = int(np.sum(y_pos_mask))
        if n_pos == 0:
            self._const_prob = 0.0
            self._clf = None
            self._reg = DummyRegressor(strategy="constant", constant=0.0).fit(X, y)
            return self
        if n_pos == len(y):
            self._const_prob = 1.0
            self._clf = None
        else:
            self._clf = LogisticRegression(
                max_iter=self._max_iter,
                random_state=self._random_state,
            ).fit(X, y_pos_mask.astype(int))
            self._const_prob = float(np.mean(y_pos_mask))

        X_pos = X[y_pos_mask]
        y_pos = y[y_pos_mask]
        if len(y_pos) < 5:
            self._reg = DummyRegressor(strategy="mean").fit(X_pos, y_pos)
        else:
            self._reg = HistGradientBoostingRegressor(
                random_state=self._random_state,
                max_iter=min(100, self._max_iter),
            ).fit(X_pos, y_pos)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self._reg is not None
        if self._clf is None:
            prob = np.full(len(X), self._const_prob, dtype=float)
        else:
            prob = self._clf.predict_proba(X)[:, 1]
        amount = np.maximum(0.0, self._reg.predict(X))
        return np.maximum(0.0, prob * amount)


class _BoundedBundleBuffer(BytesIO):
    """Bound the serialized buffer without materializing a second bytes copy."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit

    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > self.limit:
            raise PreprocessingError("Candidate bundle exceeds the serialization allocation limit.")
        return super().write(data)


class MeasuredHistoricalRateEstimator:
    """Use only measured finite, positive denominators in original contract units."""

    n_features_in_ = 1

    def fit(self, X: np.ndarray, y: np.ndarray) -> Self:
        denominator = X[:, 0]
        if len(denominator) != len(y) or not np.isfinite(y).all():
            raise PreprocessingError("Historical rate requires valid aligned training targets.")
        if np.isinf(denominator).any():
            raise PreprocessingError("Historical rate denominator must be finite when measured.")
        eligible = denominator > 0
        self.eligible_count_ = int(eligible.sum())
        self.missing_denominator_count_ = int(np.isnan(denominator).sum())
        self.zero_denominator_count_ = int((denominator == 0).sum())
        self.negative_denominator_count_ = int((denominator < 0).sum())
        if not self.eligible_count_:
            raise PreprocessingError("Historical rate has no eligible measured training pairs.")
        try:
            total_target = math.fsum(y[eligible])
            total_denominator = math.fsum(denominator[eligible])
            self.rate_ = total_target / total_denominator
        except OverflowError as exc:
            raise PreprocessingError("Historical rate aggregate exceeds float64 range.") from exc
        if not np.isfinite(self.rate_):
            raise PreprocessingError("Historical rate is not finite.")
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        denominator = X[:, 0]
        if not np.isfinite(denominator).all() or np.any(denominator <= 0):
            raise PreprocessingError(
                "Historical rate prediction requires a measured positive denominator."
            )
        with np.errstate(over="ignore", invalid="ignore"):
            result = self.rate_ * denominator
        if not np.isfinite(result).all():
            raise PreprocessingError("Historical rate prediction is not finite.")
        return result


class CandidateHurdleEstimator(HurdleRegressorEstimator):
    """Scale the probability inputs while keeping the amount model's inputs unscaled."""

    def __init__(self, *, numerical_columns: tuple[int, ...], random_state: int, max_iter: int):
        super().__init__(random_state=random_state, max_iter=max_iter)
        self._numerical_columns = numerical_columns
        self._probability_scales: tuple[tuple[float, float], ...] = ()

    def validate_fitted_state(self, numerical_columns: tuple[int, ...], width: int) -> None:
        mapping = getattr(self, "_numerical_columns", None)
        scales = getattr(self, "_probability_scales", None)
        classifier = getattr(self, "_clf", None)
        amount = getattr(self, "_reg", None)
        probability = getattr(self, "_const_prob", None)
        if (
            type(mapping) is not tuple
            or any(type(index) is not int for index in mapping)
            or mapping != numerical_columns
            or type(scales) is not tuple
            or type(probability) is not float
            or not 0 <= probability <= 1
            or (classifier is None and (scales or probability not in {0.0, 1.0}))
            or (
                classifier is not None
                and (
                    type(classifier) is not LogisticRegression
                    or getattr(classifier, "n_features_in_", None) != width
                    or not 0 < probability < 1
                    or len(scales) != len(mapping)
                    or not all(valid_fitted_scale(scale) for scale in scales)
                )
            )
            or type(amount) not in {DummyRegressor, HistGradientBoostingRegressor}
            or (
                type(amount) is HistGradientBoostingRegressor
                and getattr(amount, "n_features_in_", None) != width
            )
        ):
            raise PreprocessingError("Invalid fitted hurdle probability or amount state.")

    def _probability_input(self, X: np.ndarray) -> np.ndarray:
        scaled = X.copy()
        for index, scale in zip(self._numerical_columns, self._probability_scales, strict=True):
            scaled[:, index] = apply_scale(X[:, index], scale)
        return scaled

    def fit(self, X: np.ndarray, y: np.ndarray) -> Self:
        self.n_features_in_ = X.shape[1]
        positive = y > 0
        n_positive = int(positive.sum())
        self._const_prob = float(positive.mean())
        self._clf = None
        self._probability_scales = ()
        if 0 < n_positive < len(y):
            self._probability_scales = tuple(
                stable_scale(X[:, index]) for index in self._numerical_columns
            )
            self._clf = LogisticRegression(
                max_iter=self._max_iter, random_state=self._random_state
            ).fit(self._probability_input(X), positive.astype(int))
        if not n_positive:
            self._reg = DummyRegressor(strategy="constant", constant=0.0).fit(X, y)
        elif n_positive < 5:
            self._reg = DummyRegressor(strategy="mean").fit(X[positive], y[positive])
        else:
            self._reg = HistGradientBoostingRegressor(
                random_state=self._random_state, max_iter=min(100, self._max_iter)
            ).fit(X[positive], y[positive])
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self._reg is not None
        probability = (
            self._clf.predict_proba(self._probability_input(X))[:, 1]
            if self._clf is not None
            else self._const_prob
        )
        return np.maximum(0.0, probability * np.maximum(0.0, self._reg.predict(X)))


class ControlledAutoMLTrainer(ModelTrainer):
    """Fits only allowlisted model families on approved train/validation partitions."""

    def __init__(
        self,
        *,
        development_data_provider: DevelopmentDataProvider,
        model_storage: ModelArtifactStorage,
        type_converter: ContractTypeConverter | None = None,
        resource_policy: CsvResourcePolicy | None = None,
        implementation_sha256: str | None = None,
        implementation_override_sha256: str | None = None,
    ) -> None:
        self._data_provider = development_data_provider
        self._model_storage = model_storage
        self._converter = type_converter or ContractTypeConverter()
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._implementation_override_sha256 = implementation_override_sha256
        self._implementation_sha256 = candidate_implementation_fingerprint(
            implementation_override_sha256
        )
        if (
            implementation_sha256 is not None
            and implementation_sha256 != self._implementation_sha256
        ):
            raise ValueError(
                "Effective implementation fingerprint does not match the current profile and "
                "override namespace. Supply raw namespaces via implementation_override_sha256."
            )

    @property
    def implementation_sha256(self) -> str:
        """Return the authoritative implementation fingerprint for this trainer."""
        return self._implementation_sha256

    def _build_estimator(
        self,
        *,
        candidate: CandidateConfiguration,
        preprocessor: CandidatePreprocessor,
        random_seed: int,
        xgb_regressor: Any = None,
    ) -> Any:
        params = dict(candidate.parameter_map)
        family = candidate.family

        if family == ModelFamily.DUMMY_REGRESSOR:
            return DummyRegressor(strategy=str(params.get("strategy", "median")))
        if family == ModelFamily.HISTORICAL_RATE:
            return MeasuredHistoricalRateEstimator()
        if family == ModelFamily.RIDGE:
            return Ridge(
                alpha=float(params.get("alpha", 1.0)), random_state=random_seed, solver="lsqr"
            )
        if family == ModelFamily.ELASTIC_NET:
            return ElasticNet(
                alpha=float(params.get("alpha", 0.1)),
                l1_ratio=float(params.get("l1_ratio", 0.5)),
                max_iter=int(params.get("max_iter", 2000)),
                random_state=random_seed,
            )
        if family == ModelFamily.RANDOM_FOREST:
            return RandomForestRegressor(
                n_estimators=int(params.get("n_estimators", 50)),
                max_depth=params.get("max_depth", 8),
                random_state=random_seed,
                n_jobs=1,
            )
        if family == ModelFamily.HIST_GRADIENT_BOOSTING:
            return HistGradientBoostingRegressor(
                max_iter=int(params.get("max_iter", 80)),
                learning_rate=float(params.get("learning_rate", 0.1)),
                max_depth=params.get("max_depth", 6),
                random_state=random_seed,
            )
        if family == ModelFamily.XGBOOST:
            if xgb_regressor is None:
                raise RuntimeError("XGBoost dependency was not resolved.")
            return xgb_regressor(
                n_estimators=int(params.get("n_estimators", 50)),
                max_depth=int(params.get("max_depth", 4)),
                learning_rate=float(params.get("learning_rate", 0.1)),
                random_state=random_seed,
                n_jobs=1,
                verbosity=0,
            )
        if family == ModelFamily.HURDLE_REGRESSION:
            return CandidateHurdleEstimator(
                numerical_columns=preprocessor.numerical_columns,
                random_state=random_seed,
                max_iter=int(params.get("max_iter", 200)),
            )
        raise ValueError(f"Unsupported model family '{family}'.")

    def _fit_candidate(
        self,
        *,
        candidate: CandidateConfiguration,
        contract: DatasetContract,
        configuration: TrainingConfiguration,
        train_inputs: _ValidatedPredictors,
        val_inputs: _ValidatedPredictors,
        y_train: np.ndarray,
        y_val: np.ndarray,
        stream: _BoundedBundleBuffer,
        must_be_non_negative: bool,
        xgb_regressor: Any,
    ) -> tuple:
        """Own all fitted state and matrices until the serialized payload is ready."""
        preprocessor = CandidatePreprocessor._fit_validated(
            train_inputs,
            family=candidate.family,
            contract=contract,
            allocation_limit_bytes=stream.limit,
            validation_rows=len(val_inputs),
        )
        X_train = preprocessor._transform_validated(train_inputs)
        X_val = preprocessor._transform_validated(val_inputs)
        estimator = self._build_estimator(
            candidate=candidate,
            preprocessor=preprocessor,
            random_seed=configuration.random_seed,
            xgb_regressor=xgb_regressor,
        )
        estimator.fit(X_train, y_train)
        y_pred = np.asarray(estimator.predict(X_val), dtype=float)
        if y_pred.shape != y_val.shape or not np.isfinite(y_pred).all():
            raise PreprocessingError("Candidate predictions must be finite and row-aligned.")
        if must_be_non_negative:
            y_pred = np.maximum(0.0, y_pred)
        metrics = compute_regression_metrics(
            y_true=y_val,
            y_pred=y_pred,
            metrics=(configuration.primary_metric, *configuration.secondary_metrics),
        )
        del X_train, X_val, y_pred
        pickle.dump(
            {
                "bundle_version": 1,
                "preprocessing_version": preprocessor.version,
                "preprocessing_profile": preprocessor.profile.value,
                "output_sources": preprocessor.output_sources,
                "matrix_format": preprocessor.matrix_format,
                "matrix_dtype": preprocessor.matrix_dtype,
                "allocation_limit_bytes": preprocessor.allocation_limit_bytes,
                "preprocessor": preprocessor,
                "estimator": estimator,
                "family": candidate.family.value,
                "target_name": contract.target.feature.name,
                "predictor_names": tuple(contract.predictor_names),
                "feature_names_out": preprocessor.feature_names_out_,
                "contract_version": str(contract.version),
                "must_be_non_negative": must_be_non_negative,
            },
            stream,
        )
        return metrics

    def train(
        self,
        *,
        authorization: TrainingAuthorization,
        contract: DatasetContract,
        configuration: TrainingConfiguration,
        policy: AcceptancePolicy,
    ) -> TrainingRunResult:
        _ = policy
        configuration.validate_contract(contract)
        access = self._data_provider.prepare(authorization=authorization, contract=contract)

        with self._data_provider.open_train(access=access) as train_stream:
            train_raw = read_partition_dataframe(
                train_stream, resource_policy=self._resource_policy
            )
        with self._data_provider.open_validation(access=access) as val_stream:
            val_raw = read_partition_dataframe(val_stream, resource_policy=self._resource_policy)

        target_col = contract.target.feature.name
        features = predictor_schema(contract)
        allocation_limit = configuration.budget.max_memory_mb * 1024**2
        CandidatePreprocessor._guard(
            _predictor_snapshot_bytes(len(train_raw) + len(val_raw), len(features)),
            allocation_limit,
        )
        train_inputs = _validate_predictors(train_raw, features, self._converter)
        val_inputs = _validate_predictors(val_raw, features, self._converter)
        train_target = convert_dataframe_by_contract(
            train_raw[[target_col]], contract=contract, converter=self._converter
        )
        val_target = convert_dataframe_by_contract(
            val_raw[[target_col]], contract=contract, converter=self._converter
        )
        y_train = train_target[target_col].to_numpy(dtype=float, na_value=np.nan)
        y_val = val_target[target_col].to_numpy(dtype=float, na_value=np.nan)
        del train_raw, val_raw, train_target, val_target
        target_min = contract.target.feature.constraints.minimum
        must_be_non_negative = target_min is not None and target_min >= 0.0
        if not np.isfinite(y_train).all() or not np.isfinite(y_val).all():
            raise PreprocessingError("Training and validation targets must be finite.")
        context = authorization.development_split.context
        candidate_results: list[CandidateResult] = []

        for candidate in configuration.candidates:
            started_at = datetime.now(UTC)
            xgb_regressor = None
            if candidate.family == ModelFamily.XGBOOST:
                try:
                    from xgboost import XGBRegressor
                except ModuleNotFoundError as exc:
                    if exc.name != "xgboost":
                        raise
                    candidate_results.append(
                        CandidateResult(
                            candidate_id=candidate.candidate_id,
                            status=CandidateStatus.SKIPPED,
                            timing=StageTiming(
                                started_at=started_at, finished_at=datetime.now(UTC)
                            ),
                            skip_reason=f"Missing optional dependency: {exc}",
                        )
                    )
                    continue
                xgb_regressor = XGBRegressor

            with _BoundedBundleBuffer(allocation_limit) as stream:
                try:
                    val_metrics = self._fit_candidate(
                        candidate=candidate,
                        contract=contract,
                        configuration=configuration,
                        train_inputs=train_inputs,
                        val_inputs=val_inputs,
                        y_train=y_train,
                        y_val=y_val,
                        stream=stream,
                        must_be_non_negative=must_be_non_negative,
                        xgb_regressor=xgb_regressor,
                    )
                except (ValueError, ArithmeticError) as exc:
                    candidate_results.append(
                        CandidateResult(
                            candidate_id=candidate.candidate_id,
                            status=CandidateStatus.FAILED,
                            timing=StageTiming(
                                started_at=started_at, finished_at=datetime.now(UTC)
                            ),
                            error=ExecutionError(
                                code="CANDIDATE_TRAINING_FAILED",
                                message=f"{type(exc).__name__}: {exc}",
                            ),
                        )
                    )
                    continue

                size_bytes = stream.tell()
                with stream.getbuffer() as payload:
                    digest = sha256(payload).hexdigest()
                stream.seek(0)
                model_ref = CandidateModelReference(
                    artifact_id=uuid4(),
                    factory_id=context.factory_id,
                    execution_id=context.execution_id,
                    candidate_id=candidate.candidate_id,
                    content_sha256=digest,
                    size_bytes=size_bytes,
                )
                self._model_storage.put(
                    factory_id=context.factory_id, reference=model_ref, stream=stream
                )
            candidate_results.append(
                CandidateResult(
                    candidate_id=candidate.candidate_id,
                    status=CandidateStatus.SUCCEEDED,
                    timing=StageTiming(started_at=started_at, finished_at=datetime.now(UTC)),
                    validation_metrics=val_metrics,
                    evaluated_row_count=len(y_val),
                    model_reference=model_ref,
                )
            )

        return TrainingRunResult(
            configuration=configuration,
            development_split=DevelopmentSplit(
                split_id=access.authorization.development_split.split_id,
                context=context,
                dataset_revision_id=access.train.dataset_revision_id,
                train=access.authorization.development_split.train,
                validation=access.authorization.development_split.validation,
            ),
            results=tuple(candidate_results),
            provenance=TrainingExecutionProvenance(
                execution_id=context.execution_id,
                split_id=access.authorization.development_split.split_id,
                dataset_revision_id=access.train.dataset_revision_id,
                leakage_validation_id=authorization.leakage_validation_id,
                contract_sha256=calculate_contract_fingerprint(contract),
                policy_minimum_improvement_pct=policy.minimum_improvement_pct,
                policy_maximum_test_mae=policy.maximum_test_mae,
                training_configuration_sha256=calculate_training_configuration_fingerprint(
                    configuration, policy
                ),
                implementation_sha256=self._implementation_sha256,
                preprocessing_version=PREPROCESSING_VERSION,
                implementation_override_sha256=self._implementation_override_sha256,
            ),
        )


__all__ = [
    "ControlledAutoMLTrainer",
    "HistoricalRateEstimator",
    "HurdleRegressorEstimator",
    "TabularPreprocessor",
]
