"""Core P1.7 ControlledAutoMLTrainer and leak-free TabularPreprocessor."""

from __future__ import annotations

import math
import pickle
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import TYPE_CHECKING, Any, Self
from uuid import uuid4

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from sklearn.dummy import DummyRegressor
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import LogisticRegression

from taqamind.core.automl._metrics import METRIC_PROTOCOL, compute_regression_metrics
from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    CandidatePreprocessor,
    PreprocessingError,
    _predictor_snapshot_bytes,
    _validate_predictors,
    _ValidatedPredictors,
    apply_scale,
    current_execution_fingerprint,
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
    RunExecutionEvidence,
    TrainingExecutionProvenance,
    TrainingRunResult,
)
from taqamind.core.interfaces.data_access import DevelopmentDataProvider
from taqamind.core.interfaces.evaluation import AcceptancePolicy
from taqamind.core.interfaces.execution_policy import (
    CLEANUP_RESERVE_SECONDS,
    POLICY_VERSION,
    SAMPLE_SECONDS,
    EffectiveCandidate,
    execution_plan,
    resolve_candidate,
    xgboost_available,
)
from taqamind.core.interfaces.leakage import TrainingAuthorization
from taqamind.core.interfaces.ml import ModelTrainer
from taqamind.core.interfaces.storage import ModelArtifactStorage
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    ModelFamily,
    RegressionMetric,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    calculate_contract_fingerprint,
    calculate_current_configuration_fingerprint,
    canonical_record_fingerprint,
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
        from sklearn.dummy import DummyRegressor
        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.linear_model import LogisticRegression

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
        from sklearn.dummy import DummyRegressor
        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.linear_model import LogisticRegression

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
        from sklearn.dummy import DummyRegressor
        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.linear_model import LogisticRegression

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


