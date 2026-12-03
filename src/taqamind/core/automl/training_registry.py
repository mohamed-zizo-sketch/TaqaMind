"""Core P1.7 local TrainingRegistry and EvaluationRegistry implementations."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import get_ident
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    candidate_implementation_fingerprint,
    current_execution_fingerprint,
)
from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.evaluation._operation import EvaluationOperation, OperationRecord
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.candidates import TrainingRunResult
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.dataset_registry import (
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.evaluation import (
    AcceptancePolicy,
    FinalEvaluationResult,
    FrozenModelSelection,
    SelectionAuthority,
)
from taqamind.core.interfaces.execution_policy import xgboost_available
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.model_registry import ModelRegistry, ModelScope
from taqamind.core.interfaces.splitting import SplitManifest
from taqamind.core.interfaces.storage import ModelArtifactStorage, StorageError
from taqamind.core.interfaces.training import DevelopmentSplit
from taqamind.core.interfaces.training_registry import (
    EvaluationRegistry,
    EvaluationReservation,
    GuardedRecordUsageRegistry,
    RecordUsage,
    RecordUsageRole,
    SplitRegistry,
    TrainingIntent,
    TrainingMode,
    TrainingRegistry,
    TrainingReuseKey,
    calculate_contract_fingerprint,
    calculate_current_configuration_fingerprint,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
    canonical_record_fingerprint,
    find_previously_exposed_test_records,
)
from taqamind.core.registry._concurrency import LockReentrancyError, locked_path
from taqamind.core.registry._json_store import (
    atomic_write_text,
    dump_json_model,
    fsync_directory,
    iter_json_models,
    load_json_model,
    safe_resolve,
    write_marker_text,
)


@dataclass(frozen=True, slots=True)
class _PolicySpec:
    minimum_improvement_pct: float
    maximum_test_mae: float | None


class _IntentProvenanceRecord(BaseModel):
    """Optional immutable execution provenance persisted alongside TrainingIntent."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    execution_id: UUID
    acceptance_policy: AcceptancePolicy | None = None
    contract_sha256: SHA256Digest | None = None
    policy_minimum_improvement_pct: float | None = Field(default=None, gt=0, le=100)
    policy_maximum_test_mae: float | None = Field(default=None, gt=0)
    implementation_sha256: SHA256Digest | None = None
    preparation_semantic_sha256: SHA256Digest | None = None


