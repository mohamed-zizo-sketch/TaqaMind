"""Verify immutable training inputs and reuse provenance before replay."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.automl.candidate_preprocessing import (
    current_execution_fingerprint,
)
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.candidates import TrainingRunResult
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import (
    AcceptancePolicy,
)
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.core.interfaces.training import DevelopmentSplit
from taqamind.core.interfaces.training_registry import (
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    calculate_contract_fingerprint,
    calculate_current_configuration_fingerprint,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
    canonical_record_fingerprint,
)
from taqamind.core.registry._json_store import (
    load_json_model,
)

if TYPE_CHECKING:
    from .training_registry import LocalTrainingRegistry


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


def validate_training_reuse(
    registry: LocalTrainingRegistry,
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
    intent_path = registry._intent_path(factory_id=key.factory_id, execution_id=ctx.execution_id)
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
    if key.mode == TrainingMode.RETRAINING and registry._model_registry is not None:
        assert key.previous_model_version_id is not None
        model_scope = ModelScope(
            factory_id=key.factory_id,
            domain=key.domain,
            process=key.process,
            task_id=key.task_id,
        )
        try:
            prev_entry = registry._model_registry.get(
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
    if registry._dataset_registry is None:
        raise RegistryConsistencyError(
            "MISSING_PROVENANCE_DEPENDENCY: dataset_registry is required to verify "
            "dataset_content_sha256."
        )
    try:
        dataset_artifact = registry._dataset_registry.get(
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
    if registry._split_registry is None or registry._lineage_registry is None:
        raise RegistryConsistencyError(
            "MISSING_PROVENANCE_DEPENDENCY: split_registry and lineage_registry are "
            "required to verify split_sha256 from SplitManifest."
        )
    try:
        manifest = registry._split_registry.get_split(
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
        identity_namespace=registry._identity_namespace,
    )
    try:
        membership = registry._lineage_registry.get_membership(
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
    intent_prov_path = registry._intent_provenance_path(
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
    if run_prov is not None and hasattr(registry._split_registry, "get_leakage_validation"):
        try:
            leakage_validation = registry._split_registry.get_leakage_validation(
                factory_id=key.factory_id,
                validation_id=run_prov.leakage_validation_id,
            )
        except RegistryNotFoundError as exc:
            raise RegistryConflictError(
                f"Referenced leakage validation '{run_prov.leakage_validation_id}' "
                f"not found in split_registry: {exc}"
            ) from exc
    elif hasattr(registry._split_registry, "find_leakage_validation_for_split"):
        leakage_validation = registry._split_registry.find_leakage_validation_for_split(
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
    registry._validate_candidate_artifacts(factory_id=key.factory_id, result=result)