class _PreparationDeadline(TimeoutError):
    """A cooperative preparation stage used up the admitted window."""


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
        self._xgboost_available = xgboost_available()
        self._implementation_sha256 = current_execution_fingerprint(
            implementation_override_sha256, xgboost=self._xgboost_available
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

    @staticmethod
    def _build_estimator(
        *,
        candidate: EffectiveCandidate | CandidateConfiguration,
        preprocessor: CandidatePreprocessor,
        random_seed: int,
        xgb_regressor: Any = None,
    ) -> Any:
        if isinstance(candidate, CandidateConfiguration):
            candidate = resolve_candidate(candidate)
        params = dict(candidate.parameters)
        family = candidate.requested.family

        if family == ModelFamily.DUMMY_REGRESSOR:
            from sklearn.dummy import DummyRegressor

            return DummyRegressor(strategy=params["strategy"])
        if family == ModelFamily.HISTORICAL_RATE:
            return MeasuredHistoricalRateEstimator()
        if family == ModelFamily.RIDGE:
            from sklearn.linear_model import Ridge

            return Ridge(alpha=params["alpha"], random_state=random_seed, solver="lsqr")
        if family == ModelFamily.ELASTIC_NET:
            from sklearn.linear_model import ElasticNet

            return ElasticNet(
                alpha=params["alpha"],
                l1_ratio=params["l1_ratio"],
                max_iter=params["max_iter"],
                random_state=random_seed,
            )
        if family == ModelFamily.RANDOM_FOREST:
            from sklearn.ensemble import RandomForestRegressor

            return RandomForestRegressor(
                n_estimators=params["n_estimators"],
                max_depth=params["max_depth"],
                min_samples_leaf=params["min_samples_leaf"],
                random_state=random_seed,
                n_jobs=1,
            )
        if family == ModelFamily.HIST_GRADIENT_BOOSTING:
            from sklearn.ensemble import HistGradientBoostingRegressor

            return HistGradientBoostingRegressor(
                max_iter=params["max_iter"],
                learning_rate=params["learning_rate"],
                max_depth=params["max_depth"],
                random_state=random_seed,
            )
        if family == ModelFamily.XGBOOST:
            if xgb_regressor is None:
                raise RuntimeError("XGBoost dependency was not resolved.")
            return xgb_regressor(
                n_estimators=params["n_estimators"],
                max_depth=params["max_depth"],
                learning_rate=params["learning_rate"],
                random_state=random_seed,
                n_jobs=1,
                verbosity=0,
            )
        if family == ModelFamily.HURDLE_REGRESSION:
            return CandidateHurdleEstimator(
                numerical_columns=preprocessor.numerical_columns,
                random_state=random_seed,
                max_iter=params["max_iter"],
            )
        raise ValueError(f"Unsupported model family '{family}'.")

    @classmethod
    def _fit_candidate(
        cls,
        *,
        candidate: EffectiveCandidate | CandidateConfiguration,
        contract: DatasetContract,
        random_seed: int,
        metrics: tuple[RegressionMetric, ...],
        train_inputs: _ValidatedPredictors,
        val_inputs: _ValidatedPredictors,
        y_train: np.ndarray,
        y_val: np.ndarray,
        stream: _BoundedBundleBuffer,
        xgb_regressor: Any,
        phases: dict[str, float],
    ) -> tuple:
        """Own all fitted state and matrices until the serialized payload is ready."""
        family = candidate.requested.family
        then = monotonic()
        preprocessor = CandidatePreprocessor._fit_validated(
            train_inputs,
            family=family,
            contract=contract,
            allocation_limit_bytes=stream.limit,
            validation_rows=len(val_inputs),
        )
        X_train = preprocessor._transform_validated(train_inputs)
        X_val = preprocessor._transform_validated(val_inputs)
        phases["preprocess"] = monotonic() - then
        then = monotonic()
        estimator = cls._build_estimator(
            candidate=candidate,
            preprocessor=preprocessor,
            random_seed=random_seed,
            xgb_regressor=xgb_regressor,
        )
        estimator.fit(X_train, y_train)
        phases["fit"] = monotonic() - then
        then = monotonic()
        y_pred = np.asarray(estimator.predict(X_val), dtype=float)
        if y_pred.shape != y_val.shape or not np.isfinite(y_pred).all():
            raise PreprocessingError("Candidate predictions must be finite and row-aligned.")
        target_min = contract.target.feature.constraints.minimum
        must_be_non_negative = target_min is not None and target_min >= 0.0
        if must_be_non_negative:
            y_pred = np.maximum(0.0, y_pred)
        validation_metrics = compute_regression_metrics(
            y_true=y_val,
            y_pred=y_pred,
            metrics=metrics,
        )
        phases["validation"] = monotonic() - then
        del X_train, X_val, y_pred
        then = monotonic()
        preprocessor.validate_fitted_schema(contract)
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
                "family": family.value,
                "target_name": contract.target.feature.name,
                "predictor_names": tuple(contract.predictor_names),
                "feature_names_out": preprocessor.feature_names_out_,
                "contract_version": str(contract.version),
                "must_be_non_negative": must_be_non_negative,
            },
            stream,
        )
        phases["serialize"] = monotonic() - then
        return validation_metrics

    def configuration_fingerprint(
        self,
        configuration: TrainingConfiguration,
        policy: AcceptancePolicy,
    ) -> str:
        """Return the fingerprint for a current Core execution or reuse lookup."""
        return calculate_current_configuration_fingerprint(
            configuration,
            policy,
            xgboost=self._xgboost_available,
        )

    def _stage_authorized_inputs(self, access, contract, workspace, limit, deadline, phases):
        from taqamind.core.automl._candidate_transport import TransportDeadline, stage_partition

        def check_time():
            if monotonic() >= deadline:
                raise _PreparationDeadline

        check_time()
        then = monotonic()
        with self._data_provider.open_train(access=access) as stream:
            train_raw = read_partition_dataframe(stream, resource_policy=self._resource_policy)
        check_time()
        with self._data_provider.open_validation(access=access) as stream:
            val_raw = read_partition_dataframe(stream, resource_policy=self._resource_policy)
        check_time()
        phases["partition_read"] = monotonic() - then

        target_col = contract.target.feature.name
        features = predictor_schema(contract)
        then = monotonic()
        CandidatePreprocessor._guard(
            _predictor_snapshot_bytes(len(train_raw) + len(val_raw), len(features)),
            limit,
        )
        partitions = []
        for raw, role in ((train_raw, "train"), (val_raw, "validation")):
            check_time()
            predictors = _validate_predictors(raw, features, self._converter)
            target = convert_dataframe_by_contract(
                raw[[target_col]], contract=contract, converter=self._converter
            )
            values = target[target_col].to_numpy(dtype=float, na_value=np.nan)
            if not np.isfinite(values).all():
                raise PreprocessingError("Training and validation targets must be finite.")
            partitions.append((role, predictors, values))
        del train_raw, val_raw
        check_time()
        phases["snapshot"] = monotonic() - then
        then = monotonic()
        result = {}
        remaining = limit
        for role, predictors, values in partitions:
            try:
                descriptor = stage_partition(
                    workspace / f"{role}.jsonl",
                    predictors,
                    values,
                    byte_limit=remaining,
                    deadline=deadline,
                    partition=role,
                )
            except TransportDeadline as exc:
                raise _PreparationDeadline from exc
            result[role] = descriptor
            result[f"{role}_rows"] = len(predictors)
            remaining -= descriptor[0]
        phases["transport_stage"] = monotonic() - then
        return result, limit - remaining

    def train(
        self,
        *,
        authorization: TrainingAuthorization,
        contract: DatasetContract,
        configuration: TrainingConfiguration,
        policy: AcceptancePolicy,
        preparation_semantic_sha256: str | None = None,
    ) -> TrainingRunResult:
        started = monotonic()
        from taqamind.core.automl._candidate_execution import execute_trial
        from taqamind.core.automl._candidate_supervisor import require_monitoring

        run_deadline = started + configuration.budget.max_training_seconds
        execution_deadline = run_deadline - CLEANUP_RESERVE_SECONDS
        configuration.validate_contract(contract)
        plan = execution_plan(configuration)
        require_monitoring()
        config_hash = self.configuration_fingerprint(configuration, policy)
        contract_hash = calculate_contract_fingerprint(contract)
        if monotonic() >= execution_deadline:
            raise TimeoutError("Training budget exhausted before authorization")
        phases = {"preflight": monotonic() - started}
        then = monotonic()
        access = self._data_provider.prepare(authorization=authorization, contract=contract)
        phases["authorization"] = monotonic() - then
        development_split = access.authorization.development_split
        context = development_split.context
        limit = configuration.budget.max_memory_mb * 1024**2
        results = {}
        staged_bytes = 0
        try:
            with TemporaryDirectory(prefix="taqamind-wp06-") as directory:
                workspace = Path(directory)
                request = {
                    "run": str(uuid4()),
                    "limit": limit,
                    "seed": configuration.random_seed,
                    "metrics": [
                        configuration.primary_metric.value,
                        *(metric.value for metric in configuration.secondary_metrics),
                    ],
                    "validation_rows": development_split.validation.row_count,
                    "contract": contract.model_dump_json(),
                }
                try:
                    staged, staged_bytes = self._stage_authorized_inputs(
                        access,
                        contract,
                        workspace,
                        limit,
                        execution_deadline,
                        phases,
                    )
                except _PreparationDeadline:
                    execution_deadline = min(execution_deadline, monotonic())
                else:
                    request.update(staged)
                for position, planned in enumerate(plan):
                    result = execute_trial(
                        planned,
                        position,
                        workspace=workspace,
                        request=request,
                        context=context,
                        execution_deadline=execution_deadline,
                        run_deadline=run_deadline,
                        xgboost=self._xgboost_available,
                        model_storage=self._model_storage,
                    )
                    results[result.candidate_id] = result
                cleaning = monotonic()
            phases["workspace_cleanup"] = monotonic() - cleaning
            return TrainingRunResult(
                configuration=configuration,
                development_split=development_split,
                results=tuple(
                    results[candidate.candidate_id] for candidate in configuration.candidates
                ),
                execution=RunExecutionEvidence(
                    xgboost_available=self._xgboost_available,
                    threshold_bytes=limit,
                    sample_seconds=SAMPLE_SECONDS,
                    elapsed_seconds=monotonic() - started,
                    phases=phases,
                    staged_bytes=staged_bytes,
                ),
                provenance=TrainingExecutionProvenance(
                    execution_id=context.execution_id,
                    split_id=development_split.split_id,
                    dataset_revision_id=development_split.dataset_revision_id,
                    leakage_validation_id=authorization.leakage_validation_id,
                    contract_sha256=contract_hash,
                    acceptance_policy_sha256=canonical_record_fingerprint(policy),
                    metric_protocol=METRIC_PROTOCOL,
                    policy_minimum_improvement_pct=policy.minimum_improvement_pct,
                    policy_maximum_test_mae=policy.maximum_test_mae,
                    training_configuration_sha256=config_hash,
                    implementation_sha256=self._implementation_sha256,
                    preprocessing_version=PREPROCESSING_VERSION,
                    implementation_override_sha256=self._implementation_override_sha256,
                    execution_policy_version=POLICY_VERSION,
                    preparation_semantic_sha256=preparation_semantic_sha256,
                ),
            )
        except BaseException as exc:
            # A previous put can have completed before an infrastructure or run-level fault.
            # Keep bounded ownership evidence and never delete an authoritative object here.
            unpublished = [
                str(reference.artifact_id)
                for result in results.values()
                if (reference := result.model_reference or result.execution.unreferenced_artifact)
            ]
            if unpublished:
                exc.add_note(
                    f"Run {context.execution_id}: unpublished artifact IDs {unpublished[:32]}"
                )
            raise


__all__ = [
    "ControlledAutoMLTrainer",
    "HistoricalRateEstimator",
    "HurdleRegressorEstimator",
    "TabularPreprocessor",
]
