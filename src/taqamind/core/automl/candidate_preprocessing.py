"""Versioned, contract-aware preprocessing for Shared Core candidate bundles."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.enums import DataType, MissingValuePolicy
from taqamind.core.contracts.feature import FeatureContract
from taqamind.core.interfaces.training import ModelFamily
from taqamind.core.interfaces.training_registry import calculate_core_implementation_fingerprint
from taqamind.core.preprocessing.missing_values import normalize_text_missing
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter

PREPROCESSING_VERSION = 2
READABLE_PREPROCESSING_VERSIONS = frozenset({1, PREPROCESSING_VERSION})
NUMERIC = frozenset({DataType.INTEGER, DataType.FLOAT, DataType.BOOLEAN})
CATEGORICAL = frozenset({DataType.STRING, DataType.CATEGORY})


class PreprocessingError(ValueError):
    """A model input or preprocessing budget cannot be satisfied."""


class Profile(StrEnum):
    DUMMY = "dummy"
    RATE = "measured-rate"
    LINEAR = "scaled-csr"
    FOREST = "forest-dense"
    HISTOGRAM = "histogram-dense"
    XGBOOST = "xgboost-dense"
    HURDLE = "hurdle-dense"


_PROFILES = {
    ModelFamily.DUMMY_REGRESSOR: Profile.DUMMY,
    ModelFamily.HISTORICAL_RATE: Profile.RATE,
    ModelFamily.RIDGE: Profile.LINEAR,
    ModelFamily.ELASTIC_NET: Profile.LINEAR,
    ModelFamily.RANDOM_FOREST: Profile.FOREST,
    ModelFamily.HIST_GRADIENT_BOOSTING: Profile.HISTOGRAM,
    ModelFamily.XGBOOST: Profile.XGBOOST,
    ModelFamily.HURDLE_REGRESSION: Profile.HURDLE,
}
_NATIVE_NAN = frozenset({Profile.FOREST, Profile.HISTOGRAM, Profile.XGBOOST, Profile.RATE})


def preprocessing_identity() -> dict[str, object]:
    return {
        "version": PREPROCESSING_VERSION,
        "profiles": {family.value: profile.value for family, profile in _PROFILES.items()},
    }


def candidate_implementation_fingerprint(override: str | None = None) -> str:
    """Bind an optional trusted namespace to current candidate preprocessing semantics."""
    return calculate_core_implementation_fingerprint(
        extra={"preprocessing": preprocessing_identity(), "trusted_override": override}
    )


def current_execution_fingerprint(
    override: str | None = None,
    *,
    xgboost: bool,
    stable_metrics: bool = True,
    metric_protocol: str | None = None,
) -> str:
    """Extend WP05 identity with supervised execution semantics and direct runtime dependencies."""
    from importlib.metadata import PackageNotFoundError, version

    from taqamind.core.interfaces.execution_policy import policy_identity

    versions = {}
    for dependency in ("psutil", "threadpoolctl"):
        try:
            versions[dependency] = version(dependency)
        except PackageNotFoundError:
            versions[dependency] = "not_installed"
    identity = {
        "wp05": candidate_implementation_fingerprint(override),
        "execution_policy": policy_identity(xgboost=xgboost),
        "monitoring_dependencies": versions,
    }
    if stable_metrics:
        from taqamind.core.automl._metrics import METRIC_PROTOCOL

        identity["regression_metrics"] = metric_protocol or METRIC_PROTOCOL
    return calculate_core_implementation_fingerprint(extra=identity)


def predictor_schema(contract: DatasetContract) -> tuple[FeatureContract, ...]:
    return tuple(contract.get_feature(name) for name in contract.predictor_names)


def _predictor_snapshot_bytes(rows: int, fields: int) -> int:
    """Estimate retained nullable typed data and column references for this run."""
    return rows * fields * 24


@dataclass(frozen=True, slots=True)
class _ValidatedPredictors:
    """Run-local owned typed columns; candidate code only reads them or takes numeric copies."""

    schema: tuple[FeatureContract, ...]
    columns: Mapping[str, pd.Series]
    rows: int

    def __len__(self) -> int:
        return self.rows

    def series(self, feature: FeatureContract) -> pd.Series:
        column = self.columns.get(feature.name)
        if column is None:
            return pd.Series(pd.NA, index=pd.RangeIndex(self.rows), dtype="object")
        return column


def _validate_predictors(
    frame: pd.DataFrame,
    features: tuple[FeatureContract, ...],
    converter: ContractTypeConverter | None = None,
) -> _ValidatedPredictors:
    if not frame.columns.is_unique:
        raise PreprocessingError("Model inputs contain duplicate column labels.")
    conv = converter or ContractTypeConverter()
    columns: dict[str, pd.Series] = {}
    for feature in features:
        if feature.name not in frame:
            # FeatureContract prohibits nullable+REJECT. Only nullable optional inputs
            # can be represented downstream as synthetic missing cells.
            if feature.required or not feature.nullable:
                raise PreprocessingError(f"Missing resolved predictor '{feature.name}'.")
            continue
        series = normalize_text_missing(frame[feature.name], data_type=feature.data_type)
        converted = conv.convert(series, data_type=feature.data_type)
        if not converted.is_valid:
            raise PreprocessingError(f"Invalid values in predictor '{feature.name}'.")
        if feature.missing_policy == MissingValuePolicy.REJECT and converted.values.isna().any():
            raise PreprocessingError(f"Missing values rejected for predictor '{feature.name}'.")
        columns[feature.name] = converted.values
    return _ValidatedPredictors(features, MappingProxyType(columns), len(frame))


def _numeric(frame: _ValidatedPredictors, feature: FeatureContract) -> np.ndarray:
    values = frame.series(feature)
    result = values.to_numpy(dtype=np.float64, na_value=np.nan, copy=True)
    if feature.data_type == DataType.INTEGER:
        for exact, model in zip(values, result, strict=True):
            if pd.notna(exact) and int(model) != int(exact):
                raise PreprocessingError(
                    f"Integer predictor '{feature.name}' cannot be represented exactly in float64."
                )
    return result


def _median(values: np.ndarray) -> float:
    observed = np.sort(values[np.isfinite(values)])
    if not observed.size:
        raise PreprocessingError("Cannot impute a feature with no observed training value.")
    mid = observed.size // 2
    if observed.size % 2:
        return float(observed[mid])
    lower, upper = float(observed[mid - 1]), float(observed[mid])
    return (lower + upper) / 2 if lower < 0 < upper else lower + (upper - lower) / 2


def stable_scale(values: np.ndarray) -> tuple[float, float]:
    """Represent scale as two factors to avoid overflow computing variance."""
    if not np.isfinite(values).all():
        raise PreprocessingError("Numeric scaling requires finite training values.")
    if not values.size:
        return 1.0, 1.0
    low, high = values.min(), values.max()
    if low == high:
        return 1.0, 1.0
    if low >= 0 or high <= 0:
        # Same-sign differences cannot overflow and preserve adjacent large values.
        magnitude = float(high - low)
        normalized = (values - low) / magnitude
    else:
        magnitude = float(max(abs(low), abs(high)))
        normalized = values / magnitude
    spread = float(np.std(normalized))
    return (magnitude, spread) if spread > 0 else (1.0, 1.0)


def valid_fitted_scale(scale: object) -> bool:
    return (
        type(scale) is tuple
        and len(scale) == 2
        and all(type(factor) is float and np.isfinite(factor) and factor > 0 for factor in scale)
    )


def apply_scale(values: np.ndarray, scale: tuple[float, float]) -> np.ndarray:
    with np.errstate(over="ignore", invalid="ignore"):
        result = (values / scale[0]) / scale[1]
    if not np.isfinite(result).all():
        raise PreprocessingError("Numeric scaling produced an unsupported value.")
    return result


@dataclass(frozen=True, slots=True)
class FeatureState:
    feature: FeatureContract
    start: int
    categories: tuple[str, ...] = ()
    categorical: bool = False
    imputation: float | str | None = None
    scale: tuple[float, float] = (1.0, 1.0)

    @property
    def width(self) -> int:
        return len(self.categories) + 2 if self.categorical else 1


@dataclass(frozen=True, slots=True)
class CandidatePreprocessor:
    """Fitted candidate state. Missing and unknown occupy dedicated positions."""

    family: ModelFamily
    profile: Profile
    source_schema: tuple[FeatureContract, ...]
    states: tuple[FeatureState, ...]
    feature_names_out_: tuple[str, ...]
    output_sources: tuple[str, ...]
    allocation_limit_bytes: int
    version: int = PREPROCESSING_VERSION

    @property
    def matrix_format(self) -> str:
        return "csr" if self.profile == Profile.LINEAR else "dense"

    @property
    def matrix_dtype(self) -> str:
        return "float64"

    @property
    def numerical_columns(self) -> tuple[int, ...]:
        return tuple(
            state.start
            for state in self.states
            if state.feature.data_type in {DataType.INTEGER, DataType.FLOAT}
        )

    @staticmethod
    def _guard(estimated_bytes: int, limit: int) -> None:
        if estimated_bytes > limit:
            raise PreprocessingError(
                f"Preprocessing allocation estimate {estimated_bytes} bytes exceeds "
                f"the {limit}-byte limit."
            )

    @classmethod
    def fit(
        cls,
        frame: pd.DataFrame,
        *,
        family: ModelFamily,
        contract: DatasetContract,
        allocation_limit_bytes: int,
        validation_rows: int = 0,
    ) -> "CandidatePreprocessor":
        schema = predictor_schema(contract)
        cls._guard(
            (len(frame) + validation_rows) * 96
            + _predictor_snapshot_bytes(len(frame) + validation_rows, len(schema)),
            allocation_limit_bytes,
        )
        return cls._fit_validated(
            _validate_predictors(frame, schema),
            family=family,
            contract=contract,
            allocation_limit_bytes=allocation_limit_bytes,
            validation_rows=validation_rows,
        )

    @classmethod
    def _fit_validated(
        cls,
        frame: _ValidatedPredictors,
        *,
        family: ModelFamily,
        contract: DatasetContract,
        allocation_limit_bytes: int,
        validation_rows: int = 0,
    ) -> "CandidatePreprocessor":
        if len(frame) == 0 or allocation_limit_bytes < 1 or validation_rows < 0:
            raise PreprocessingError("Training rows and a positive allocation limit are required.")
        schema = frame.schema
        profile = _PROFILES[family]
        cls._guard(
            (len(frame) + validation_rows) * 96
            + _predictor_snapshot_bytes(len(frame) + validation_rows, len(schema)),
            allocation_limit_bytes,
        )
        if profile == Profile.DUMMY:
            return cls(family, profile, schema, (), (), (), allocation_limit_bytes)
        features = schema
        if profile == Profile.RATE:
            definition = contract.target.derived_rate
            if definition is None:
                raise PreprocessingError("Historical rate requires a contract denominator.")
            denominator = contract.get_feature(definition.denominator)
            if denominator.data_type not in {DataType.INTEGER, DataType.FLOAT}:
                raise PreprocessingError("Historical rate requires a numeric denominator.")
            features = (denominator,)

        states: list[FeatureState] = []
        names: list[str] = []
        sources: list[str] = []
        vocabulary_bytes = 0
        for feature in features:
            offset = len(names)
            imputation: str | float | None = None
            if feature.data_type in NUMERIC:
                array = _numeric(frame, feature)
                if profile != Profile.RATE and feature.missing_policy == MissingValuePolicy.IMPUTE:
                    imputation = _median(array)
                    array[np.isnan(array)] = imputation
                scale = (1.0, 1.0)
                if profile not in _NATIVE_NAN and not np.isfinite(array).all():
                    raise PreprocessingError(
                        f"Profile '{profile}' requires finite predictor '{feature.name}'."
                    )
                if profile == Profile.LINEAR and feature.data_type != DataType.BOOLEAN:
                    scale = stable_scale(array)
                state = FeatureState(feature, offset, imputation=imputation, scale=scale)
                names.append(f"{feature.name}:numeric")
            elif feature.data_type in CATEGORICAL:
                counts: dict[str, int] = {}
                for value in frame.series(feature):
                    if pd.isna(value):
                        continue
                    if value not in counts:
                        # Count owned keys, dict/index state and diagnostic output IDs.
                        vocabulary_bytes += 256 + 8 * len(value)
                        cls._guard(vocabulary_bytes + len(frame) * 96, allocation_limit_bytes)
                        counts[value] = 0
                    counts[value] += 1
                categories = tuple(sorted(counts))
                if feature.missing_policy == MissingValuePolicy.IMPUTE:
                    if not counts:
                        raise PreprocessingError(
                            f"Cannot impute '{feature.name}' with no observed training category."
                        )
                    imputation = max(categories, key=counts.__getitem__)
                state = FeatureState(
                    feature, offset, categories, categorical=True, imputation=imputation
                )
                names.extend(f"{feature.name}:value:{i}" for i in range(len(categories)))
                names.extend((f"{feature.name}:missing", f"{feature.name}:unknown"))
            else:
                raise PreprocessingError(f"Unsupported predictor type for '{feature.name}'.")
            states.append(state)
            sources.extend([feature.name] * state.width)
        fitted = cls(
            family,
            profile,
            schema,
            tuple(states),
            tuple(names),
            tuple(sources),
            allocation_limit_bytes,
        )
        fitted.check_budget(len(frame), validation_rows)
        return fitted

    def validate_fitted_schema(self, contract: DatasetContract) -> None:
        if (
            type(self.family) is not ModelFamily
            or type(self.profile) is not Profile
            or _PROFILES[self.family] != self.profile
            or type(self.source_schema) is not tuple
            or self.source_schema != predictor_schema(contract)
            or type(self.states) is not tuple
            or any(type(state) is not FeatureState for state in self.states)
        ):
            raise PreprocessingError("Invalid fitted preprocessing profile or source schema.")
        expected_features = self.source_schema
        if self.profile == Profile.DUMMY:
            expected_features = ()
        elif self.profile == Profile.RATE:
            definition = contract.target.derived_rate
            if definition is None:
                raise PreprocessingError("Historical rate requires a contract denominator.")
            denominator = contract.get_feature(definition.denominator)
            if denominator.data_type not in {DataType.INTEGER, DataType.FLOAT}:
                raise PreprocessingError("Invalid fitted historical-rate denominator.")
            expected_features = (denominator,)
        if tuple(state.feature for state in self.states) != expected_features:
            raise PreprocessingError("Fitted preprocessing inputs differ from the declared schema.")

        names: list[str] = []
        sources: list[str] = []
        for state in self.states:
            feature = state.feature
            categorical = feature.data_type in CATEGORICAL
            imputed = (
                self.profile != Profile.RATE and feature.missing_policy == MissingValuePolicy.IMPUTE
            )
            if (
                feature.data_type not in NUMERIC | CATEGORICAL
                or type(state.start) is not int
                or state.start != len(names)
                or state.categorical is not categorical
                or type(state.categories) is not tuple
            ):
                raise PreprocessingError("Invalid fitted preprocessing feature mapping.")
            if (state.imputation is not None) != imputed:
                raise PreprocessingError("Invalid fitted imputation policy.")
            scalable = self.profile == Profile.LINEAR and feature.data_type in {
                DataType.INTEGER,
                DataType.FLOAT,
            }
            if not valid_fitted_scale(state.scale) or (not scalable and state.scale != (1.0, 1.0)):
                raise PreprocessingError("Invalid fitted preprocessing scale.")
            if categorical:
                if any(
                    type(category) is not str or not category.strip()
                    for category in state.categories
                ) or state.categories != tuple(sorted(set(state.categories))):
                    raise PreprocessingError("Invalid fitted category vocabulary.")
                if imputed and (
                    type(state.imputation) is not str or state.imputation not in state.categories
                ):
                    raise PreprocessingError("Invalid fitted categorical imputation.")
                names.extend(f"{feature.name}:value:{i}" for i in range(len(state.categories)))
                names.extend((f"{feature.name}:missing", f"{feature.name}:unknown"))
            else:
                if state.categories or (
                    imputed
                    and (type(state.imputation) is not float or not np.isfinite(state.imputation))
                ):
                    raise PreprocessingError("Invalid fitted numeric preprocessing state.")
                names.append(f"{feature.name}:numeric")
            sources.extend([feature.name] * state.width)
        if tuple(names) != self.feature_names_out_ or tuple(sources) != self.output_sources:
            raise PreprocessingError("Fitted preprocessing output schema is inconsistent.")

    @property
    def _csr_row_stride(self) -> int:
        return len(self.states) + sum(
            state.categorical and state.imputation is not None for state in self.states
        )

    def estimate_bytes(self, rows: int) -> int:
        width = len(self.feature_names_out_)
        if self.profile == Profile.DUMMY:
            return 96 * rows + _predictor_snapshot_bytes(rows, len(self.source_schema))
        metadata_bytes = sum(
            256 + sum(256 + 8 * len(category) for category in state.categories)
            for state in self.states
        )
        if self.matrix_format == "csr":
            matrix_bytes = rows * self._csr_row_stride * 16 + (rows + 1) * 8
        else:
            matrix_bytes = rows * width * 8
        # Include allocations for conversion, output copies, estimator handoffs and packing.
        return (
            2 * metadata_bytes
            + 3 * matrix_bytes
            + 96 * rows
            + _predictor_snapshot_bytes(rows, len(self.source_schema))
        )

    def check_budget(self, rows: int, additional_rows: int = 0) -> None:
        self._guard(self.estimate_bytes(rows + additional_rows), self.allocation_limit_bytes)

    def _column(self, frame: _ValidatedPredictors, state: FeatureState) -> np.ndarray:
        if not state.categorical:
            values = _numeric(frame, state.feature)
            if state.imputation is not None:
                values[np.isnan(values)] = state.imputation
            if self.profile not in _NATIVE_NAN and not np.isfinite(values).all():
                raise PreprocessingError(
                    f"Profile '{self.profile}' requires finite numeric inputs."
                )
            if self.profile in {Profile.FOREST, Profile.XGBOOST}:
                if np.any(np.abs(values) > np.finfo(np.float32).max):
                    raise PreprocessingError("Numeric predictor exceeds estimator float32 range.")
            return apply_scale(values, state.scale) if self.profile == Profile.LINEAR else values

        category_to_idx = {value: i for i, value in enumerate(state.categories)}
        missing_idx = len(state.categories)
        unknown_idx = missing_idx + 1
        return np.fromiter(
            (
                missing_idx if pd.isna(value) else category_to_idx.get(value, unknown_idx)
                for value in frame.series(state.feature)
            ),
            dtype=np.int64,
            count=len(frame),
        )

    def transform(self, frame: pd.DataFrame) -> np.ndarray | csr_matrix:
        self.check_budget(len(frame))
        return self._transform_validated(_validate_predictors(frame, self.source_schema))

    def _transform_validated(self, frame: _ValidatedPredictors) -> np.ndarray | csr_matrix:
        self.check_budget(len(frame))
        if frame.schema != self.source_schema:
            raise PreprocessingError("Validated predictors do not match the fitted schema.")
        rows, width = len(frame), len(self.feature_names_out_)
        if self.matrix_format == "csr":
            stride = self._csr_row_stride
            values = np.empty(rows * stride, dtype=np.float64)
            indices = np.empty(rows * stride, dtype=np.int64)
            slot = 0
            for state in self.states:
                column = self._column(frame, state)
                indices[slot::stride] = state.start + column if state.categorical else state.start
                values[slot::stride] = 1.0 if state.categorical else column
                slot += 1
                if state.categorical and state.imputation is not None:
                    # The fitted mode is active alongside the separate missing indicator.
                    indices[slot::stride] = state.start + state.categories.index(state.imputation)
                    values[slot::stride] = column == len(state.categories)
                    slot += 1
            indptr = np.arange(rows + 1, dtype=np.int64) * stride
            matrix = csr_matrix((values, indices, indptr), shape=(rows, width))
            if stride != len(self.states):
                matrix.sum_duplicates()
            return matrix
        result = np.zeros((rows, width), dtype=np.float64)
        row_ids = np.arange(rows)
        for state in self.states:
            column = self._column(frame, state)
            if state.categorical:
                result[row_ids, state.start + column] = 1.0
                if state.imputation is not None:
                    missing = column == len(state.categories)
                    mode_column = state.start + state.categories.index(state.imputation)
                    result[row_ids[missing], mode_column] = 1.0
            else:
                result[:, state.start] = column
        return result
