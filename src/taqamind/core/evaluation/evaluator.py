"""Authoritative evaluation of registered fitted models on one protected cohort."""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

import numpy as np
import pandas as pd

from taqamind.core.automl._metrics import METRIC_PROTOCOL, compute_regression_metrics
from taqamind.core.automl.candidate_bundle import (
    predict_validated_bundle,
    validate_candidate_bundle,
)
from taqamind.core.automl.candidate_preprocessing import (
    _predictor_snapshot_bytes,
    _validate_predictors,
    predictor_schema,
)
from taqamind.core.automl.data_access import convert_dataframe_by_contract, read_partition_dataframe
from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.ingestion.resource_policy import CsvResourcePolicy, resolve_internal_csv_policy
from taqamind.core.interfaces.data_access import DataAccessDeniedError, ProtectedTestDataProvider
from taqamind.core.interfaces.dataset_registry import RegistryNotFoundError
from taqamind.core.interfaces.evaluation import (
    ActiveComparisonEvidence,
    EvaluationCoverage,
    EvaluationEvidence,
    FinalEvaluationResult,
    FrozenModelSelection,
    TestMetricResult,
)
from taqamind.core.interfaces.ml import FinalModelEvaluator
from taqamind.core.interfaces.model_registry import (
    ActiveModelSnapshot,
    ModelRegistry,
    ModelScope,
    ModelStatus,
)
from taqamind.core.interfaces.results import StageTiming
from taqamind.core.interfaces.splitting import SplitManifest
from taqamind.core.interfaces.storage import (
    ArtifactIntegrityError,
    ArtifactNotFoundError,
    ArtifactSizeLimitError,
    ModelArtifactStorage,
)
from taqamind.core.interfaces.training_registry import (
    EvaluationRegistry,
    canonical_record_fingerprint,
)
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter


@dataclass(frozen=True, slots=True)
class EvaluationResourcePolicy:
    """Evaluation-specific byte bounds, independent of the training worker RSS policy."""

    artifact_bytes: int = 64 * 1024**2
    retained_artifact_bytes: int = 128 * 1024**2
    matrix_bytes: int = 128 * 1024**2

    def __post_init__(self):
        if any(
            type(value) is not int or value <= 0
            for value in (
                self.artifact_bytes,
                self.retained_artifact_bytes,
                self.matrix_bytes,
            )
        ):
            raise ValueError("Evaluation resource bounds must be positive integers.")


