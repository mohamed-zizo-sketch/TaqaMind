"""Core P1.7 local TrainingRegistry and EvaluationRegistry implementations."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    candidate_implementation_fingerprint,
    current_execution_fingerprint,
)
from taqamind.core.contracts.dataset import DatasetContract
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
)
from taqamind.core.interfaces.execution_policy import xgboost_available
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.model_registry import ModelRegistry, ModelScope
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
    find_previously_exposed_test_records,
)
from taqamind.core.registry._concurrency import locked_path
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
    contract_sha256: SHA256Digest | None = None
    policy_minimum_improvement_pct: float | None = Field(default=None, gt=0, le=100)
    policy_maximum_test_mae: float | None = Field(default=None, gt=0)
    implementation_sha256: SHA256Digest | None = None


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
                )
                for xgb_cap in (False, True)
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

        # 5) Candidate artifact existence & SHA-256 verification.
        self._validate_candidate_artifacts(factory_id=key.factory_id, result=result)

    def _validate_legacy_or_published_triple_locked(
        self,
        *,
        factory_id: UUID,
        result_path: Path,
        result: TrainingRunResult,
    ) -> None:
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
        self._validate_candidate_artifacts(factory_id=factory_id, result=result)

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
    ) -> None:
        if intent.context.factory_id != factory_id:
            raise RegistryScopeError("Training intent factory scope mismatch.")
        path = self._intent_path(factory_id=factory_id, execution_id=intent.context.execution_id)
        prov_path = self._intent_provenance_path(
            factory_id=factory_id, execution_id=intent.context.execution_id
        )
        new_prov: _IntentProvenanceRecord | None = None
        if contract is not None or policy is not None or implementation_sha256 is not None:
            new_prov = _IntentProvenanceRecord(
                execution_id=intent.context.execution_id,
                contract_sha256=(
                    calculate_contract_fingerprint(contract) if contract is not None else None
                ),
                policy_minimum_improvement_pct=(
                    policy.minimum_improvement_pct if policy is not None else None
                ),
                policy_maximum_test_mae=(policy.maximum_test_mae if policy is not None else None),
                implementation_sha256=implementation_sha256,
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
            self._validate_legacy_or_published_triple_locked(
                factory_id=factory_id,
                result_path=path,
                result=result,
            )
            return result


class LocalEvaluationRegistry(EvaluationRegistry):
    """JSON-backed protected evaluation reservation and result registry."""

    def __init__(
        self,
        *,
        root_dir: Path,
        split_registry: SplitRegistry,
        usage_registry: GuardedRecordUsageRegistry,
        lineage_registry: RecordLineageRegistry,
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._split_registry = split_registry
        self._usage_registry = usage_registry
        self._lineage_registry = lineage_registry

    def _factory_lock(self, factory_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/.evaluation_registry.lock")

    def _selection_path(self, *, factory_id: UUID, selection_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/selections/{selection_id}.json")

    def _reservation_path(self, *, factory_id: UUID, reservation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/reservations/{reservation_id}.json")

    def _exposed_marker_path(self, *, factory_id: UUID, reservation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/exposed/{reservation_id}.json")

    def _evaluation_path(self, *, factory_id: UUID, evaluation_id: UUID) -> Path:
        return safe_resolve(self._root, f"{factory_id}/evaluations/{evaluation_id}.json")

    def register_selection(
        self,
        *,
        factory_id: UUID,
        selection: FrozenModelSelection,
    ) -> None:
        if selection.training_run.development_split.context.factory_id != factory_id:
            raise RegistryScopeError("Selection factory scope mismatch.")
        path = self._selection_path(factory_id=factory_id, selection_id=selection.selection_id)
        with locked_path(self._factory_lock(factory_id)):
            if path.exists():
                existing = load_json_model(path, FrozenModelSelection)
                if existing != selection:
                    raise RegistryConflictError(
                        "Conflicting FrozenModelSelection for existing selection_id."
                    )
                return
            atomic_write_text(path, dump_json_model(selection))

    def reserve_test_access(
        self,
        *,
        factory_id: UUID,
        reservation: EvaluationReservation,
    ) -> EvaluationReservation:
        if reservation.scope.factory_id != factory_id:
            raise RegistryScopeError("Reservation factory scope mismatch.")

        res_dir = safe_resolve(self._root, f"{factory_id}/reservations")
        with locked_path(self._factory_lock(factory_id)):
            manifest = self._split_registry.get_split(
                factory_id=factory_id,
                split_id=reservation.split_id,
            )
            history = self._usage_registry.get_history(
                scope=reservation.scope,
                record_ids=reservation.test_record_ids,
            )
            exposed = find_previously_exposed_test_records(
                manifest=manifest,
                scope=reservation.scope,
                history=history,
            )
            if exposed:
                raise DataAccessDeniedError(
                    f"Protected test records already exposed in prior ML history: {exposed}"
                )

            requested = set(reservation.test_record_ids)
            for existing in iter_json_models(res_dir, EvaluationReservation):
                if existing.scope == reservation.scope and (
                    set(existing.test_record_ids) & requested
                ):
                    raise RegistryConflictError(
                        "Protected test records already reserved by another evaluation."
                    )

            path = self._reservation_path(
                factory_id=factory_id,
                reservation_id=reservation.reservation_id,
            )
            atomic_write_text(path, dump_json_model(reservation))
            return reservation

    def mark_test_exposed(
        self,
        *,
        factory_id: UUID,
        reservation_id: UUID,
    ) -> None:
        res_path = self._reservation_path(factory_id=factory_id, reservation_id=reservation_id)
        marker = self._exposed_marker_path(factory_id=factory_id, reservation_id=reservation_id)
        with locked_path(self._factory_lock(factory_id)):
            if not res_path.exists():
                raise RegistryNotFoundError(f"Reservation '{reservation_id}' not found.")
            reservation = load_json_model(res_path, EvaluationReservation)

            if marker.exists():
                raise DataAccessDeniedError(
                    "Protected test reservation was already exposed (single-use only)."
                )
            manifest = self._split_registry.get_split(
                factory_id=factory_id,
                split_id=reservation.split_id,
            )
            membership = self._lineage_registry.get_membership(
                scope=reservation.scope,
                dataset_revision_id=manifest.dataset_revision_id,
            )
            versions = {item.record_id: item.record_version_id for item in membership.memberships}
            missing_ids = [
                rec_id for rec_id in reservation.test_record_ids if rec_id not in versions
            ]
            if missing_ids:
                raise RegistryConsistencyError(
                    "Protected test reservation references record_id(s) absent from dataset "
                    f"membership: {missing_ids[:10]}"
                )
            usages = tuple(
                RecordUsage(
                    scope=reservation.scope,
                    record_id=rec_id,
                    record_version_id=versions[rec_id],
                    execution_id=reservation.execution_id,
                    split_id=reservation.split_id,
                    role=RecordUsageRole.PROTECTED_TEST,
                )
                for rec_id in reservation.test_record_ids
            )
            # Persist conservative PROTECTED_TEST exposure BEFORE writing marker; never erase
            # exposure evidence if marker write or subsequent evaluation fails.
            self._usage_registry.record_usage_if_test_unexposed(
                scope=reservation.scope, manifest=manifest, usages=usages
            )
            atomic_write_text(
                marker,
                json.dumps({"reservation_id": str(reservation_id), "exposed": True}),
            )

    def register_evaluation(
        self,
        *,
        factory_id: UUID,
        reservation_id: UUID,
        evaluation: FinalEvaluationResult,
    ) -> None:
        if evaluation.split_manifest.context.factory_id != factory_id:
            raise RegistryScopeError("Evaluation factory scope mismatch.")
        res_path = self._reservation_path(factory_id=factory_id, reservation_id=reservation_id)
        eval_path = self._evaluation_path(
            factory_id=factory_id,
            evaluation_id=evaluation.evaluation_id,
        )
        with locked_path(self._factory_lock(factory_id)):
            if not res_path.exists():
                raise RegistryNotFoundError(f"Reservation '{reservation_id}' not found.")
            reservation = load_json_model(res_path, EvaluationReservation)
            if evaluation.split_manifest.split_id != reservation.split_id:
                raise RegistryConflictError(
                    "FinalEvaluationResult split_id does not match reservation."
                )
            if evaluation.selection.selection_id != reservation.selection_id:
                raise RegistryConflictError(
                    "FinalEvaluationResult selection_id does not match reservation."
                )
            if evaluation.split_manifest.context.execution_id != reservation.execution_id:
                raise RegistryConflictError(
                    "FinalEvaluationResult execution_id does not match reservation."
                )

            if eval_path.exists():
                existing = load_json_model(eval_path, FinalEvaluationResult)
                if existing != evaluation:
                    raise RegistryConflictError(
                        "Conflicting FinalEvaluationResult for existing evaluation_id."
                    )
                return
            atomic_write_text(eval_path, dump_json_model(evaluation))

    def get_evaluation(
        self,
        *,
        factory_id: UUID,
        evaluation_id: UUID,
    ) -> FinalEvaluationResult:
        eval_path = self._evaluation_path(factory_id=factory_id, evaluation_id=evaluation_id)
        with locked_path(self._factory_lock(factory_id)):
            if not eval_path.exists():
                raise RegistryNotFoundError(f"Evaluation '{evaluation_id}' not found.")
            return load_json_model(eval_path, FinalEvaluationResult)