class _PendingTrainingResultJournal(BaseModel):
    """Durable write-ahead journal covering result, execution pointer, and reuse pointer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = 1
    operation: Literal["register_training_result"] = "register_training_result"
    operation_id: UUID
    factory_id: UUID
    training_run_id: UUID
    execution_id: UUID
    fingerprint: str
    reusable: bool
    key: TrainingReuseKey
    result: TrainingRunResult
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class LocalTrainingRegistry(TrainingRegistry):
    """JSON-backed local training intent and reusable result registry."""

    def __init__(
        self,
        root_dir: Path,
        *,
        model_storage: ModelArtifactStorage | None = None,
        dataset_registry: DatasetRegistry | None = None,
        lineage_registry: RecordLineageRegistry | None = None,
        split_registry: SplitRegistry | None = None,
        model_registry: ModelRegistry | None = None,
        identity_namespace: str = "production_record",
        require_current_preprocessing: bool = True,
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._model_storage = model_storage
        self._dataset_registry = dataset_registry
        self._lineage_registry = lineage_registry
        self._split_registry = split_registry
        self._model_registry = model_registry
        self._identity_namespace = identity_namespace
        self._require_current_preprocessing = require_current_preprocessing

    def _factory_dir(self, factory_id: UUID) -> Path:
        return safe_resolve(self._root, str(factory_id))

    def _factory_lock(self, factory_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/.training_registry.lock")

    def _intent_path(self, *, factory_id: UUID, execution_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/intents/{execution_id}.json")

    def _intent_provenance_path(self, *, factory_id: UUID, execution_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/intents/{execution_id}.provenance.json")

    def _result_path(self, *, factory_id: UUID, training_run_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/results/{training_run_id}.json")

    def _execution_path(self, *, factory_id: UUID, execution_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/executions/{execution_id}.json")

    def _reuse_path(self, *, factory_id: UUID, fingerprint: str) -> Path:
        return safe_resolve(self._root, f"{factory_id}/reuse/{fingerprint}.json")

    def _pending_result_path(self, *, factory_id: UUID, operation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/.pending_result_{operation_id}.json")

    @staticmethod
    def _build_execution_payload(
        *,
        execution_id: UUID,
        training_run_id: UUID,
        reuse_fingerprint: str,
    ) -> dict[str, str]:
        return {
            "execution_id": str(execution_id),
            "training_run_id": str(training_run_id),
            "reuse_fingerprint": reuse_fingerprint,
        }

    @staticmethod
    def _publication_fingerprint(key: TrainingReuseKey, result: TrainingRunResult) -> str:
        if result.execution is None or result.eligible_for_reuse:
            return key.fingerprint
        execution_id = result.development_split.context.execution_id
        return sha256(f"wp06-incomplete:{key.fingerprint}:{execution_id}".encode()).hexdigest()

    @staticmethod
    def _build_reuse_payload(
        *,
        key: TrainingReuseKey,
        result: TrainingRunResult,
    ) -> dict:
        return {
            "training_run_id": str(result.training_run_id),
            "execution_id": str(result.development_split.context.execution_id),
            "fingerprint": LocalTrainingRegistry._publication_fingerprint(key, result),
            "reusable": result.eligible_for_reuse,
            "key": key.model_dump(mode="json"),
        }

    def _validate_candidate_artifacts(
        self,
        *,
        factory_id: UUID,
        result: TrainingRunResult,
    ) -> None:
        ctx = result.development_split.context
        if not result.successful_results:
            return
        if self._model_storage is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DEPENDENCY: model_storage is required to verify "
                "candidate model artifacts."
            )
        for candidate in result.successful_results:
            ref = candidate.model_reference
            if ref is None:
                raise RegistryConflictError("Successful training candidate lacks model_reference.")
            if ref.factory_id != factory_id:
                raise RegistryScopeError(
                    "Training candidate model_reference factory_id mismatch with TrainingReuseKey."
                )
            if ref.execution_id != ctx.execution_id:
                raise RegistryConflictError(
                    "Training candidate model_reference execution_id mismatch with run context."
                )
            try:
                with self._model_storage.open_verified(
                    factory_id=factory_id,
                    reference=ref,
                ):
                    pass
            except StorageError as exc:
                raise RegistryConflictError(
                    f"Training candidate model artifact failed integrity verification: {exc}"
                ) from exc

    def _validate_reuse_key_matches_result(
        self,
        *,
        key: TrainingReuseKey,
        result: TrainingRunResult,
    ) -> None:
        ctx = result.development_split.context
        scope_fields = (
            "factory_id",
            "domain",
            "process",
            "task_id",
            "dataset_id",
            "contract_version",
            "task_version",
            "target_version",
        )
        for field in scope_fields:
            if getattr(key, field) != getattr(ctx, field):
                raise RegistryConflictError(
                    f"TrainingReuseKey provenance mismatch with TrainingRunResult for '{field}'."
                )

        # 1) Authoritative TrainingIntent (execution_id, scope/versions, mode, previous_model).
        intent_path = self._intent_path(factory_id=key.factory_id, execution_id=ctx.execution_id)
        if not intent_path.is_file():
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DATA: Registered TrainingIntent is missing for execution "
                f"'{ctx.execution_id}'."
            )
        try:
            intent = load_json_model(intent_path, TrainingIntent)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                f"Corrupt persisted TrainingIntent '{intent_path.name}': {exc}",
                diagnostics=(str(exc),),
            ) from exc
        if intent.context != ctx:
            raise RegistryConflictError(
                "TrainingRunResult context does not match registered TrainingIntent."
            )
        if key.mode != intent.mode:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch with TrainingIntent for 'mode'."
            )
        if key.previous_model_version_id != intent.previous_model_version_id:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch with TrainingIntent for "
                "'previous_model_version_id'."
            )
        if key.mode == TrainingMode.RETRAINING and self._model_registry is not None:
            assert key.previous_model_version_id is not None
            model_scope = ModelScope(
                factory_id=key.factory_id,
                domain=key.domain,
                process=key.process,
                task_id=key.task_id,
            )
            try:
                prev_entry = self._model_registry.get(
                    scope=model_scope,
                    model_version_id=key.previous_model_version_id,
                )
            except RegistryNotFoundError as exc:
                raise RegistryConflictError(
                    f"TrainingReuseKey references missing previous_model_version_id "
                    f"'{key.previous_model_version_id}': {exc}"
                ) from exc
            if prev_entry.version.identity.dataset_id != key.dataset_id:
                raise RegistryConflictError(
                    "TrainingReuseKey dataset_id mismatch with previous_model_version_id."
                )

        # 2) Authoritative DatasetArtifact (dataset_content_sha256 & metadata binding).
        if self._dataset_registry is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DEPENDENCY: dataset_registry is required to verify "
                "dataset_content_sha256."
            )
        try:
            dataset_artifact = self._dataset_registry.get(
                factory_id=key.factory_id,
                dataset_revision_id=result.development_split.dataset_revision_id,
            )
        except RegistryNotFoundError as exc:
            raise RegistryConflictError(
                f"Referenced dataset revision '{result.development_split.dataset_revision_id}' "
                f"is missing from dataset_registry: {exc}"
            ) from exc
        for field in (
            "factory_id",
            "domain",
            "process",
            "task_id",
            "dataset_id",
            "contract_version",
            "task_version",
            "target_version",
        ):
            if getattr(dataset_artifact.metadata, field) != getattr(key, field):
                raise RegistryConflictError(
                    f"DatasetArtifact metadata mismatch with TrainingReuseKey for '{field}'."
                )
        if key.dataset_content_sha256 != dataset_artifact.reference.content_sha256:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch with DatasetArtifact for "
                "'dataset_content_sha256'."
            )

        # 3) Authoritative SplitManifest + DatasetMembershipManifest (NEVER hash DevelopmentSplit).
        if self._split_registry is None or self._lineage_registry is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DEPENDENCY: split_registry and lineage_registry are "
                "required to verify split_sha256 from SplitManifest."
            )
        try:
            manifest = self._split_registry.get_split(
                factory_id=key.factory_id,
                split_id=result.development_split.split_id,
            )
        except RegistryNotFoundError as exc:
            raise RegistryConflictError(
                f"Referenced split '{result.development_split.split_id}' is missing from "
                f"split_registry: {exc}"
            ) from exc
        if DevelopmentSplit.from_manifest(manifest) != result.development_split:
            raise RegistryConflictError(
                "TrainingRunResult development_split does not match authoritative SplitManifest."
            )

        record_scope = RecordScope(
            factory_id=key.factory_id,
            domain=key.domain,
            process=key.process,
            dataset_id=key.dataset_id,
            identity_namespace=self._identity_namespace,
        )
        try:
            membership = self._lineage_registry.get_membership(
                scope=record_scope,
                dataset_revision_id=manifest.dataset_revision_id,
            )
        except RegistryNotFoundError as exc:
            raise RegistryConflictError(
                f"Referenced dataset membership '{manifest.dataset_revision_id}' is missing "
                f"from lineage_registry: {exc}"
            ) from exc
        try:
            expected_split_sha256 = calculate_split_fingerprint(manifest, membership)
        except ValueError as exc:
            raise RegistryConflictError(
                f"Authoritative split fingerprint computation failed: {exc}"
            ) from exc
        if key.split_sha256 != expected_split_sha256:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch with SplitManifest for 'split_sha256'."
            )

        # 4) Authoritative contract, acceptance policy & implementation provenance.
        intent_prov: _IntentProvenanceRecord | None = None
        intent_prov_path = self._intent_provenance_path(
            factory_id=key.factory_id, execution_id=ctx.execution_id
        )
        if intent_prov_path.is_file():
            try:
                intent_prov = load_json_model(intent_prov_path, _IntentProvenanceRecord)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"Corrupt persisted intent provenance '{intent_prov_path.name}': {exc}",
                    diagnostics=(str(exc),),
                ) from exc
            if intent_prov.execution_id != ctx.execution_id:
                raise RegistryConsistencyError("Stored intent provenance execution_id mismatch.")

        run_prov = result.provenance
        leakage_validation = None
        if run_prov is not None and hasattr(self._split_registry, "get_leakage_validation"):
            try:
                leakage_validation = self._split_registry.get_leakage_validation(
                    factory_id=key.factory_id,
                    validation_id=run_prov.leakage_validation_id,
                )
            except RegistryNotFoundError as exc:
                raise RegistryConflictError(
                    f"Referenced leakage validation '{run_prov.leakage_validation_id}' "
                    f"not found in split_registry: {exc}"
                ) from exc
        elif hasattr(self._split_registry, "find_leakage_validation_for_split"):
            leakage_validation = self._split_registry.find_leakage_validation_for_split(
                factory_id=key.factory_id,
                split_id=manifest.split_id,
            )

        expected_contract_sha256: str | None = None
        if leakage_validation is not None:
            if leakage_validation.manifest != manifest:
                raise RegistryConflictError(
                    "Registered LeakageValidationResult manifest disagrees with SplitManifest."
                )
            if not leakage_validation.eligible_for_training:
                raise RegistryConflictError(
                    "Registered LeakageValidationResult does not permit training."
                )
            if (
                leakage_validation.readiness.result.input_artifact.reference.content_sha256
                != dataset_artifact.reference.content_sha256
            ):
                raise RegistryConflictError(
                    "LeakageValidationResult input dataset digest disagrees with DatasetRegistry."
                )
            expected_contract_sha256 = calculate_contract_fingerprint(
                leakage_validation.readiness.contract
            )

        if intent_prov is not None and intent_prov.contract_sha256 is not None:
            if (
                expected_contract_sha256 is not None
                and intent_prov.contract_sha256 != expected_contract_sha256
            ):
                raise RegistryConflictError(
                    "Intent contract_sha256 disagrees with registered LeakageValidationResult."
                )
            if expected_contract_sha256 is None:
                expected_contract_sha256 = intent_prov.contract_sha256

        if run_prov is not None:
            if (
                expected_contract_sha256 is not None
                and run_prov.contract_sha256 != expected_contract_sha256
            ):
                raise RegistryConflictError(
                    "TrainingRunResult provenance contract_sha256 disagrees with authoritative "
                    "contract."
                )
            if expected_contract_sha256 is None:
                raise RegistryConsistencyError(
                    "MISSING_PROVENANCE_DATA: Authoritative DatasetContract source (split "
                    "leakage validation or intent contract provenance) is unavailable to verify "
                    "contract_sha256."
                )

        if expected_contract_sha256 is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DATA: Unable to determine authoritative contract_sha256."
            )
        if key.contract_sha256 != expected_contract_sha256:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch with DatasetContract for 'contract_sha256'."
            )

        # Policy + training_configuration_sha256: must be recomputed from result.configuration.
        intent_policy: _PolicySpec | None = None
        if intent_prov is not None and intent_prov.policy_minimum_improvement_pct is not None:
            intent_policy = _PolicySpec(
                minimum_improvement_pct=intent_prov.policy_minimum_improvement_pct,
                maximum_test_mae=intent_prov.policy_maximum_test_mae,
            )

        run_policy: _PolicySpec | None = None
        if run_prov is not None:
            run_policy = _PolicySpec(
                minimum_improvement_pct=run_prov.policy_minimum_improvement_pct,
                maximum_test_mae=run_prov.policy_maximum_test_mae,
            )

        if intent_policy is not None and run_policy is not None and intent_policy != run_policy:
            raise RegistryConflictError(
                "TrainingRunResult acceptance policy disagrees with registered TrainingIntent."
            )

        if (
            run_prov is not None
            and run_prov.metric_protocol is not None
            and intent_prov is not None
            and intent_prov.acceptance_policy is not None
            and run_prov.acceptance_policy_sha256
            != canonical_record_fingerprint(intent_prov.acceptance_policy)
        ):
            raise RegistryConflictError("Training result differs from the exact intent policy.")

        authoritative_policy = intent_policy or run_policy
        if authoritative_policy is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DATA: Authoritative acceptance policy provenance is missing "
                "to verify training_configuration_sha256."
            )

        if result.execution is not None:
            expected_cfg_sha256 = calculate_current_configuration_fingerprint(
                result.configuration,
                authoritative_policy,  # type: ignore[arg-type]
                xgboost=result.execution.xgboost_available,
            )
        else:
            expected_cfg_sha256 = calculate_training_configuration_fingerprint(
                result.configuration,
                authoritative_policy,  # type: ignore[arg-type]
            )
            if run_prov is not None and run_prov.implementation_sha256 in {
                current_execution_fingerprint(
                    run_prov.implementation_override_sha256,
                    xgboost=xgb_cap,
                    stable_metrics=metric_protocol is not None,
                    metric_protocol=metric_protocol,
                )
                for xgb_cap in (False, True)
                for metric_protocol in (None, "stable_regression_v2", "stable_regression_v3")
            }:
                raise RegistryConflictError(
                    "Current training result is missing WP06 execution evidence."
                )
        if run_prov is not None and run_prov.training_configuration_sha256 != expected_cfg_sha256:
            raise RegistryConflictError(
                "TrainingRunResult provenance training_configuration_sha256 does not match "
                "TrainingRunResult.configuration."
            )
        if key.training_configuration_sha256 != expected_cfg_sha256:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch with TrainingConfiguration for "
                "'training_configuration_sha256'."
            )

        # Implementation fingerprint verification.
        intent_impl = intent_prov.implementation_sha256 if intent_prov is not None else None
        run_impl = run_prov.implementation_sha256 if run_prov is not None else None
        if intent_impl is not None and run_impl is not None and intent_impl != run_impl:
            raise RegistryConflictError(
                "TrainingRunResult implementation_sha256 disagrees with registered TrainingIntent."
            )
        authoritative_impl = intent_impl or run_impl
        if authoritative_impl is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DATA: Authoritative implementation_sha256 provenance is "
                "missing."
            )
        if key.implementation_sha256 != authoritative_impl:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch for 'implementation_sha256'."
            )

        # Preparation semantic identity verification (modern vs legacy fail-closed separation).
        intent_prep = intent_prov.preparation_semantic_sha256 if intent_prov is not None else None
        run_prep = run_prov.preparation_semantic_sha256 if run_prov is not None else None
        if intent_prep is not None and run_prep is not None and intent_prep != run_prep:
            raise RegistryConflictError(
                "TrainingRunResult preparation_semantic_sha256 disagrees with registered "
                "TrainingIntent."
            )
        authoritative_prep = run_prep if run_prep is not None else intent_prep
        if key.preparation_semantic_sha256 != authoritative_prep:
            raise RegistryConflictError(
                "TrainingReuseKey provenance mismatch for 'preparation_semantic_sha256'."
            )
        art_prep = (
            dataset_artifact.metadata.transformation.preparation_semantic_sha256
            if dataset_artifact.metadata.transformation is not None
            else None
        )
        if authoritative_prep is not None or art_prep is not None:
            if art_prep != authoritative_prep:
                raise RegistryConflictError(
                    "DatasetArtifact preparation_semantic_sha256 disagrees with training "
                    "preparation provenance."
                )

        # 5) Candidate artifact existence & SHA-256 verification.
        self._validate_candidate_artifacts(factory_id=key.factory_id, result=result)

    def _validate_legacy_or_published_triple_locked(
        self,
        *,
        factory_id: UUID,
        result_path: Path,
        result: TrainingRunResult,
        verify_artifacts: bool = True,
    ) -> TrainingReuseKey:
        """Verify consistent persisted result, execution pointer, and reuse pointer."""
        ctx = result.development_split.context
        if ctx.factory_id != factory_id:
            raise RegistryScopeError("Persisted training result factory scope mismatch.")
        if result_path.stem != str(result.training_run_id):
            raise RegistryConsistencyError(
                f"Stored training result '{result_path.name}' training_run_id mismatch."
            )

        exec_path = self._execution_path(factory_id=factory_id, execution_id=ctx.execution_id)
        if not exec_path.is_file():
            raise RegistryConsistencyError(
                f"INCOMPLETE_TRAINING_PUBLICATION: Missing execution pointer for run "
                f"'{result.training_run_id}' (execution '{ctx.execution_id}')."
            )
        try:
            exec_payload = json.loads(exec_path.read_text(encoding="utf-8"))
            exec_id_val = UUID(exec_payload["execution_id"])
            exec_run_id = UUID(exec_payload["training_run_id"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RegistryConsistencyError(
                f"Corrupt execution pointer '{exec_path.name}': {exc}",
                diagnostics=(str(exc),),
            ) from exc
        if exec_id_val != ctx.execution_id or exec_run_id != result.training_run_id:
            raise RegistryConsistencyError(
                f"Execution pointer '{exec_path.name}' mismatches training result "
                f"'{result.training_run_id}'."
            )

        reuse_fp = exec_payload.get("reuse_fingerprint")
        reuse_payload: dict | None = None
        if reuse_fp is not None:
            reuse_path = self._reuse_path(factory_id=factory_id, fingerprint=str(reuse_fp))
            if not reuse_path.is_file():
                raise RegistryConsistencyError(
                    f"INCOMPLETE_TRAINING_PUBLICATION: Missing reuse pointer '{reuse_path.name}' "
                    f"for training run '{result.training_run_id}'."
                )
            try:
                reuse_payload = json.loads(reuse_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"Corrupt training reuse pointer '{reuse_path.name}': {exc}",
                    diagnostics=(str(exc),),
                ) from exc
        else:
            # Legacy pointer lookup (executions/{id}.json without reuse_fingerprint).
            reuse_dir = safe_resolve(self._root, f"{factory_id}/reuse")
            matching_reuse: list[tuple[Path, dict]] = []
            if reuse_dir.is_dir():
                for cand_path in sorted(reuse_dir.iterdir(), key=lambda p: p.name):
                    if (
                        not cand_path.is_file()
                        or cand_path.suffix != ".json"
                        or cand_path.name.startswith(".tmp-")
                        or cand_path.name.startswith(".pending_")
                    ):
                        continue
                    try:
                        cand_payload = json.loads(cand_path.read_text(encoding="utf-8"))
                        cand_run_id = UUID(cand_payload["training_run_id"])
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        raise RegistryConsistencyError(
                            f"Corrupt training reuse pointer '{cand_path.name}': {exc}",
                            diagnostics=(str(exc),),
                        ) from exc
                    if cand_run_id == result.training_run_id:
                        matching_reuse.append((cand_path, cand_payload))
            if not matching_reuse:
                raise RegistryConsistencyError(
                    f"INCOMPLETE_TRAINING_PUBLICATION: Missing reuse pointer for training run "
                    f"'{result.training_run_id}'."
                )
            if len(matching_reuse) > 1:
                raise RegistryConsistencyError(
                    f"Multiple reuse pointers bound to training run '{result.training_run_id}'."
                )
            reuse_path, reuse_payload = matching_reuse[0]
            reuse_fp = reuse_path.stem

        try:
            r_run_id = UUID(reuse_payload["training_run_id"])
            r_fp = str(reuse_payload["fingerprint"])
            r_exec_id_raw = reuse_payload.get("execution_id")
            stored_key = TrainingReuseKey.model_validate(reuse_payload["key"])
        except (ValueError, KeyError, TypeError) as exc:
            raise RegistryConsistencyError(
                f"Invalid training reuse pointer metadata for run '{result.training_run_id}': "
                f"{exc}",
                diagnostics=(str(exc),),
            ) from exc

        if (
            r_run_id != result.training_run_id
            or r_fp != self._publication_fingerprint(stored_key, result)
            or r_fp != reuse_fp
        ):
            raise RegistryConsistencyError(
                f"Training reuse pointer '{reuse_fp}' mismatches training run "
                f"'{result.training_run_id}'."
            )
        if r_exec_id_raw is not None and UUID(str(r_exec_id_raw)) != ctx.execution_id:
            raise RegistryConsistencyError(
                f"Training reuse pointer '{reuse_fp}' execution_id mismatch."
            )
        if bool(reuse_payload.get("reusable")) != result.eligible_for_reuse:
            raise RegistryConsistencyError(
                f"Training reuse pointer '{reuse_fp}' reusable flag disagrees with result status."
            )
        if verify_artifacts:
            self._validate_candidate_artifacts(factory_id=factory_id, result=result)
        return stored_key

    def _reconcile_pending_results_locked(self, *, factory_id: UUID) -> None:
        factory_dir = self._factory_dir(factory_id)
        if not factory_dir.is_dir():
            return
        pending_files = sorted(
            path
            for path in factory_dir.iterdir()
            if path.is_file() and path.name.startswith(".pending_")
        )
        for journal_path in pending_files:
            if not (
                journal_path.name.startswith(".pending_result_") and journal_path.suffix == ".json"
            ):
                raise RegistryConsistencyError(
                    f"TRAINING_RECOVERY_REQUIRED: Unexpected pending file '{journal_path.name}'.",
                    diagnostics=(journal_path.name,),
                )
            try:
                journal = load_json_model(journal_path, _PendingTrainingResultJournal)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"TRAINING_RECOVERY_FAILED: Corrupt pending result journal "
                    f"'{journal_path.name}': {exc}",
                    diagnostics=(str(exc),),
                ) from exc

            if (
                journal.schema_version != 1
                or journal.factory_id != factory_id
                or f".pending_result_{journal.operation_id}.json" != journal_path.name
                or journal.fingerprint != self._publication_fingerprint(journal.key, journal.result)
                or journal.training_run_id != journal.result.training_run_id
                or journal.execution_id != journal.result.development_split.context.execution_id
                or journal.reusable != journal.result.eligible_for_reuse
            ):
                raise RegistryConsistencyError(
                    f"TRAINING_RECOVERY_FAILED: Journal '{journal_path.name}' failed internal "
                    "binding integrity verification.",
                    diagnostics=(journal_path.name,),
                )

            # Never publish or recover pointers for invalid results, keys, or artifacts.
            self._validate_reuse_key_matches_result(key=journal.key, result=journal.result)

            result_path = self._result_path(
                factory_id=factory_id, training_run_id=journal.training_run_id
            )
            exec_path = self._execution_path(
                factory_id=factory_id, execution_id=journal.execution_id
            )
            reuse_path = self._reuse_path(factory_id=factory_id, fingerprint=journal.fingerprint)

            expected_exec = self._build_execution_payload(
                execution_id=journal.execution_id,
                training_run_id=journal.training_run_id,
                reuse_fingerprint=journal.fingerprint,
            )
            expected_reuse = self._build_reuse_payload(
                key=journal.key,
                result=journal.result,
            )

            # Validate any partially written targets before completing missing writes.
            if result_path.exists():
                try:
                    existing_res = load_json_model(result_path, TrainingRunResult)
                except (OSError, ValueError) as exc:
                    raise RegistryConsistencyError(
                        f"TRAINING_RECOVERY_FAILED: Corrupt result '{result_path.name}': {exc}",
                        diagnostics=(str(exc),),
                    ) from exc
                if existing_res != journal.result:
                    raise RegistryConsistencyError(
                        f"TRAINING_RECOVERY_CONFLICT: Existing result '{result_path.name}' "
                        "does not match pending journal."
                    )

            if exec_path.exists():
                try:
                    existing_exec = json.loads(exec_path.read_text(encoding="utf-8"))
                    ex_eid = UUID(existing_exec["execution_id"])
                    ex_rid = UUID(existing_exec["training_run_id"])
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    raise RegistryConsistencyError(
                        f"TRAINING_RECOVERY_FAILED: Corrupt execution pointer "
                        f"'{exec_path.name}': {exc}",
                        diagnostics=(str(exc),),
                    ) from exc
                ex_fp = existing_exec.get("reuse_fingerprint")
                if (
                    ex_eid != journal.execution_id
                    or ex_rid != journal.training_run_id
                    or (ex_fp is not None and ex_fp != journal.fingerprint)
                ):
                    raise RegistryConsistencyError(
                        f"TRAINING_RECOVERY_CONFLICT: Existing execution pointer "
                        f"'{exec_path.name}' does not match pending journal."
                    )

            if reuse_path.exists():
                try:
                    existing_reuse = json.loads(reuse_path.read_text(encoding="utf-8"))
                    ru_rid = UUID(existing_reuse["training_run_id"])
                    ru_fp = existing_reuse["fingerprint"]
                    ru_key = TrainingReuseKey.model_validate(existing_reuse["key"])
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    raise RegistryConsistencyError(
                        f"TRAINING_RECOVERY_FAILED: Corrupt reuse pointer "
                        f"'{reuse_path.name}': {exc}",
                        diagnostics=(str(exc),),
                    ) from exc
                if (
                    ru_rid != journal.training_run_id
                    or ru_fp != journal.fingerprint
                    or ru_key != journal.key
                    or bool(existing_reuse.get("reusable")) != journal.reusable
                ):
                    raise RegistryConsistencyError(
                        f"TRAINING_RECOVERY_CONFLICT: Existing reuse pointer "
                        f"'{reuse_path.name}' does not match pending journal."
                    )

            if not result_path.exists():
                atomic_write_text(result_path, dump_json_model(journal.result))
            if (
                not exec_path.exists()
                or exec_path.exists()
                and (
                    json.loads(exec_path.read_text(encoding="utf-8")).get("reuse_fingerprint")
                    != journal.fingerprint
                )
            ):
                atomic_write_text(exec_path, json.dumps(expected_exec, indent=2))
            if not reuse_path.exists():
                atomic_write_text(reuse_path, json.dumps(expected_reuse, indent=2))

            self._validate_legacy_or_published_triple_locked(
                factory_id=factory_id,
                result_path=result_path,
                result=journal.result,
            )
            journal_path.unlink(missing_ok=True)
            fsync_directory(factory_dir)

    def register_intent(
        self,
        *,
        factory_id: UUID,
        intent: TrainingIntent,
        contract: DatasetContract | None = None,
        policy: AcceptancePolicy | None = None,
        implementation_sha256: SHA256Digest | None = None,
        preparation_semantic_sha256: SHA256Digest | None = None,
    ) -> None:
        if intent.context.factory_id != factory_id:
            raise RegistryScopeError("Training intent factory scope mismatch.")
        path = self._intent_path(factory_id=factory_id, execution_id=intent.context.execution_id)
        prov_path = self._intent_provenance_path(
            factory_id=factory_id, execution_id=intent.context.execution_id
        )
        new_prov: _IntentProvenanceRecord | None = None
        if (
            contract is not None
            or policy is not None
            or implementation_sha256 is not None
            or preparation_semantic_sha256 is not None
        ):
            new_prov = _IntentProvenanceRecord(
                acceptance_policy=policy,
                execution_id=intent.context.execution_id,
                contract_sha256=(
                    calculate_contract_fingerprint(contract) if contract is not None else None
                ),
                policy_minimum_improvement_pct=(
                    policy.minimum_improvement_pct if policy is not None else None
                ),
                policy_maximum_test_mae=(policy.maximum_test_mae if policy is not None else None),
                implementation_sha256=implementation_sha256,
                preparation_semantic_sha256=preparation_semantic_sha256,
            )

        with locked_path(self._factory_lock(factory_id)):
            self._reconcile_pending_results_locked(factory_id=factory_id)
            if path.exists():
                existing = load_json_model(path, TrainingIntent)
                if existing != intent:
                    raise RegistryConflictError("Conflicting training intent already registered.")
                if new_prov is not None:
                    if prov_path.exists():
                        existing_prov = load_json_model(prov_path, _IntentProvenanceRecord)
                        if existing_prov != new_prov:
                            raise RegistryConflictError(
                                "Conflicting training intent provenance already registered."
                            )
                    else:
                        atomic_write_text(prov_path, dump_json_model(new_prov))
                return
            atomic_write_text(path, dump_json_model(intent))
            if new_prov is not None:
                atomic_write_text(prov_path, dump_json_model(new_prov))

    def find_reusable_result(
        self,
        *,
        key: TrainingReuseKey,
    ) -> TrainingRunResult | None:
        reuse_path = self._reuse_path(factory_id=key.factory_id, fingerprint=key.fingerprint)
        with locked_path(self._factory_lock(key.factory_id)):
            self._reconcile_pending_results_locked(factory_id=key.factory_id)
            if not reuse_path.exists():
                # Detect missing reuse pointer when an execution pointer already claims it.
                exec_dir = safe_resolve(self._root, f"{key.factory_id}/executions")
                if exec_dir.is_dir():
                    for exec_file in sorted(exec_dir.iterdir(), key=lambda p: p.name):
                        if (
                            not exec_file.is_file()
                            or exec_file.suffix != ".json"
                            or exec_file.name.startswith(".tmp-")
                            or exec_file.name.startswith(".pending_")
                        ):
                            continue
                        try:
                            ex_payload = json.loads(exec_file.read_text(encoding="utf-8"))
                        except (OSError, ValueError) as exc:
                            raise RegistryConsistencyError(
                                f"Corrupt execution pointer '{exec_file.name}': {exc}",
                                diagnostics=(str(exc),),
                            ) from exc
                        if ex_payload.get("reuse_fingerprint") == key.fingerprint:
                            raise RegistryConsistencyError(
                                f"INCOMPLETE_TRAINING_PUBLICATION: Execution pointer "
                                f"'{exec_file.name}' references missing reuse pointer "
                                f"'{reuse_path.name}'."
                            )
                return None

            try:
                payload = json.loads(reuse_path.read_text(encoding="utf-8"))
                training_run_id = UUID(payload["training_run_id"])
                stored_fp = payload["fingerprint"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise RegistryConsistencyError(
                    f"Corrupt or incomplete training reuse pointer '{reuse_path.name}': {exc}",
                    diagnostics=(str(exc),),
                ) from exc

            if stored_fp != key.fingerprint:
                raise RegistryConsistencyError(
                    "Stored training reuse pointer fingerprint does not match requested key."
                )
            stored_key_raw = payload.get("key")
            if stored_key_raw is None:
                raise RegistryConsistencyError(
                    "Stored training reuse pointer is missing authoritative TrainingReuseKey "
                    "metadata; refusing unverified compatibility."
                )
            try:
                stored_key = TrainingReuseKey.model_validate(stored_key_raw)
            except ValueError as exc:
                raise RegistryConsistencyError(
                    f"Stored TrainingReuseKey metadata is invalid: {exc}",
                    diagnostics=(str(exc),),
                ) from exc
            if stored_key != key:
                raise RegistryConsistencyError(
                    "Stored TrainingReuseKey metadata does not match requested TrainingReuseKey."
                )

            result_path = self._result_path(
                factory_id=key.factory_id,
                training_run_id=training_run_id,
            )
            if not result_path.exists():
                raise RegistryConsistencyError(
                    f"Dangling training reuse pointer references missing run '{training_run_id}'."
                )
            result = load_json_model(result_path, TrainingRunResult)
            self._validate_legacy_or_published_triple_locked(
                factory_id=key.factory_id,
                result_path=result_path,
                result=result,
            )

            # Never return incomplete or all-failed training runs as completed reusable results.
            if not payload.get("reusable", False) or not result.eligible_for_reuse:
                return None

            # Always enforce full authoritative provenance on reuse lookups (fails closed on
            # unprovable legacy records).
            if self._require_current_preprocessing:
                provenance = result.provenance
                if provenance is None or provenance.preprocessing_version != PREPROCESSING_VERSION:
                    return None
                if result.execution is not None:
                    capability = xgboost_available()
                    if result.execution.xgboost_available != capability:
                        return None
                    expected_impl = current_execution_fingerprint(
                        provenance.implementation_override_sha256,
                        xgboost=capability,
                    )
                else:
                    expected_impl = candidate_implementation_fingerprint(
                        provenance.implementation_override_sha256,
                    )
                if expected_impl != key.implementation_sha256:
                    return None
            self._validate_reuse_key_matches_result(key=key, result=result)
            return result

    def register_result(
        self,
        *,
        factory_id: UUID,
        key: TrainingReuseKey,
        result: TrainingRunResult,
    ) -> None:
        if (
            key.factory_id != factory_id
            or result.development_split.context.factory_id != factory_id
        ):
            raise RegistryScopeError("Training result factory scope mismatch.")

        result_path = self._result_path(
            factory_id=factory_id,
            training_run_id=result.training_run_id,
        )
        execution_id = result.development_split.context.execution_id
        execution_path = self._execution_path(
            factory_id=factory_id,
            execution_id=execution_id,
        )
        fingerprint = self._publication_fingerprint(key, result)
        reuse_path = self._reuse_path(factory_id=factory_id, fingerprint=fingerprint)

        with locked_path(self._factory_lock(factory_id)):
            self._reconcile_pending_results_locked(factory_id=factory_id)
            self._validate_reuse_key_matches_result(key=key, result=result)

            res_exists = result_path.exists()
            exec_exists = execution_path.exists()
            reuse_exists = reuse_path.exists()

            if res_exists:
                existing = load_json_model(result_path, TrainingRunResult)
                if existing != result:
                    raise RegistryConflictError(
                        "Conflicting training result for existing training_run_id."
                    )

            if exec_exists:
                existing_exec = json.loads(execution_path.read_text(encoding="utf-8"))
                if UUID(existing_exec["training_run_id"]) != result.training_run_id:
                    raise RegistryConflictError(
                        "Conflicting training result for existing execution_id."
                    )
                ex_fp = existing_exec.get("reuse_fingerprint")
                if ex_fp is not None and ex_fp != fingerprint:
                    raise RegistryConflictError(
                        "Conflicting reuse fingerprint for existing execution_id."
                    )

            if reuse_exists:
                existing_reuse = json.loads(reuse_path.read_text(encoding="utf-8"))
                if UUID(existing_reuse["training_run_id"]) != result.training_run_id:
                    raise RegistryConflictError(
                        "TrainingReuseKey already bound to a different training_run_id."
                    )
                if existing_reuse.get("fingerprint") != fingerprint:
                    raise RegistryConflictError("Stored TrainingReuseKey fingerprint mismatch.")
                existing_stored_key = existing_reuse.get("key")
                if existing_stored_key is None or (
                    TrainingReuseKey.model_validate(existing_stored_key) != key
                ):
                    raise RegistryConflictError("Stored TrainingReuseKey metadata mismatch.")

            if res_exists and exec_exists and reuse_exists:
                self._validate_legacy_or_published_triple_locked(
                    factory_id=factory_id,
                    result_path=result_path,
                    result=result,
                )
                return

            if res_exists or exec_exists or reuse_exists:
                raise RegistryConsistencyError(
                    "INCOMPLETE_TRAINING_PUBLICATION: Partial non-journaled training result state "
                    f"detected for training_run_id '{result.training_run_id}'."
                )

            op_id = uuid4()
            journal_path = self._pending_result_path(factory_id=factory_id, operation_id=op_id)
            journal = _PendingTrainingResultJournal(
                operation_id=op_id,
                factory_id=factory_id,
                training_run_id=result.training_run_id,
                execution_id=execution_id,
                fingerprint=fingerprint,
                reusable=result.eligible_for_reuse,
                key=key,
                result=result,
            )
            write_marker_text(journal_path, dump_json_model(journal))

            created_paths: list[Path] = []
            attempted_path: Path | None = None
            try:
                attempted_path = result_path
                atomic_write_text(result_path, dump_json_model(result))
                created_paths.append(result_path)
                attempted_path = None

                exec_payload = json.dumps(
                    self._build_execution_payload(
                        execution_id=execution_id,
                        training_run_id=result.training_run_id,
                        reuse_fingerprint=fingerprint,
                    ),
                    indent=2,
                )
                attempted_path = execution_path
                atomic_write_text(execution_path, exec_payload)
                created_paths.append(execution_path)
                attempted_path = None

                reuse_payload = json.dumps(
                    self._build_reuse_payload(key=key, result=result),
                    indent=2,
                )
                attempted_path = reuse_path
                atomic_write_text(reuse_path, reuse_payload)
                created_paths.append(reuse_path)
                attempted_path = None

                self._validate_legacy_or_published_triple_locked(
                    factory_id=factory_id,
                    result_path=result_path,
                    result=result,
                )
            except BaseException:
                # A failed directory flush can leave the replacement visible.
                if attempted_path is not None and attempted_path.exists():
                    raise
                rollback_failed = False
                for created in reversed(created_paths):
                    try:
                        created.unlink(missing_ok=True)
                    except OSError:
                        rollback_failed = True
                if not rollback_failed:
                    try:
                        journal_path.unlink(missing_ok=True)
                        fsync_directory(self._factory_dir(factory_id))
                    except OSError:
                        pass
                raise

            journal_path.unlink(missing_ok=True)
            fsync_directory(self._factory_dir(factory_id))

    def get_result(
        self,
        *,
        factory_id: UUID,
        training_run_id: UUID,
        _verify_artifacts: bool = True,
        _verify_completed_provenance: bool = False,
    ) -> TrainingRunResult:
        path = self._result_path(factory_id=factory_id, training_run_id=training_run_id)
        with locked_path(self._factory_lock(factory_id)):
            self._reconcile_pending_results_locked(factory_id=factory_id)
            if not path.exists():
                # Detect dangling execution/reuse pointers referencing missing result_path.
                exec_dir = safe_resolve(self._root, f"{factory_id}/executions")
                if exec_dir.is_dir():
                    for exec_file in sorted(exec_dir.iterdir(), key=lambda p: p.name):
                        if (
                            not exec_file.is_file()
                            or exec_file.suffix != ".json"
                            or exec_file.name.startswith(".tmp-")
                            or exec_file.name.startswith(".pending_")
                        ):
                            continue
                        try:
                            ex_payload = json.loads(exec_file.read_text(encoding="utf-8"))
                            if UUID(ex_payload["training_run_id"]) == training_run_id:
                                raise RegistryConsistencyError(
                                    f"Dangling execution pointer '{exec_file.name}' references "
                                    f"missing training run '{training_run_id}'."
                                )
                        except RegistryConsistencyError:
                            raise
                        except (OSError, ValueError, KeyError, TypeError):
                            pass
                reuse_dir = safe_resolve(self._root, f"{factory_id}/reuse")
                if reuse_dir.is_dir():
                    for reuse_file in sorted(reuse_dir.iterdir(), key=lambda p: p.name):
                        if (
                            not reuse_file.is_file()
                            or reuse_file.suffix != ".json"
                            or reuse_file.name.startswith(".tmp-")
                            or reuse_file.name.startswith(".pending_")
                        ):
                            continue
                        try:
                            ru_payload = json.loads(reuse_file.read_text(encoding="utf-8"))
                            if UUID(ru_payload["training_run_id"]) == training_run_id:
                                raise RegistryConsistencyError(
                                    f"Dangling reuse pointer '{reuse_file.name}' references "
                                    f"missing training run '{training_run_id}'."
                                )
                        except RegistryConsistencyError:
                            raise
                        except (OSError, ValueError, KeyError, TypeError):
                            pass
                raise RegistryNotFoundError(f"Training run '{training_run_id}' not found.")
            try:
                result = load_json_model(path, TrainingRunResult)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"Corrupt training result '{path.name}': {exc}",
                    diagnostics=(str(exc),),
                ) from exc
            stored_key = self._validate_legacy_or_published_triple_locked(
                factory_id=factory_id,
                result_path=path,
                result=result,
                verify_artifacts=_verify_artifacts,
            )
            if _verify_completed_provenance and result.eligible_for_reuse:
                self._validate_reuse_key_matches_result(key=stored_key, result=result)
            return result

    def find_execution_result(
        self, *, factory_id: UUID, execution_id: UUID
    ) -> TrainingRunResult | None:
        """Resolve the authoritative result of an exact execution, including incomplete runs."""
        path = self._execution_path(factory_id=factory_id, execution_id=execution_id)
        with locked_path(self._factory_lock(factory_id)):
            self._reconcile_pending_results_locked(factory_id=factory_id)
            if not path.is_file():
                return None
            try:
                pointer = json.loads(path.read_text(encoding="utf-8"))
                run_id = UUID(pointer["training_run_id"])
                if UUID(pointer["execution_id"]) != execution_id:
                    raise ValueError("Execution pointer identity mismatch.")
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise RegistryConsistencyError("Invalid training execution pointer.") from exc
        result = self.get_result(
            factory_id=factory_id, training_run_id=run_id, _verify_completed_provenance=True
        )
        if result.development_split.context.execution_id != execution_id:
            raise RegistryConsistencyError("Training result belongs to another execution.")
        return result

    def get_authoritative_training_source(
        self, *, factory_id: UUID, training_run_id: UUID
    ) -> tuple[TrainingRunResult, TrainingIntent, AcceptancePolicy]:
        """Resolve verified training run, intent, and acceptance policy without loading models."""
        return self._evaluation_source(factory_id, training_run_id)

    def _evaluation_source(self, factory_id: UUID, run_id: UUID):
        """Resolve durable training and exact intent without loading fitted artifacts."""
        run = self.get_result(
            factory_id=factory_id,
            training_run_id=run_id,
            _verify_artifacts=False,
        )
        execution_id = run.development_split.context.execution_id
        with locked_path(self._factory_lock(factory_id)):
            path = self._intent_path(factory_id=factory_id, execution_id=execution_id)
            provenance = self._intent_provenance_path(
                factory_id=factory_id, execution_id=execution_id
            )
            if not path.is_file() or not provenance.is_file():
                raise DataAccessDeniedError(
                    "Registered training intent lacks current evaluation authority."
                )
            intent = load_json_model(path, TrainingIntent)
            evidence = load_json_model(provenance, _IntentProvenanceRecord)
        if (
            evidence.acceptance_policy is None
            or run.provenance is None
            or (run.provenance.acceptance_policy_sha256 is None)
        ):
            raise DataAccessDeniedError("Registered training lacks exact policy provenance.")
        if (
            intent.context != run.development_split.context
            or evidence.execution_id != execution_id
            or run.provenance.acceptance_policy_sha256
            != canonical_record_fingerprint(evidence.acceptance_policy)
            or evidence.contract_sha256 != run.provenance.contract_sha256
            or evidence.implementation_sha256 != run.provenance.implementation_sha256
        ):
            raise RegistryConsistencyError("Registered training run and intent authority disagree.")
        return run, intent, evidence.acceptance_policy


def _membership_fingerprint(membership):
    ordered = tuple(sorted(membership.memberships, key=lambda item: item.row_position))
    return canonical_record_fingerprint(membership.model_copy(update={"memberships": ordered}))


def _ordered_cohort(record_ids, membership):
    versions = {entry.record_id: entry.record_version_id for entry in membership.memberships}
    if membership.has_repeated_record_ids or not set(record_ids) <= versions.keys():
        raise RegistryConsistencyError("Evaluation cohort lacks unique registered membership.")
    return tuple((record, versions[record]) for record in record_ids)


def _cohort_fingerprint(cohort):
    pairs = [(str(record), str(version)) for record, version in cohort]
    return sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()


class LocalEvaluationRegistry(EvaluationRegistry):
    """Authoritative evaluation operations with one atomic terminal result."""

    def __init__(
        self,
        *,
        root_dir: Path,
        split_registry: SplitRegistry,
        usage_registry: GuardedRecordUsageRegistry,
        lineage_registry: RecordLineageRegistry,
        training_registry: LocalTrainingRegistry | None = None,
        dataset_registry: DatasetRegistry | None = None,
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._split_registry = split_registry
        self._usage_registry = usage_registry
        self._lineage_registry = lineage_registry
        self._training_registry = training_registry
        self._dataset_registry = dataset_registry
        self._live: dict[UUID, EvaluationOperation] = {}

    def _factory_lock(self, factory_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/.evaluation_registry.lock")

    def _operation_path(self, factory_id: UUID, operation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/operations/{operation_id}.json")

    def _owner_lock(self, factory_id: UUID, operation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/owners/{operation_id}.lock")

    def _evaluation_path(self, *, factory_id: UUID, evaluation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/evaluations/{evaluation_id}.json")

    def _save_operation(self, operation: EvaluationOperation, **changes) -> None:
        record = operation.record.model_copy(update=changes)
        record = OperationRecord.model_validate(record.model_dump())
        atomic_write_text(
            self._operation_path(record.reservation.scope.factory_id, record.operation_id),
            dump_json_model(record),
        )
        operation.record = record

    def _read_operation(self, factory_id: UUID, operation_id: UUID) -> OperationRecord:
        path = self._operation_path(factory_id, operation_id)
        try:
            record = load_json_model(path, OperationRecord)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                "Unreadable or inconsistent evaluation operation."
            ) from exc
        if record.operation_id != operation_id or record.reservation.scope.factory_id != factory_id:
            raise RegistryConsistencyError("Evaluation operation identity mismatch.")
        return record

    def _verify_exposure_receipt(self, record, manifest, membership):
        reservation = record.reservation
        cohort = _ordered_cohort(reservation.test_record_ids, membership)
        if (
            record.exposed_at is None
            or record.projection_sha256 is None
            or manifest.context.execution_id != reservation.execution_id
            or manifest.split_id != reservation.split_id
            or manifest.test.record_ids != reservation.test_record_ids
            or membership.scope != reservation.scope
            or membership.dataset_revision_id != manifest.dataset_revision_id
            or _membership_fingerprint(membership) != record.selection.authority.membership_sha256
            or _cohort_fingerprint(cohort) != record.selection.authority.cohort_sha256
        ):
            raise RegistryConsistencyError(
                "Evaluation exposure receipt differs from its registered cohort."
            )
        history = self._usage_registry.get_history(
            scope=reservation.scope,
            record_ids=reservation.test_record_ids,
        )
        protected = [event for event in history if event.role == RecordUsageRole.PROTECTED_TEST]
        if (
            len(protected) != len(cohort)
            or {(event.record_id, event.record_version_id) for event in protected} != set(cohort)
            or any(
                event.scope != reservation.scope
                or event.execution_id != reservation.execution_id
                or event.split_id != reservation.split_id
                or not reservation.reserved_at <= event.exposed_at <= record.exposed_at
                for event in protected
            )
        ):
            raise RegistryConsistencyError(
                "Evaluation exposure receipt is missing exact protected usage."
            )

    def _verify_completed(self, record, manifest, membership):
        if record.result.split_manifest != manifest:
            raise RegistryConsistencyError(
                "Completed evaluation differs from its registered split."
            )
        self._verify_exposure_receipt(record, manifest, membership)

    def _history(self, reservation: EvaluationReservation, manifest: SplitManifest):
        history = self._usage_registry.get_history(
            scope=reservation.scope,
            record_ids=reservation.test_record_ids,
        )
        return find_previously_exposed_test_records(
            manifest=manifest,
            scope=reservation.scope,
            history=history,
        )

    def _resolve_authority(self, request, manifest, contract):
        if self._training_registry is None or self._dataset_registry is None:
            raise DataAccessDeniedError(
                "Authoritative evaluation registry dependencies are unavailable."
            )
        context = manifest.context
        factory = context.factory_id
        run, intent, policy = self._training_registry._evaluation_source(
            factory,
            request.training_run.training_run_id,
        )
        if run != request.training_run or policy != request.policy or not run.execution_complete:
            raise DataAccessDeniedError(
                "Evaluation request differs from registered training authority."
            )
        if not run.eligible_for_final_evaluation:
            raise DataAccessDeniedError("Registered training run is not eligible for evaluation.")
        if request.baseline_candidate_id != run.best_baseline.candidate_id or (
            request.selected_candidate_id != run.best_challenger.candidate_id
        ):
            raise DataAccessDeniedError(
                "Requested candidates differ from the frozen validation ranking."
            )
        contract_hash = calculate_contract_fingerprint(contract)
        if contract_hash != run.provenance.contract_sha256:
            raise DataAccessDeniedError(
                "Evaluation contract content differs from registered training."
            )
        context.validate_dataset_contract(contract)
        canonical = self._split_registry.get_split(factory_id=factory, split_id=manifest.split_id)
        if (
            canonical != manifest
            or DevelopmentSplit.from_manifest(canonical) != run.development_split
        ):
            raise DataAccessDeniedError("Evaluation split differs from the authoritative split.")
        scope = RecordScope(
            factory_id=factory,
            domain=context.domain,
            process=context.process,
            dataset_id=context.dataset_id,
            identity_namespace="production_record",
        )
        membership = self._lineage_registry.get_membership(
            scope=scope,
            dataset_revision_id=manifest.dataset_revision_id,
        )
        dataset = self._dataset_registry.get(
            factory_id=factory,
            dataset_revision_id=manifest.dataset_revision_id,
        )
        membership.validate_artifact(dataset)
        validation = self._split_registry.get_leakage_validation(
            factory_id=factory,
            validation_id=run.provenance.leakage_validation_id,
        )
        if (
            validation.manifest != manifest
            or not validation.eligible_for_training
            or validation.readiness.result.input_artifact != dataset
            or validation.readiness.contract != contract
        ):
            raise DataAccessDeniedError(
                "Protected source does not match current leakage authorization."
            )
        cohort = _ordered_cohort(manifest.test.record_ids, membership)
        authority = SelectionAuthority(
            training_sha256=canonical_record_fingerprint(run),
            intent_sha256=canonical_record_fingerprint(intent),
            policy_sha256=canonical_record_fingerprint(policy),
            contract_sha256=contract_hash,
            split_sha256=calculate_split_fingerprint(canonical, membership),
            membership_sha256=_membership_fingerprint(membership),
            dataset_sha256=canonical_record_fingerprint(dataset),
            cohort_sha256=_cohort_fingerprint(cohort),
            target_name=contract.target.feature.name,
            target_unit=contract.target.feature.unit,
        )
        operation_id = uuid5(NAMESPACE_URL, f"taqamind:wp07:{factory}:{run.training_run_id}")
        if request.authority is not None and (
            request.selection_id != operation_id or request.authority != authority
        ):
            raise DataAccessDeniedError(
                "Frozen selection authority differs from the canonical selection."
            )
        selection = FrozenModelSelection(
            selection_id=operation_id,
            training_run=run,
            policy=policy,
            authority=authority,
            baseline_candidate_id=run.best_baseline.candidate_id,
            selected_candidate_id=run.best_challenger.candidate_id,
        )
        return selection, scope, membership, dataset

    def _check_other_reservations(self, reservation, operation_id):
        factory = reservation.scope.factory_id
        pending = self._operation_path(factory, operation_id).parent
        requested = set(reservation.test_record_ids)
        for record in iter_json_models(pending, OperationRecord):
            existing = record.reservation
            if (
                record.operation_id == operation_id
                or existing.scope != reservation.scope
                or record.phase not in {"reserved", "preflight"}
                or requested.isdisjoint(existing.test_record_ids)
            ):
                continue
            # Probe OS ownership without waiting under the factory lock. When the
            # prior owner is gone, the guarded usage ledger still vetoes a new exposure.
            try:
                with locked_path(self._owner_lock(factory, record.operation_id), timeout_seconds=0):
                    pass
            except (TimeoutError, LockReentrancyError) as exc:
                raise RegistryConflictError(
                    "Protected cohort is reserved by a live evaluation."
                ) from exc

    @contextmanager
    def _evaluation_operation(self, *, selection, manifest, contract):
        canonical, scope, membership, dataset = self._resolve_authority(
            selection, manifest, contract
        )
        factory, operation_id = scope.factory_id, canonical.selection_id
        path = self._operation_path(factory, operation_id)
        with locked_path(self._owner_lock(factory, operation_id)):
            with locked_path(self._factory_lock(factory)):
                prior = self._read_operation(factory, operation_id) if path.is_file() else None
                if prior is not None and (
                    prior.selection.authority != canonical.authority
                    or (selection.authority is not None and selection != prior.selection)
                ):
                    raise DataAccessDeniedError(
                        "Stored frozen selection differs from this authority."
                    )
                if prior is not None and prior.phase == "complete":
                    self._verify_completed(prior, manifest, membership)
                    operation = EvaluationOperation(self, prior, membership, dataset, replay=True)
                else:
                    if prior is not None:
                        canonical = prior.selection
                    reservation = EvaluationReservation.from_selection(
                        scope=scope,
                        selection=canonical,
                        manifest=manifest,
                    )
                    if (
                        prior is not None and prior.phase in {"exposed", "exposed_incomplete"}
                    ) or self._history(reservation, manifest):
                        raise DataAccessDeniedError("Protected records were already exposed.")
                    self._check_other_reservations(reservation, operation_id)
                    record = OperationRecord(
                        selection=canonical, reservation=reservation, phase="reserved"
                    )
                    operation = EvaluationOperation(self, record, membership, dataset)
                    self._save_operation(operation)
                    self._live[reservation.reservation_id] = operation
            primary_error = None
            try:
                yield operation
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                if not operation.replay:
                    try:
                        with locked_path(self._factory_lock(factory)):
                            self._live.pop(operation.reservation.reservation_id, None)
                            latest = self._read_operation(factory, operation_id)
                            if latest.phase != "complete":
                                exposed = latest.exposed_at is not None or bool(
                                    self._history(operation.reservation, manifest)
                                )
                                operation.record = latest
                                self._save_operation(
                                    operation,
                                    phase="exposed_incomplete" if exposed else "failed_unexposed",
                                    failure_type=type(primary_error).__name__
                                    if primary_error
                                    else None,
                                )
                    except Exception as exc:
                        if primary_error is None:
                            raise
                        primary_error.add_note(
                            f"Evaluation reconciliation also failed: {type(exc).__name__}."
                        )

    def _require_live(self, factory, reservation_id):
        owner = self._live.get(reservation_id)
        if (
            owner is None
            or owner.reservation.scope.factory_id != factory
            or owner.owner_thread != get_ident()
        ):
            raise DataAccessDeniedError("No live authorized evaluation owns this reservation.")
        persisted = self._read_operation(factory, owner.record.operation_id)
        if persisted != owner.record:
            raise DataAccessDeniedError("Evaluation operation state changed.")
        return owner

    def _set_preflight(self, operation):
        factory = operation.reservation.scope.factory_id
        with locked_path(self._factory_lock(factory)):
            if self._require_live(
                factory, operation.reservation.reservation_id
            ) is not operation or (operation.record.phase != "reserved"):
                raise DataAccessDeniedError("Evaluation preflight requires the active reservation.")
            self._save_operation(operation, phase="preflight")

    def authorize_materialization(self, reservation, selection, contract):
        factory = reservation.scope.factory_id
        with locked_path(self._factory_lock(factory)):
            owner = self._require_live(factory, reservation.reservation_id)
            manifest = self._split_registry.get_split(
                factory_id=factory, split_id=reservation.split_id
            )
            if (
                owner.reservation != reservation
                or owner.selection != selection
                or owner.record.phase != "preflight"
                or calculate_contract_fingerprint(contract) != selection.authority.contract_sha256
                or reservation.test_record_ids != manifest.test.record_ids
                or self._history(reservation, manifest)
            ):
                raise DataAccessDeniedError("Evaluation materialization is not authorized.")
            return owner.membership, owner.artifact

    def bind_projection(self, reservation, reference):
        factory = reservation.scope.factory_id
        with locked_path(self._factory_lock(factory)):
            owner = self._require_live(factory, reservation.reservation_id)
            if (
                owner.reservation != reservation
                or owner.record.phase != "preflight"
                or owner.projection
            ):
                raise DataAccessDeniedError("Protected projection cannot be replaced.")
            owner.projection = reference

    def authorize_open(self, access):
        factory = access.reservation.scope.factory_id
        with locked_path(self._factory_lock(factory)):
            owner = self._require_live(factory, access.reservation.reservation_id)
            if (
                owner.reservation != access.reservation
                or owner.selection != access.selection
                or owner.projection != access.test
                or owner.record.phase != "preflight"
            ):
                raise DataAccessDeniedError(
                    "Protected stage differs from the authorized projection."
                )

    def mark_test_exposed(self, *, factory_id: UUID, reservation_id: UUID, projection=None) -> None:
        with locked_path(self._factory_lock(factory_id)):
            owner = self._require_live(factory_id, reservation_id)
            reservation = owner.reservation
            if (
                owner.record.phase != "preflight"
                or projection is None
                or projection != owner.projection
            ):
                raise DataAccessDeniedError("Protected opening requires the authorized projection.")
            manifest = self._split_registry.get_split(
                factory_id=factory_id, split_id=reservation.split_id
            )
            if manifest.test.record_ids != reservation.test_record_ids:
                raise DataAccessDeniedError("Protected cohort changed before exposure.")
            membership = self._lineage_registry.get_membership(
                scope=reservation.scope,
                dataset_revision_id=manifest.dataset_revision_id,
            )
            if membership != owner.membership:
                raise DataAccessDeniedError("Protected membership changed before exposure.")
            versions = {item.record_id: item.record_version_id for item in membership.memberships}
            usages = tuple(
                RecordUsage(
                    scope=reservation.scope,
                    record_id=record,
                    record_version_id=versions[record],
                    execution_id=reservation.execution_id,
                    split_id=reservation.split_id,
                    role=RecordUsageRole.PROTECTED_TEST,
                )
                for record in reservation.test_record_ids
            )
            self._usage_registry.record_usage_if_test_unexposed(
                scope=reservation.scope,
                manifest=manifest,
                usages=usages,
            )
            self._save_operation(
                owner,
                phase="exposed",
                exposed_at=datetime.now(UTC),
                projection_sha256=projection.content_sha256,
            )

    def _publish_operation(self, operation, result):
        factory = operation.reservation.scope.factory_id
        with locked_path(self._factory_lock(factory)):
            if self._require_live(factory, operation.reservation.reservation_id) is not operation:
                raise DataAccessDeniedError("Evaluation publication requires the active evaluator.")
            evidence = result.evidence
            if (
                operation.record.phase != "exposed"
                or result.selection != operation.selection
                or result.evaluation_id != operation.record.operation_id
                or evidence is None
                or evidence.reservation_id != operation.reservation.reservation_id
                or evidence.projection_sha256 != operation.record.projection_sha256
                or evidence.exposed_at != operation.record.exposed_at
                or evidence.selection_sha256 != canonical_record_fingerprint(operation.selection)
                or result.split_manifest
                != self._split_registry.get_split(
                    factory_id=factory,
                    split_id=operation.reservation.split_id,
                )
            ):
                raise DataAccessDeniedError(
                    "Evaluation evidence does not match the authorized operation."
                )
            self._verify_exposure_receipt(
                operation.record, result.split_manifest, operation.membership
            )
            self._save_operation(operation, phase="complete", result=result)
            return result

    def register_selection(self, *, factory_id: UUID, selection: FrozenModelSelection) -> None:
        raise DataAccessDeniedError(
            "Register selections through the authorized evaluation operation."
        )

    def reserve_test_access(self, *, factory_id: UUID, reservation: EvaluationReservation):
        raise DataAccessDeniedError(
            "Caller-created reservations cannot authorize a protected read."
        )

    def register_evaluation(
        self, *, factory_id: UUID, reservation_id: UUID, evaluation: FinalEvaluationResult
    ) -> None:
        raise DataAccessDeniedError("Caller-created evaluation records are not authoritative.")

    def _verify_active_training_source(self, previous):
        selection = previous.selection
        if self._training_registry is None or selection.authority is None:
            return False
        run_id = selection.training_run.training_run_id
        factory = previous.split_manifest.context.factory_id
        try:
            run, intent, policy = self._training_registry._evaluation_source(factory, run_id)
        except (RegistryNotFoundError, DataAccessDeniedError):
            return False
        if (
            run != selection.training_run
            or policy != selection.policy
            or canonical_record_fingerprint(run) != selection.authority.training_sha256
            or canonical_record_fingerprint(intent) != selection.authority.intent_sha256
        ):
            raise RegistryConsistencyError(
                "Active model training authority differs from its source evaluation."
            )
        return True

    def _evaluated_record_versions(self, result: FinalEvaluationResult) -> set[UUID]:
        manifest = result.split_manifest
        context = manifest.context
        scope = RecordScope(
            factory_id=context.factory_id,
            domain=context.domain,
            process=context.process,
            dataset_id=context.dataset_id,
            identity_namespace="production_record",
        )
        membership = self._lineage_registry.get_membership(
            scope=scope,
            dataset_revision_id=manifest.dataset_revision_id,
        )
        if _membership_fingerprint(membership) != result.selection.authority.membership_sha256:
            raise RegistryConsistencyError("Historical evaluation membership evidence differs.")
        seen = set(
            manifest.train.record_ids + manifest.validation.record_ids + manifest.test.record_ids
        )
        return {item.record_version_id for item in membership.memberships if item.record_id in seen}

    def get_authoritative_evaluation(self, *, factory_id: UUID, evaluation_id: UUID):
        with locked_path(self._factory_lock(factory_id)):
            path = self._operation_path(factory_id, evaluation_id)
            if not path.is_file():
                raise RegistryNotFoundError("Authoritative evaluation not found.")
            record = self._read_operation(factory_id, evaluation_id)
            if record.phase != "complete" or record.result is None:
                raise RegistryNotFoundError("Authoritative evaluation not completed.")
            manifest = self._split_registry.get_split(
                factory_id=factory_id,
                split_id=record.reservation.split_id,
            )
            membership = self._lineage_registry.get_membership(
                scope=record.reservation.scope,
                dataset_revision_id=manifest.dataset_revision_id,
            )
            self._verify_completed(record, manifest, membership)
            return record.result

    def get_selection(self, *, factory_id: UUID, selection_id: UUID) -> FrozenModelSelection:
        with locked_path(self._factory_lock(factory_id)):
            if self._operation_path(factory_id, selection_id).is_file():
                return self._read_operation(factory_id, selection_id).selection
            path = safe_resolve(self._root, f"{factory_id}/selections/{selection_id}.json")
            if not path.is_file():
                raise RegistryNotFoundError("Frozen selection not found.")
            return load_json_model(path, FrozenModelSelection)

    def get_evaluation(self, *, factory_id: UUID, evaluation_id: UUID) -> FinalEvaluationResult:
        path = self._operation_path(factory_id, evaluation_id)
        if path.is_file():
            return self.get_authoritative_evaluation(
                factory_id=factory_id, evaluation_id=evaluation_id
            )
        with locked_path(self._factory_lock(factory_id)):
            historical = self._evaluation_path(factory_id=factory_id, evaluation_id=evaluation_id)
            if not historical.is_file():
                raise RegistryNotFoundError(f"Evaluation '{evaluation_id}' not found.")
            return load_json_model(historical, FinalEvaluationResult)