class ProtectedFinalEvaluator(FinalModelEvaluator):
    """Preflight, expose, score and publish one authorized operation."""

    def __init__(
        self,
        *,
        contract: DatasetContract,
        evaluation_registry: EvaluationRegistry,
        test_data_provider: ProtectedTestDataProvider,
        model_storage: ModelArtifactStorage,
        type_converter: ContractTypeConverter | None = None,
        resource_policy: CsvResourcePolicy | None = None,
        evaluation_resources: EvaluationResourcePolicy | None = None,
        model_registry: ModelRegistry | None = None,
    ) -> None:
        self._contract = contract
        self._evaluation_registry = evaluation_registry
        self._test_data_provider = test_data_provider
        self._model_storage = model_storage
        self._converter = type_converter or ContractTypeConverter()
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._resource_bounds = evaluation_resources or EvaluationResourcePolicy()
        self._model_registry = model_registry

    def _load_fitted(self, reference, family, *, rows, preprocessing_version):
        if reference is None:
            raise DataAccessDeniedError("Frozen candidate artifact is unavailable.")
        if reference.size_bytes > self._resource_bounds.artifact_bytes:
            raise ArtifactSizeLimitError("Evaluation artifact exceeds its preflight byte limit.")
        with self._model_storage.open_verified(
            factory_id=reference.factory_id,
            reference=reference,
        ) as stream:
            payload = stream.read(reference.size_bytes + 1)
        if (
            len(payload) != reference.size_bytes
            or sha256(payload).hexdigest() != reference.content_sha256
        ):
            raise ArtifactIntegrityError(
                "Verified fitted bytes changed during evaluation preflight."
            )
        try:
            decoded = pickle.loads(payload)
        except (pickle.UnpicklingError, EOFError) as exc:
            raise ArtifactIntegrityError(
                "Verified artifact is not a readable fitted bundle."
            ) from exc
        fitted = validate_candidate_bundle(decoded, contract=self._contract, family=family)
        if fitted is None or fitted[0].version != preprocessing_version:
            raise DataAccessDeniedError("Model lacks compatible versioned fitted preprocessing.")
        preprocessor = fitted[0]
        preprocessor.check_budget(rows)
        if preprocessor.estimate_bytes(rows) > self._resource_bounds.matrix_bytes:
            raise ArtifactSizeLimitError("Evaluation matrix exceeds its preflight estimate limit.")
        return fitted, decoded["must_be_non_negative"]

    def _score_fitted(self, fitted, reference, snapshot, y, record_ids, metrics):
        state, nonnegative = fitted
        predicted = predict_validated_bundle(state, snapshot)
        if nonnegative:
            predicted = np.maximum(0.0, predicted)
        return TestMetricResult(
            candidate_id=reference.candidate_id,
            model_artifact_id=reference.artifact_id,
            record_ids=record_ids,
            metrics=compute_regression_metrics(y_true=y, y_pred=predicted, metrics=metrics),
        )

    def _active_snapshot(self, scope: ModelScope):
        if self._model_registry is None:
            return None, None
        snapshot_getter = getattr(self._model_registry, "get_active_snapshot", None)
        if callable(snapshot_getter):
            snapshot = snapshot_getter(scope=scope)
            if isinstance(snapshot, ActiveModelSnapshot):
                gen = snapshot.active_generation if snapshot.entry is not None else None
                return snapshot.entry, gen
        return self._model_registry.get_active(scope=scope), None

    def _pin_active(self, operation, scope, required_bytes):
        if self._model_registry is None:
            return None, None, None, "UNKNOWN_PROVENANCE"
        entry, active_generation = self._active_snapshot(scope)
        if entry is None:
            return None, None, None, "NO_ACTIVE_MODEL"
        if entry.status != ModelStatus.ACTIVE or entry.version.scope != scope:
            raise DataAccessDeniedError(
                "The active model registry returned incompatible scope or state."
            )
        version = entry.version
        context = operation.selection.training_run.development_split.context
        identity = version.identity
        spec = version.feature_specification
        target = self._contract.target.feature
        if (
            identity.dataset_id != context.dataset_id
            or identity.task_version != context.task_version
            or identity.target_version != context.target_version
            or spec.target_name != target.name
        ):
            return entry, active_generation, None, "INCOMPATIBLE_TASK_OR_TARGET"
        if (
            version.contract_sha256 != operation.selection.authority.contract_sha256
            or spec.target_unit != target.unit
        ):
            return entry, active_generation, None, "INCOMPATIBLE_CONTRACT_OR_UNITS"
        if not set(spec.feature_names) <= set(self._contract.predictor_names):
            return entry, active_generation, None, "MISSING_INPUTS"
        try:
            previous = self._evaluation_registry.get_authoritative_evaluation(
                factory_id=scope.factory_id,
                evaluation_id=entry.evaluation_id,
            )
        except RegistryNotFoundError:
            return entry, active_generation, None, "UNKNOWN_PROVENANCE"
        try:
            version.validate_selection(previous.selection)
            if (
                not previous.eligible_for_registry_validation
                or previous.selection.authority.contract_sha256 != version.contract_sha256
                or previous.selection.training_run.provenance.implementation_sha256
                != version.implementation_sha256
            ):
                return entry, active_generation, None, "UNKNOWN_PROVENANCE"
        except ValueError:
            return entry, active_generation, None, "UNKNOWN_PROVENANCE"
        if not self._evaluation_registry._verify_active_training_source(previous):
            return entry, active_generation, None, "UNKNOWN_PROVENANCE"
        history = previous.split_manifest
        protected = set(operation.reservation.test_record_ids)
        seen = (
            set(history.train.record_ids)
            | set(history.validation.record_ids)
            | set(history.test.record_ids)
        )
        try:
            seen_versions = self._evaluation_registry._evaluated_record_versions(previous)
        except RegistryNotFoundError:
            return entry, active_generation, None, "UNKNOWN_PROVENANCE"
        protected_versions = {
            item.record_version_id
            for item in operation.membership.memberships
            if item.record_id in protected
        }
        if protected & seen or protected_versions & seen_versions:
            return entry, active_generation, None, "PRIOR_EXPOSURE"
        if (
            required_bytes + version.artifact.size_bytes
            > self._resource_bounds.retained_artifact_bytes
        ):
            return entry, active_generation, None, "RESOURCE_LIMIT"
        try:
            fitted = self._load_fitted(
                version.artifact,
                version.candidate.family,
                rows=len(protected),
                preprocessing_version=previous.selection.training_run.provenance.preprocessing_version,
            )
        except (ArtifactIntegrityError, ArtifactNotFoundError):
            return entry, active_generation, None, "ARTIFACT_VERIFICATION_FAILED"
        except ArtifactSizeLimitError:
            return entry, active_generation, None, "RESOURCE_LIMIT"
        except DataAccessDeniedError:
            return entry, active_generation, None, "UNKNOWN_PROVENANCE"
        return entry, active_generation, fitted, None

    def _coverage(self, operation, access, y):
        groups, start, end = self._test_data_provider.coverage_metadata(access)
        records = set(operation.reservation.test_record_ids)
        versions = {
            item.record_version_id
            for item in operation.membership.memberships
            if item.record_id in records
        }
        positives, zero = int(np.count_nonzero(y > 0)), int(np.count_nonzero(y == 0))
        notes = ["STRATA_NOT_DECLARED", "STATISTICAL_SUFFICIENCY_NOT_ASSESSED"]
        if groups is None:
            notes.append("GROUP_COVERAGE_UNAVAILABLE")
        elif groups == 1:
            notes.append("SINGLE_GROUP")
        if start is None:
            notes.append("TEMPORAL_COVERAGE_UNAVAILABLE")
        if positives == 0:
            notes.append("NO_POSITIVE_TARGETS")
        if zero == len(y):
            notes.append("ALL_ZERO_TARGETS")
        return EvaluationCoverage(
            rows=len(y),
            records=len(records),
            record_versions=len(versions),
            independent_groups=groups,
            time_start=start,
            time_end=end,
            positive_targets=positives,
            zero_targets=zero,
            negative_targets=len(y) - positives - zero,
            support_notes=tuple(notes),
        )

    def evaluate(
        self,
        *,
        selection: FrozenModelSelection,
        manifest: SplitManifest,
    ) -> FinalEvaluationResult:
        with self._evaluation_registry._evaluation_operation(
            selection=selection,
            manifest=manifest,
            contract=self._contract,
        ) as operation:
            if operation.replay:
                return operation.record.result
            return self._evaluate_owned(operation, manifest)

    def _evaluate_owned(self, operation, manifest):
        started = datetime.now(UTC)
        selection, reservation = operation.selection, operation.reservation
        run = selection.training_run
        references = (run.best_baseline.model_reference, run.best_challenger.model_reference)
        if any(ref is None for ref in references):
            raise DataAccessDeniedError("Frozen artifacts are required.")
        rows = len(reservation.test_record_ids)
        schema = predictor_schema(self._contract)
        if (
            rows > self._resource_policy.max_rows
            or rows * (len(schema) + 1) > self._resource_policy.max_cells
            or _predictor_snapshot_bytes(rows, len(schema)) + rows * 8
            > self._resource_bounds.matrix_bytes
            or sum(ref.size_bytes for ref in references)
            > self._resource_bounds.retained_artifact_bytes
        ):
            raise ArtifactSizeLimitError(
                "Protected evaluation exceeds its preflight resource bounds."
            )
        fitted = tuple(
            self._load_fitted(
                ref,
                run.configuration.get_candidate(ref.candidate_id).family,
                rows=rows,
                preprocessing_version=run.provenance.preprocessing_version,
            )
            for ref in references
        )
        context = manifest.context
        scope = ModelScope(
            factory_id=context.factory_id,
            domain=context.domain,
            process=context.process,
            task_id=context.task_id,
        )
        active, active_generation, active_fitted, unavailable = self._pin_active(
            operation,
            scope,
            sum(ref.size_bytes for ref in references),
        )
        operation.preflight_verified()
        access = self._test_data_provider.prepare(
            reservation=reservation,
            selection=selection,
            contract=self._contract,
        )
        primary_error = None
        try:
            if active_fitted is not None:
                if not set(active.version.feature_specification.feature_names) <= set(
                    access.test.columns
                ):
                    active_fitted, unavailable = None, "MISSING_INPUTS"
                elif self._active_snapshot(scope) != (active, active_generation):
                    active_fitted, unavailable = None, "STALE_ACTIVE_MODEL"
            with self._test_data_provider.open_test(access=access) as stream:
                frame = read_partition_dataframe(stream, resource_policy=self._resource_policy)
            if len(frame) != rows:
                raise DataAccessDeniedError(
                    "Protected data row count differs from the verified cohort."
                )
            target = self._contract.target.feature.name
            converted = convert_dataframe_by_contract(
                frame.loc[:, [target]],
                contract=self._contract,
                converter=self._converter,
            )
            y = pd.to_numeric(converted[target], errors="raise").to_numpy(dtype=float)
            if not np.isfinite(y).all():
                raise DataAccessDeniedError("Protected targets must be finite.")
            snapshot = _validate_predictors(frame, schema, self._converter)
            metrics = (run.configuration.primary_metric, *run.configuration.secondary_metrics)
            records = reservation.test_record_ids
            baseline, challenger = (
                self._score_fitted(item, ref, snapshot, y, records, metrics)
                for item, ref in zip(fitted, references, strict=True)
            )
            active_metrics = None
            if active_fitted is not None:
                active_metrics = self._score_fitted(
                    active_fitted,
                    active.version.artifact,
                    snapshot,
                    y,
                    records,
                    metrics,
                )
                if self._active_snapshot(scope) != (active, active_generation):
                    active_metrics, unavailable = None, "STALE_ACTIVE_MODEL"
            active_reference = active.version.artifact if active is not None else None
            comparison = ActiveComparisonEvidence(
                model_version_id=active.version.model_version_id if active is not None else None,
                source_evaluation_id=active.evaluation_id if active is not None else None,
                active_generation=active_generation,
                artifact_id=active_reference.artifact_id if active_reference else None,
                artifact_sha256=active_reference.content_sha256 if active_reference else None,
                artifact_size_bytes=active_reference.size_bytes if active_reference else None,
                result=active_metrics,
                unavailable_reason=unavailable,
            )
            evidence = EvaluationEvidence(
                metric_protocol=METRIC_PROTOCOL,
                reservation_id=reservation.reservation_id,
                selection_sha256=canonical_record_fingerprint(selection),
                projection_sha256=operation.record.projection_sha256,
                exposed_at=operation.record.exposed_at,
                coverage=self._coverage(operation, access, y),
                active=comparison,
            )
            result = FinalEvaluationResult(
                evaluation_id=operation.record.operation_id,
                selection=selection,
                split_manifest=manifest,
                baseline_result=baseline,
                selected_result=challenger,
                timing=StageTiming(started_at=started, finished_at=datetime.now(UTC)),
                evidence=evidence,
            )
            return operation.publish(result)
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            try:
                self._test_data_provider.discard(access)
            except Exception as exc:
                if primary_error is None:
                    raise
                primary_error.add_note(
                    f"Protected projection cleanup also failed: {type(exc).__name__}."
                )


__all__ = ["EvaluationResourcePolicy", "ProtectedFinalEvaluator"]
