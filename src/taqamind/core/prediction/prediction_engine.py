"""Core P1.8 LocalActiveModelProvider and CorePredictionEngine (zero-retraining)."""

from __future__ import annotations

import inspect
import pickle
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import BinaryIO

import numpy as np
import pandas as pd

from taqamind.core.automl.candidate_bundle import (
    bundle_prediction,
    read_verified_model_payload,
    validate_candidate_bundle,
)
from taqamind.core.automl.data_access import convert_dataframe_by_contract
from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.ingestion.resource_policy import CsvResourcePolicy, resolve_internal_csv_policy
from taqamind.core.ingestion.safe_csv import SafeCsvError, SafeCsvReader
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.data_access import (
    ActiveModelProvider,
    DataAccessDeniedError,
    validate_active_model_access,
)
from taqamind.core.interfaces.dataset import DatasetArtifact, DatasetState
from taqamind.core.interfaces.dataset_registry import (
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.lineage import (
    PredictionIdentityStatus,
    PredictionObservation,
    RecordScope,
)
from taqamind.core.interfaces.ml import PredictionEngine, validate_prediction_request
from taqamind.core.interfaces.model_registry import (
    ModelRegistry,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
)
from taqamind.core.interfaces.prediction import (
    DerivedRatePrediction,
    PredictionBatchResult,
    PredictionModelIdentity,
    PredictionStatus,
    RecordPrediction,
)
from taqamind.core.interfaces.results import StageTiming
from taqamind.core.interfaces.storage import DatasetArtifactStorage, ModelArtifactStorage
from taqamind.core.lineage.membership_builder import RecordMembershipBuilder
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter

_WARNING_IDENTITY_STATUSES = frozenset(
    {
        PredictionIdentityStatus.UNVERIFIED,
        PredictionIdentityStatus.AMBIGUOUS,
        PredictionIdentityStatus.MIGRATION_REQUIRED,
    }
)


class LocalActiveModelProvider(ActiveModelProvider):
    """Read-only active model provider verifying scope, status, and SHA-256 integrity."""

    def __init__(
        self,
        *,
        model_registry: ModelRegistry,
        model_storage: ModelArtifactStorage,
    ) -> None:
        self._model_registry = model_registry
        self._model_storage = model_storage

    def get_active(self, *, scope: ModelScope) -> ModelRegistryEntry | None:
        return self._model_registry.get_active(scope=scope)

    @contextmanager
    def open_bundle(
        self,
        *,
        context: PipelineContext,
        entry: ModelRegistryEntry,
        contract: DatasetContract,
    ) -> Iterator[BinaryIO]:
        validate_active_model_access(context=context, entry=entry, contract=contract)
        with self._model_storage.open_verified(
            factory_id=context.factory_id,
            reference=entry.version.artifact,
        ) as stream:
            yield stream


class CorePredictionEngine(PredictionEngine):
    """Generates batch predictions strictly from an existing active model without fitting."""

    def __init__(
        self,
        *,
        active_model_provider: ActiveModelProvider,
        dataset_storage: DatasetArtifactStorage,
        lineage_registry: RecordLineageRegistry,
        dataset_registry: DatasetRegistry | None = None,
        csv_reader: SafeCsvReader | None = None,
        resource_policy: CsvResourcePolicy | None = None,
        type_converter: ContractTypeConverter | None = None,
        identity_namespace: str = "production_record",
        identity_version: str = "1.0.0",
        membership_builder: RecordMembershipBuilder | None = None,
    ) -> None:
        self._provider = active_model_provider
        self._dataset_storage = dataset_storage
        self._lineage_registry = lineage_registry
        effective_dataset_registry = (
            dataset_registry
            if dataset_registry is not None
            else getattr(lineage_registry, "_dataset_registry", None)
        )
        if effective_dataset_registry is None and membership_builder is not None:
            effective_dataset_registry = getattr(membership_builder, "_dataset_registry", None)
        if effective_dataset_registry is None:
            raise ValueError(
                "DATASET_REGISTRY_REQUIRED: CorePredictionEngine requires an authoritative "
                "dataset_registry for dataset revision provenance verification."
            )
        if membership_builder is not None:
            if getattr(membership_builder, "_dataset_registry", None) is None:
                raise ValueError(
                    "DATASET_REGISTRY_REQUIRED: Provided membership_builder must be configured "
                    "with an authoritative dataset_registry."
                )
            if getattr(membership_builder, "_storage", None) is not dataset_storage:
                raise ValueError(
                    "PREDICTION_ENGINE_STORAGE_MISMATCH: Provided membership_builder must share "
                    "dataset_storage with CorePredictionEngine."
                )
            if getattr(membership_builder, "_lineage", None) is not lineage_registry:
                raise ValueError(
                    "PREDICTION_ENGINE_LINEAGE_MISMATCH: Provided membership_builder must share "
                    "lineage_registry with CorePredictionEngine."
                )

        register_obs_fn = getattr(lineage_registry, "register_prediction_observations", None)
        get_obs_fn = getattr(lineage_registry, "get_prediction_observations", None)
        if (
            register_obs_fn is None
            or get_obs_fn is None
            or "verified_registration" not in inspect.signature(register_obs_fn).parameters
        ):
            raise ValueError(
                "UNSUPPORTED_OBSERVATION_REGISTRY: CorePredictionEngine requires a lineage "
                "registry supporting verified prediction observation persistence and retrieval."
            )

        self._dataset_registry: DatasetRegistry = effective_dataset_registry
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._csv_reader = (csv_reader or SafeCsvReader()).bounded_by(self._resource_policy)
        self._converter = type_converter or ContractTypeConverter()
        self._identity_namespace = identity_namespace
        self._identity_version = identity_version
        self._membership_builder = membership_builder or RecordMembershipBuilder(
            self._dataset_storage,
            self._lineage_registry,
            dataset_registry=self._dataset_registry,
            identity_namespace=self._identity_namespace,
            identity_version=self._identity_version,
            resource_policy=self._resource_policy,
        )

    @staticmethod
    def _index_observations_by_row_position(
        observations: tuple[PredictionObservation, ...],
        expected_row_count: int,
    ) -> dict[int, PredictionObservation]:
        """Build an O(N) physical row_position lookup and validate complete 0..N-1 coverage."""
        obs_by_pos: dict[int, PredictionObservation] = {}
        for obs in observations:
            pos = obs.row_position
            if pos in obs_by_pos:
                raise DataAccessDeniedError(f"Duplicate prediction observation row_position {pos}.")
            if pos < 0 or pos >= expected_row_count:
                raise DataAccessDeniedError(
                    f"Prediction observation row_position {pos} is out of range for "
                    f"{expected_row_count} input row(s)."
                )
            obs_by_pos[pos] = obs
        if len(obs_by_pos) != expected_row_count:
            missing = sorted(set(range(expected_row_count)) - set(obs_by_pos))
            raise DataAccessDeniedError(
                "Prediction observations do not cover all input rows; "
                f"missing positions={missing[:20]}."
            )
        return obs_by_pos

    def predict(
        self,
        *,
        context: PipelineContext,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        model: PredictionModelIdentity,
        preparation_semantic_sha256: str | None = None,
    ) -> PredictionBatchResult:
        started_at = datetime.now(UTC)
        validate_prediction_request(
            context=context,
            artifact=artifact,
            contract=contract,
            model=model,
        )

        if self._dataset_registry is None:
            raise DataAccessDeniedError(
                "DATASET_REGISTRY_REQUIRED: CorePredictionEngine requires an authoritative "
                "dataset_registry."
            )
        try:
            registered = self._dataset_registry.get(
                factory_id=context.factory_id,
                dataset_revision_id=artifact.metadata.revision_id,
            )
        except RegistryError as exc:
            raise DataAccessDeniedError(
                f"Prediction dataset revision provenance check failed: {exc}"
            ) from exc
        if registered.reference != artifact.reference:
            raise DataAccessDeniedError(
                "Prediction artifact reference does not match registered dataset revision."
            )
        if registered != artifact:
            raise DataAccessDeniedError(
                "Prediction artifact does not match registered dataset revision."
            )
        try:
            registered.metadata.validate_scope(context)
        except ValueError as exc:
            raise DataAccessDeniedError(
                f"Registered prediction dataset revision failed scope validation: {exc}"
            ) from exc

        scope = ModelScope.from_identity(model)
        active = self._provider.get_active(scope=scope)
        if active is None:
            raise DataAccessDeniedError("No active model is registered for this scope.")
        if active.status != ModelStatus.ACTIVE:
            raise DataAccessDeniedError("Resolved model entry does not hold ACTIVE status.")
        if active.version.model_version_id != model.model_version_id:
            raise DataAccessDeniedError(
                "Requested model version is not the currently active model."
            )

        validate_active_model_access(context=context, entry=active, contract=contract)

        model_prep_sha = active.version.preparation_semantic_sha256
        artifact_trans = registered.metadata.transformation
        artifact_prep_sha = (
            artifact_trans.preparation_semantic_sha256 if artifact_trans is not None else None
        )
        if model_prep_sha is not None:
            if preparation_semantic_sha256 is None:
                raise DataAccessDeniedError(
                    "PREDICTION_PREPARATION_REQUIRED: Active model requires verified "
                    "preparation semantic identity."
                )
            if preparation_semantic_sha256 != model_prep_sha:
                raise DataAccessDeniedError(
                    "PREDICTION_PREPARATION_INCOMPATIBLE: Current preparation semantics "
                    "do not match the active model's training preparation identity."
                )
            if registered.metadata.state != DatasetState.ENGINEERED or artifact_trans is None:
                raise DataAccessDeniedError(
                    "PREDICTION_ARTIFACT_STATE_INVALID: Prediction against a C0-governed "
                    "model requires an authoritative ENGINEERED dataset revision."
                )
            if artifact_prep_sha is None:
                raise DataAccessDeniedError(
                    "HISTORICAL_PREPARATION_UNVERIFIED: Prediction artifact lacks verified "
                    "preparation semantic identity."
                )
            if artifact_prep_sha != model_prep_sha:
                raise DataAccessDeniedError(
                    "PREDICTION_PREPARATION_INCOMPATIBLE: Registered prediction artifact "
                    "preparation provenance does not match the active model."
                )
            if artifact_trans.execution_id != context.execution_id:
                raise DataAccessDeniedError(
                    "PREDICTION_EXECUTION_MISMATCH: Registered prediction artifact execution "
                    "identity does not match the prediction context."
                )
            try:
                raw_root = self._dataset_registry.get(
                    factory_id=context.factory_id,
                    dataset_revision_id=registered.metadata.root_revision_id,
                )
            except RegistryError as exc:
                raise DataAccessDeniedError(
                    f"Prediction raw root revision provenance check failed: {exc}"
                ) from exc
            if (
                raw_root.metadata.state != DatasetState.RAW
                or raw_root.metadata.source_file_sha256 != registered.metadata.source_file_sha256
            ):
                raise DataAccessDeniedError(
                    "PREDICTION_RAW_LINEAGE_MISMATCH: Engineered artifact root lineage "
                    "disagrees with registered RAW dataset revision."
                )
            try:
                raw_root.metadata.validate_scope(context)
            except ValueError as exc:
                raise DataAccessDeniedError(
                    f"Prediction raw root revision failed scope validation: {exc}"
                ) from exc
        elif preparation_semantic_sha256 is not None or artifact_prep_sha is not None:
            raise DataAccessDeniedError(
                "HISTORICAL_PREPARATION_UNVERIFIED: Active model lacks verified "
                "preparation semantic identity."
            )

        with self._provider.open_bundle(
            context=context,
            entry=active,
            contract=contract,
        ) as bundle_stream:
            bundle = pickle.loads(
                read_verified_model_payload(bundle_stream, reference=active.version.artifact)
            )

        if not isinstance(bundle, dict):
            raise DataAccessDeniedError("Model bundle payload must be a mapping.")
        validate_candidate_bundle(
            bundle,
            contract=contract,
            family=active.version.candidate.family,
        )

        expected_predictors = active.version.feature_specification.feature_names
        if tuple(bundle.get("predictor_names", ())) != expected_predictors:
            raise DataAccessDeniedError("Model bundle predictor specification mismatch.")

        rec_scope = RecordScope(
            factory_id=context.factory_id,
            domain=context.domain,
            process=context.process,
            dataset_id=context.dataset_id,
            identity_namespace=self._identity_namespace,
            identity_version=self._identity_version,
        )
        try:
            verified_frame = self._membership_builder.load_verified_prediction_frame(
                scope=rec_scope,
                artifact=artifact,
                contract=contract,
                context=context,
                reader=self._csv_reader,
            )
        except SafeCsvError:
            raise
        except (ValueError, RegistryError) as exc:
            raise DataAccessDeniedError(str(exc)) from exc

        get_obs = self._lineage_registry.get_prediction_observations  # type: ignore[attr-defined]
        try:
            cached_batch = get_obs(
                scope=rec_scope,
                dataset_revision_id=artifact.metadata.revision_id,
            )
        except RegistryNotFoundError:
            try:
                obs_batch = self._membership_builder._resolve_prediction_observations_from_frame(
                    verified_frame=verified_frame,
                    context=context,
                    expected_artifact=artifact,
                )
            except (ValueError, RegistryError) as exc:
                raise DataAccessDeniedError(str(exc)) from exc
        except RegistryError as exc:
            raise DataAccessDeniedError(str(exc)) from exc
        else:
            try:
                obs_batch = self._membership_builder._verify_prediction_observations_from_frame(
                    verified_frame=verified_frame,
                    context=context,
                    batch=cached_batch,
                    expected_artifact=artifact,
                )
            except (ValueError, RegistryError) as exc:
                raise DataAccessDeniedError(str(exc)) from exc

        df = convert_dataframe_by_contract(
            verified_frame.to_dataframe(),
            contract=contract,
            converter=self._converter,
        )
        row_count = len(df)
        obs_by_pos = self._index_observations_by_row_position(
            obs_batch.observations,
            expected_row_count=row_count,
        )

        y_pred = bundle_prediction(
            bundle, df, contract=contract, family=active.version.candidate.family
        )
        if y_pred.ndim != 1 or len(y_pred) != row_count:
            raise DataAccessDeniedError(
                f"Estimator output shape {y_pred.shape} does not match expected "
                f"1-D length {row_count}."
            )
        if bundle.get("must_be_non_negative", False):
            y_pred = np.maximum(0.0, y_pred)

        rate_def = contract.target.derived_rate
        denom_values: np.ndarray | None = None
        if rate_def is not None and rate_def.denominator in df.columns:
            denom_values = pd.to_numeric(df[rate_def.denominator], errors="coerce").to_numpy(
                dtype=float
            )
            if len(denom_values) != row_count:
                raise DataAccessDeniedError(
                    "Derived rate denominator length does not match input row count."
                )

        predictions: list[RecordPrediction] = []
        for row_pos in range(row_count):
            obs = obs_by_pos[row_pos]
            val = float(y_pred[row_pos])
            warnings: tuple[str, ...] = ()
            if obs.resolution_status in _WARNING_IDENTITY_STATUSES:
                status_tag = obs.resolution_status.value.upper()
                detail = obs.reason or "Observation identity requires review."
                warnings = (f"OBSERVATION_IDENTITY_{status_tag}: {detail}",)

            if not np.isfinite(val):
                predictions.append(
                    RecordPrediction(
                        record_id=obs.known_record_id,
                        observation_id=obs.observation_id,
                        row_position=row_pos,
                        status=PredictionStatus.REJECTED,
                        warnings=warnings,
                        rejection_reason="NON_FINITE_PREDICTION",
                    )
                )
                continue

            derived_rate: DerivedRatePrediction | None = None
            if rate_def is not None:
                denom_val = (
                    float(denom_values[row_pos]) if denom_values is not None else float("nan")
                )
                if not np.isfinite(denom_val) or denom_val <= 0.0:
                    derived_rate = DerivedRatePrediction(
                        value=None,
                        denominator_value=None if not np.isfinite(denom_val) else denom_val,
                        unit=rate_def.output_unit,
                        undefined_reason="NON_POSITIVE_DENOMINATOR",
                    )
                else:
                    rate_val = (val / denom_val) * rate_def.multiplier
                    if rate_val < 0.0:
                        rate_val = 0.0
                    derived_rate = DerivedRatePrediction(
                        value=float(rate_val),
                        denominator_value=denom_val,
                        unit=rate_def.output_unit,
                    )

            predictions.append(
                RecordPrediction(
                    record_id=obs.known_record_id,
                    observation_id=obs.observation_id,
                    row_position=row_pos,
                    status=PredictionStatus.SUCCEEDED,
                    predicted_value=val,
                    derived_rate=derived_rate,
                    warnings=warnings,
                )
            )

        finished_at = datetime.now(UTC)
        return PredictionBatchResult(
            context=context,
            model=model,
            contract=contract,
            input_artifact=artifact,
            predictions=tuple(predictions),
            timing=StageTiming(started_at=started_at, finished_at=finished_at),
        )


__all__ = ["CorePredictionEngine", "LocalActiveModelProvider"]
