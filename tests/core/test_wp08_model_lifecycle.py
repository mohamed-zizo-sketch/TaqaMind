"""WP08 regression suite: authoritative model lifecycle management."""

from __future__ import annotations

import json
import multiprocessing
import os
import pickle
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from taqamind.core.contracts.dataset import DatasetPurpose
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import (
    AcceptancePolicy,
    FinalEvaluationResult,
    FrozenModelSelection,
)
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.model_registry import (
    ModelFeatureSpecification,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PredictionModelIdentity,
    PromotionComparison,
)
from taqamind.core.interfaces.prediction import PredictionStatus
from taqamind.core.interfaces.splitting import SplitConfiguration, SplitStrategy
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    RegressionMetric,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
)
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import LocalModelArtifactStorage, LocalModelRegistry
from taqamind.core.registry._json_store import dump_json_model, fsync_directory
from tests.core._lifecycle_test_doubles import _sha
from tests.core.test_automl_and_evaluation import _build_contract
from tests.core.test_model_registry_and_prediction import (
    _ingest_through_engineered,
    _train_and_evaluate_model,
)


def _make_unregistered_version(
    *,
    services: CorePlatformServices,
    factory_id: UUID,
    contract,
    seed: int,
    version_number: int,
    previous_model_version_id: UUID | None = None,
) -> tuple[ModelVersion, FinalEvaluationResult]:
    validated = _train_and_evaluate_model(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=seed,
        previous_model_version_id=previous_model_version_id,
    )
    eval_result = services.evaluation_registry.get_authoritative_evaluation(
        factory_id=factory_id,
        evaluation_id=validated.evaluation_id,
    )
    assert eval_result is not None
    ver = validated.version.model_copy(
        update={
            "identity": validated.version.identity.model_copy(update={"model_version_id": uuid4()}),
            "version_number": version_number,
        }
    )
    return ver, eval_result


def _prepare_training_bundle(
    services: CorePlatformServices,
    *,
    factory_id: UUID,
    contract,
    seed: int,
    version_number: int,
    previous_model_version_id: UUID | None = None,
    noise_offset: float = 0.0,
):
    """Ingest, split, train, and register result without running protected final evaluation."""
    t0 = datetime.now(UTC) - timedelta(hours=2) + timedelta(minutes=version_number)
    ctx = PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=uuid4(),
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=DatasetPurpose.TRAINING,
        created_at=t0,
    )
    offset = 100 * version_number
    lines = ["run_id,lot_id,run_ts,planned_mass_kg,line_code,scrap_kg"]
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    for idx in range(36):
        lot = f"LOT_{offset + idx // 2:04d}"
        ts = (base_ts + timedelta(hours=offset + idx)).isoformat()
        mass = 100.0 + (idx % 7) * 50.0
        line = "L1" if idx % 2 == 0 else "L2"
        bias = noise_offset if idx % 3 == 0 else -noise_offset * 0.5
        scrap = round(0.05 * mass + (12.0 if line == "L2" else 2.0) + bias, 3)
        lines.append(f"R{offset + idx:04d},{lot},{ts},{mass},{line},{scrap}")
    engineered = _ingest_through_engineered(
        services,
        ctx=ctx,
        contract=contract,
        csv_payload=("\n".join(lines) + "\n").encode("utf-8"),
    )
    readiness = services.readiness_checker.assess(
        context=ctx, artifact=engineered, contract=contract
    )
    readiness.require_split_eligibility()
    manifest = services.splitter.split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.GROUP_TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=seed,
            justification="WP08 split.",
        ),
    )
    services.split_registry.register_split(factory_id=factory_id, manifest=manifest)
    leakage = services.leakage_validator.validate(readiness=readiness, manifest=manifest)
    leakage.require_training_eligibility()
    services.split_registry.register_leakage_validation(factory_id=factory_id, validation=leakage)
    auth = services.split_registry.issue_training_authorization(
        factory_id=factory_id,
        validation_id=leakage.validation_id,
    )
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        maximum_test_mae=25.0,
        justification="WP08 lifecycle policy.",
        created_at=ctx.created_at - timedelta(minutes=1),
    )
    config = TrainingConfiguration(
        random_seed=seed,
        candidates=(
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER),
        ),
        justification="WP08 training config.",
    )
    intent = TrainingIntent(
        context=ctx,
        mode=TrainingMode.INITIAL if previous_model_version_id is None else TrainingMode.RETRAINING,
        requested_by="wp08-test",
        reason="WP08 lifecycle regression test.",
        previous_model_version_id=previous_model_version_id,
    )
    services.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent,
        contract=contract,
        policy=policy,
        implementation_sha256=services.trainer.implementation_sha256,
    )
    run_result = services.trainer.train(
        authorization=auth,
        contract=contract,
        configuration=config,
        policy=policy,
    )
    record_scope = RecordScope(
        factory_id=factory_id,
        domain=ctx.domain,
        process=ctx.process,
        dataset_id=ctx.dataset_id,
        identity_namespace="production_record",
    )
    membership = services.lineage_registry.get_membership(
        scope=record_scope,
        dataset_revision_id=manifest.dataset_revision_id,
    )
    reuse_key = TrainingReuseKey.from_intent(
        intent=intent,
        dataset_content_sha256=engineered.reference.content_sha256,
        contract_sha256=calculate_contract_fingerprint(contract),
        split_sha256=calculate_split_fingerprint(manifest, membership),
        training_configuration_sha256=services.trainer.configuration_fingerprint(config, policy),
        implementation_sha256=services.trainer.implementation_sha256,
    )
    services.training_registry.register_result(
        factory_id=factory_id,
        key=reuse_key,
        result=run_result,
    )
    selection = FrozenModelSelection.from_training_run(training_run=run_result, policy=policy)
    return ctx, engineered, manifest, config, run_result, selection, reuse_key


def _register_and_validate_next(
    services: CorePlatformServices,
    *,
    factory_id: UUID,
    contract,
    seed: int,
    version_number: int,
    previous_model_version_id: UUID | None = None,
    noise_offset: float = 0.0,
) -> tuple[ModelRegistryEntry, FinalEvaluationResult]:
    ctx, engineered, manifest, config, run_result, selection, _ = _prepare_training_bundle(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=seed,
        version_number=version_number,
        previous_model_version_id=previous_model_version_id,
        noise_offset=noise_offset,
    )
    eval_result = services.create_evaluator(contract).evaluate(
        selection=selection,
        manifest=manifest,
    )
    challenger = run_result.best_challenger
    assert challenger is not None and challenger.model_reference is not None
    identity = PredictionModelIdentity(
        model_version_id=uuid4(),
        factory_id=factory_id,
        domain=ctx.domain,
        process=ctx.process,
        task_id=ctx.task_id,
        dataset_id=ctx.dataset_id,
        contract_version=ctx.contract_version,
        task_version=ctx.task_version,
        target_version=ctx.target_version,
    )
    version = ModelVersion(
        identity=identity,
        version_number=version_number,
        training_run_id=run_result.training_run_id,
        selection_id=eval_result.selection.selection_id,
        split_id=manifest.split_id,
        training_dataset_revision_id=engineered.metadata.revision_id,
        contract_sha256=calculate_contract_fingerprint(contract),
        implementation_sha256=services.trainer.implementation_sha256,
        candidate=config.get_candidate(challenger.candidate_id),
        artifact=challenger.model_reference,
        feature_specification=ModelFeatureSpecification(
            feature_names=tuple(contract.predictor_names),
            target_name=contract.target.feature.name,
            target_unit=contract.target.feature.unit,
        ),
        previous_model_version_id=previous_model_version_id,
        created_at=max(eval_result.selection.selected_at, datetime.now(UTC)),
    )
    scope = ModelScope.from_identity(identity)
    services.model_registry.register_candidate(scope=scope, version=version)
    validated = services.model_registry.apply_evaluation(
        scope=scope,
        model_version_id=version.model_version_id,
        evaluation=eval_result,
    )
    return validated, eval_result


def _promo_comparison_from_eval(
    *,
    scope: ModelScope,
    active_model_version_id: UUID,
    challenger_model_version_id: UUID,
    eval_result: FinalEvaluationResult,
) -> PromotionComparison:
    assert eval_result.evidence is not None
    assert eval_result.evidence.active.result is not None
    active_mae = eval_result.evidence.active.result.get_metric(RegressionMetric.MAE)
    challenger_mae = eval_result.selected_result.get_metric(RegressionMetric.MAE)
    assert active_mae is not None and challenger_mae is not None
    return PromotionComparison(
        scope=scope,
        active_model_version_id=active_model_version_id,
        challenger_model_version_id=challenger_model_version_id,
        evaluation_dataset_revision_id=eval_result.split_manifest.dataset_revision_id,
        evaluation_record_ids=eval_result.selected_result.record_ids,
        metric=RegressionMetric.MAE,
        active_mae=active_mae,
        challenger_mae=challenger_mae,
        minimum_improvement_pct=eval_result.selection.policy.minimum_improvement_pct,
    )


def _subprocess_crash_transition(
    root_dir: str,
    scope_json: str,
    request_json: str,
    crash_stage: str,
) -> None:
    """Spawn target that simulates sudden process kill mid-transition."""
    services = CorePlatformServices.create_local(Path(root_dir))
    _ = ModelScope.model_validate_json(scope_json)
    request = ModelTransitionRequest.model_validate_json(request_json)
    from taqamind.core.registry import model_registry as mr_mod

    orig_atomic = mr_mod.atomic_write_text

    def _crash_atomic(path: Path, content: str, *, fsync: bool = True) -> None:
        if crash_stage == "after_journal" and path.name == "active_pointer.json":
            os._exit(73)
        if crash_stage == "before_target_active" and path.parent.name == "versions":
            payload = json.loads(content)
            if payload.get("status") == "active":
                os._exit(74)
        orig_atomic(path, content, fsync=fsync)
        if crash_stage == "after_target_active" and path.parent.name == "versions":
            payload = json.loads(content)
            if payload.get("status") == "active":
                os._exit(75)

    mr_mod.atomic_write_text = _crash_atomic
    services.model_registry.transition(request=request)


def _subprocess_promote_worker(
    root_dir: str,
    scope_json: str,
    request_json: str,
    barrier_q,
    result_q,
) -> None:
    try:
        services = CorePlatformServices.create_local(Path(root_dir))
        _ = ModelScope.model_validate_json(scope_json)
        request = ModelTransitionRequest.model_validate_json(request_json)
        barrier_q.get(timeout=15.0)
        entry = services.model_registry.transition(request=request)
        result_q.put(("promoted", str(entry.version.model_version_id)))
    except (
        RegistryConflictError,
        RegistryConsistencyError,
        ValueError,
        DataAccessDeniedError,
    ) as exc:
        result_q.put(("rejected", f"{type(exc).__name__}:{exc}"))
    except BaseException as exc:  # pragma: no cover
        result_q.put(("error", f"{type(exc).__name__}:{exc}"))


def test_lc01_fail_closed_without_authority_dependencies(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    registry = LocalModelRegistry(root_dir=tmp_path / "reg", model_storage=storage)
    services = CorePlatformServices.create_local(tmp_path / "real")
    contract = _build_contract()
    factory_id = uuid4()
    v1, _ = _make_unregistered_version(
        services=services,
        factory_id=factory_id,
        contract=contract,
        seed=42,
        version_number=1,
    )
    payload = b"dummy-model-payload"
    ref = v1.artifact.model_copy(
        update={
            "factory_id": factory_id,
            "content_sha256": _sha("dummy-model-payload"),
            "size_bytes": len(payload),
        }
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
    isolated_ver = v1.model_copy(update={"artifact": ref})
    with pytest.raises((RegistryConsistencyError, DataAccessDeniedError)):
        registry.register_candidate(scope=isolated_ver.scope, version=isolated_ver)


def test_lc02_forged_evaluation_and_duplicate_version_number_rejected(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, eval_v1 = _register_and_validate_next(
        services, factory_id=factory_id, contract=contract, seed=42, version_number=1
    )
    scope = v1.version.scope

    dup_version = v1.version.model_copy(
        update={
            "identity": v1.version.identity.model_copy(update={"model_version_id": uuid4()}),
        }
    )
    with pytest.raises(RegistryConflictError):
        services.model_registry.register_candidate(scope=scope, version=dup_version)

    v2_ver = v1.version.model_copy(
        update={
            "identity": v1.version.identity.model_copy(update={"model_version_id": uuid4()}),
            "version_number": 2,
        }
    )
    services.model_registry.register_candidate(scope=scope, version=v2_ver)
    forged_eval = FinalEvaluationResult(
        evaluation_id=uuid4(),
        selection=eval_v1.selection,
        split_manifest=eval_v1.split_manifest,
        baseline_result=eval_v1.baseline_result,
        selected_result=eval_v1.selected_result,
        timing=eval_v1.timing,
        evidence=eval_v1.evidence,
    )
    with pytest.raises(
        (
            RegistryConflictError,
            RegistryConsistencyError,
            RegistryNotFoundError,
            DataAccessDeniedError,
            ValueError,
        )
    ):
        services.model_registry.apply_evaluation(
            scope=scope,
            model_version_id=v2_ver.model_version_id,
            evaluation=forged_eval,
        )


def test_lc03_forged_promotion_comparison_rejected_and_server_derived_accepted(
    tmp_path: Path,
) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    # Train v1 with residual noise so challenger v2 beats v1 genuinely under WP07 evaluation.
    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=42,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )

    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=43,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )

    forged_cmp = PromotionComparison(
        scope=scope,
        active_model_version_id=v1.version.model_version_id,
        challenger_model_version_id=v2.version.model_version_id,
        evaluation_dataset_revision_id=uuid4(),
        evaluation_record_ids=(uuid4(),),
        metric=RegressionMetric.MAE,
        active_mae=999.0,
        challenger_mae=0.001,
        minimum_improvement_pct=1.0,
    )
    with pytest.raises((RegistryConflictError, RegistryConsistencyError, ValueError)):
        services.model_registry.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=v2.version.model_version_id,
                expected_active_model_version_id=v1.version.model_version_id,
                requested_by="admin",
                reason="Attempt forged comparison promotion",
                comparison=forged_cmp,
            )
        )

    active_v2 = services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v2.version.model_version_id,
            expected_active_model_version_id=v1.version.model_version_id,
            requested_by="admin",
            reason="Promote v2 from authoritative evaluation",
            comparison=_promo_comparison_from_eval(
                scope=scope,
                active_model_version_id=v1.version.model_version_id,
                challenger_model_version_id=v2.version.model_version_id,
                eval_result=eval_v2,
            ),
        )
    )
    assert active_v2.status == ModelStatus.ACTIVE


def test_lc05_true_aba_stale_generation_comparison_rejected(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    a, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=11,
        version_number=1,
        noise_offset=6.0,
    )
    scope = a.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=a.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate A (gen 1)",
        )
    )

    b, eval_b = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=12,
        version_number=2,
        previous_model_version_id=a.version.model_version_id,
    )
    c, eval_c = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=13,
        version_number=3,
        previous_model_version_id=a.version.model_version_id,
    )
    assert eval_b.evidence is not None and eval_c.evidence is not None
    assert eval_b.evidence.active.active_generation == 1
    assert eval_c.evidence.active.active_generation == 1

    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=b.version.model_version_id,
            expected_active_model_version_id=a.version.model_version_id,
            requested_by="admin",
            reason="Promote B (gen 2)",
            comparison=_promo_comparison_from_eval(
                scope=scope,
                active_model_version_id=a.version.model_version_id,
                challenger_model_version_id=b.version.model_version_id,
                eval_result=eval_b,
            ),
        )
    )
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.ROLLBACK,
            target_model_version_id=a.version.model_version_id,
            expected_active_model_version_id=b.version.model_version_id,
            requested_by="admin",
            reason="Rollback to A (gen 3)",
        )
    )

    with pytest.raises((RegistryConflictError, RegistryConsistencyError)):
        services.model_registry.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=c.version.model_version_id,
                expected_active_model_version_id=a.version.model_version_id,
                requested_by="admin",
                reason="Stale gen-1 promotion over gen-3 A",
                comparison=_promo_comparison_from_eval(
                    scope=scope,
                    active_model_version_id=a.version.model_version_id,
                    challenger_model_version_id=c.version.model_version_id,
                    eval_result=eval_c,
                ),
            )
        )


def test_lc06_rollback_requires_activation_history_and_integrity(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=21,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )
    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=22,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )
    never_active, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=23,
        version_number=3,
        previous_model_version_id=v1.version.model_version_id,
    )
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v2.version.model_version_id,
            expected_active_model_version_id=v1.version.model_version_id,
            requested_by="admin",
            reason="Promote v2",
            comparison=_promo_comparison_from_eval(
                scope=scope,
                active_model_version_id=v1.version.model_version_id,
                challenger_model_version_id=v2.version.model_version_id,
                eval_result=eval_v2,
            ),
        )
    )

    ver_path = services.model_registry._version_path(scope, never_active.version.model_version_id)
    archived_never = never_active.model_copy(
        update={"status": ModelStatus.ARCHIVED, "updated_at": datetime.now(UTC)}
    )
    ver_path.write_text(dump_json_model(archived_never), encoding="utf-8")
    with pytest.raises((RegistryConflictError, RegistryConsistencyError, ValueError)):
        services.model_registry.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.ROLLBACK,
                target_model_version_id=never_active.version.model_version_id,
                expected_active_model_version_id=v2.version.model_version_id,
                requested_by="admin",
                reason="Illegal rollback to never-activated version",
            )
        )


def test_lc04_lc13_active_pointer_o1_tamper_and_reconcile(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services, factory_id=factory_id, contract=contract, seed=31, version_number=1
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )
    pointer_path = services.model_registry._active_pointer_path(scope)
    assert pointer_path.exists()

    pointer_path.unlink()
    with pytest.raises(RegistryConsistencyError):
        services.model_registry.get_active(scope=scope)

    report = services.model_registry.reconcile_scope(scope=scope)
    assert report.active_model_version_id == v1.version.model_version_id
    assert services.model_registry.get_active(scope=scope).version.model_version_id == (
        v1.version.model_version_id
    )


def test_lc07_pending_transition_post_replace_flush_and_subprocess_crash(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=41,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )
    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=42,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )

    promo_req = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2.version.model_version_id,
        expected_active_model_version_id=v1.version.model_version_id,
        requested_by="admin",
        reason="Post-replace flush failure recovery",
        comparison=_promo_comparison_from_eval(
            scope=scope,
            active_model_version_id=v1.version.model_version_id,
            challenger_model_version_id=v2.version.model_version_id,
            eval_result=eval_v2,
        ),
    )
    target_path = services.model_registry._version_path(scope, v2.version.model_version_id)
    fsync_calls = {"n": 0}

    def _fail_second_versions_fsync(directory: Path) -> None:
        # Windows may use the extended-length prefix only on the write path.
        # Match the actual directory while preserving the second-flush failure.
        if directory.samefile(target_path.parent):
            fsync_calls["n"] += 1
            if fsync_calls["n"] == 2:
                raise OSError("Simulated dir fsync failure")
        fsync_directory(directory)

    with (
        patch(
            "taqamind.core.registry._json_store.fsync_directory",
            side_effect=_fail_second_versions_fsync,
        ),
        pytest.raises(OSError, match="Simulated dir fsync failure"),
    ):
        services.model_registry.transition(request=promo_req)
    assert fsync_calls["n"] == 2

    with pytest.raises(RegistryConsistencyError):
        services.model_registry.get_active(scope=scope)

    reconcile = services.model_registry.reconcile_scope(scope=scope)
    assert reconcile.active_model_version_id == v2.version.model_version_id
    assert services.model_registry.get_active(scope=scope).version.model_version_id == (
        v2.version.model_version_id
    )

    rollback_req = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.ROLLBACK,
        target_model_version_id=v1.version.model_version_id,
        expected_active_model_version_id=v2.version.model_version_id,
        requested_by="admin",
        reason="Subprocess kill during rollback",
    )
    ctx = multiprocessing.get_context("spawn")
    proc = ctx.Process(
        target=_subprocess_crash_transition,
        args=(
            str(tmp_path),
            scope.model_dump_json(),
            rollback_req.model_dump_json(),
            "after_target_active",
        ),
    )
    proc.start()
    proc.join(timeout=30.0)
    assert proc.exitcode == 75

    with pytest.raises(RegistryConsistencyError):
        services.model_registry.get_active(scope=scope)
    reconcile2 = services.model_registry.reconcile_scope(scope=scope)
    assert reconcile2.active_model_version_id == v1.version.model_version_id


def test_lc08_immutable_transition_records_and_idempotency(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=51,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    req1_id = uuid4()
    req1 = ModelTransitionRequest(
        request_id=req1_id,
        scope=scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=v1.version.model_version_id,
        expected_active_model_version_id=None,
        requested_by="admin",
        reason="Idempotent activate",
    )
    first = services.model_registry.transition(request=req1)
    replay = services.model_registry.transition(request=req1)
    assert replay == first
    assert len(services.model_registry.list_transitions(scope=scope)) == 1

    with pytest.raises(RegistryConflictError):
        services.model_registry.transition(
            request=req1.model_copy(update={"reason": "Conflicting reason"})
        )

    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=52,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v2.version.model_version_id,
            expected_active_model_version_id=v1.version.model_version_id,
            requested_by="admin",
            reason="Promote v2",
            comparison=_promo_comparison_from_eval(
                scope=scope,
                active_model_version_id=v1.version.model_version_id,
                challenger_model_version_id=v2.version.model_version_id,
                eval_result=eval_v2,
            ),
        )
    )
    assert services.model_registry.transition(request=req1) == first
    history = services.model_registry.list_transitions(scope=scope)
    assert len(history) == 2
    assert history[0].new_active_generation == 1
    assert history[1].new_active_generation == 2


def test_lc09_prediction_engine_validates_bundle_and_pins_active_snapshot(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=61,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )
    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=62,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )

    pred_ctx = PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=uuid4(),
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=DatasetPurpose.PREDICTION,
        model_version_id=v1.version.model_version_id,
    )
    pred_csv = (
        b"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
        b"P01,LOT_P01,2026-08-01T00:00:00+00:00,200.0,L1\n"
    )
    pred_eng = _ingest_through_engineered(
        services,
        ctx=pred_ctx,
        contract=contract,
        csv_payload=pred_csv,
    )

    # Concurrent promotion mid-predict leaves the in-flight execution pinned to v1.
    from taqamind.core.prediction import prediction_engine as pe_mod

    orig_bundle_pred = pe_mod.bundle_prediction
    flipped = {"done": False}

    def _promote_mid_predict(*args, **kwargs):
        if not flipped["done"]:
            flipped["done"] = True
            services.model_registry.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.PROMOTION,
                    target_model_version_id=v2.version.model_version_id,
                    expected_active_model_version_id=v1.version.model_version_id,
                    requested_by="admin",
                    reason="Concurrent promotion during predict",
                    comparison=_promo_comparison_from_eval(
                        scope=scope,
                        active_model_version_id=v1.version.model_version_id,
                        challenger_model_version_id=v2.version.model_version_id,
                        eval_result=eval_v2,
                    ),
                )
            )
        return orig_bundle_pred(*args, **kwargs)

    with patch(
        "taqamind.core.prediction.prediction_engine.bundle_prediction",
        side_effect=_promote_mid_predict,
    ):
        res = services.prediction_engine.predict(
            context=pred_ctx,
            artifact=pred_eng,
            contract=contract,
            model=v1.version.identity,
        )
    assert res.status == PredictionStatus.SUCCEEDED
    assert res.model.model_version_id == v1.version.model_version_id

    # Now active is v2; requesting inactive v1 must fail closed.
    with pytest.raises((DataAccessDeniedError, ValueError)):
        services.prediction_engine.predict(
            context=pred_ctx,
            artifact=pred_eng,
            contract=contract,
            model=v1.version.identity,
        )

    # Invalid pickled bundle matching hash/size must still fail bundle structure validation.
    bad_payload = pickle.dumps({"not_a_valid_bundle": True})
    art_path = tmp_path / "model_storage" / v2.version.artifact.storage_key
    art_path.write_bytes(bad_payload)
    bad_ref = v2.version.artifact.model_copy(
        update={
            "content_sha256": calculate_bytes_sha256(bad_payload),
            "size_bytes": len(bad_payload),
        }
    )
    tampered_entry = services.model_registry.get(
        scope=scope,
        model_version_id=v2.version.model_version_id,
    )
    tampered_entry = tampered_entry.model_copy(
        update={"version": tampered_entry.version.model_copy(update={"artifact": bad_ref})}
    )
    services.model_registry._version_path(scope, v2.version.model_version_id).write_text(
        dump_json_model(tampered_entry),
        encoding="utf-8",
    )
    pred_ctx_v2 = pred_ctx.model_copy(update={"model_version_id": v2.version.model_version_id})
    with pytest.raises((RegistryConsistencyError, DataAccessDeniedError, ValueError)):
        services.prediction_engine.predict(
            context=pred_ctx_v2,
            artifact=pred_eng,
            contract=contract,
            model=v2.version.identity,
        )


def test_lc10_wp07_evaluator_detects_active_generation_change_across_aba(tmp_path: Path) -> None:
    services = CorePlatformServices.create_local(tmp_path / "svc")
    contract = _build_contract()
    factory_id = uuid4()
    a, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=71,
        version_number=1,
        noise_offset=6.0,
    )
    scope = a.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=a.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate A",
        )
    )
    b, eval_b = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=72,
        version_number=2,
        previous_model_version_id=a.version.model_version_id,
    )
    _, _, manifest_c, _, _, selection_c, _ = _prepare_training_bundle(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=73,
        version_number=3,
        previous_model_version_id=a.version.model_version_id,
    )

    evaluator = services.create_evaluator(contract)
    called = {"flipped": False}
    orig_open = evaluator._test_data_provider.open_test

    def _aba_during_eval(*, access):
        if not called["flipped"]:
            called["flipped"] = True
            services.model_registry.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.PROMOTION,
                    target_model_version_id=b.version.model_version_id,
                    expected_active_model_version_id=a.version.model_version_id,
                    requested_by="admin",
                    reason="Concurrent promote B",
                    comparison=_promo_comparison_from_eval(
                        scope=scope,
                        active_model_version_id=a.version.model_version_id,
                        challenger_model_version_id=b.version.model_version_id,
                        eval_result=eval_b,
                    ),
                )
            )
            services.model_registry.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.ROLLBACK,
                    target_model_version_id=a.version.model_version_id,
                    expected_active_model_version_id=b.version.model_version_id,
                    requested_by="admin",
                    reason="Concurrent rollback A",
                )
            )
        return orig_open(access=access)

    with patch.object(evaluator._test_data_provider, "open_test", side_effect=_aba_during_eval):
        eval_c = evaluator.evaluate(selection=selection_c, manifest=manifest_c)

    assert eval_c.evidence is not None
    assert eval_c.evidence.active.unavailable_reason == "STALE_ACTIVE_MODEL"
    assert eval_c.evidence.active.result is None


def test_lc11_concurrent_multiprocess_promotions_single_winner_and_generation(
    tmp_path: Path,
) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=81,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )
    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=82,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )
    v3, eval_v3 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=83,
        version_number=3,
        previous_model_version_id=v1.version.model_version_id,
    )

    ctx = multiprocessing.get_context("spawn")
    barrier_q = ctx.Queue()
    result_q = ctx.Queue()
    reqs = [
        ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=target.version.model_version_id,
            expected_active_model_version_id=v1.version.model_version_id,
            requested_by="mp-worker",
            reason=f"Promote {target.version.version_number}",
            comparison=_promo_comparison_from_eval(
                scope=scope,
                active_model_version_id=v1.version.model_version_id,
                challenger_model_version_id=target.version.model_version_id,
                eval_result=ev,
            ),
        )
        for target, ev in ((v2, eval_v2), (v3, eval_v3))
    ]
    procs = [
        ctx.Process(
            target=_subprocess_promote_worker,
            args=(
                str(tmp_path),
                scope.model_dump_json(),
                req.model_dump_json(),
                barrier_q,
                result_q,
            ),
        )
        for req in reqs
    ]
    for proc in procs:
        proc.start()
    for _ in procs:
        barrier_q.put("go")
    outcomes = [result_q.get(timeout=30.0) for _ in procs]
    for proc in procs:
        proc.join(timeout=30.0)
        assert proc.exitcode == 0

    statuses = [status for status, _ in outcomes]
    assert statuses.count("promoted") == 1, outcomes
    assert statuses.count("rejected") == 1, outcomes
    state = services.model_registry.get_active_state(scope=scope)
    assert state.active_generation == 2


def test_lc12_concurrent_retraining_registration_and_transition_no_deadlock(
    tmp_path: Path,
) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    v1, _ = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=91,
        version_number=1,
        noise_offset=6.0,
    )
    scope = v1.version.scope
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="admin",
            reason="Activate v1",
        )
    )
    v2, eval_v2 = _register_and_validate_next(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=92,
        version_number=2,
        previous_model_version_id=v1.version.model_version_id,
    )
    _, _, manifest3, config3, run_result3, _, key3 = _prepare_training_bundle(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=93,
        version_number=3,
        previous_model_version_id=v1.version.model_version_id,
    )

    def _do_promote():
        return services.model_registry.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=v2.version.model_version_id,
                expected_active_model_version_id=v1.version.model_version_id,
                requested_by="admin",
                reason="Concurrent promote during retraining query",
                comparison=_promo_comparison_from_eval(
                    scope=scope,
                    active_model_version_id=v1.version.model_version_id,
                    challenger_model_version_id=v2.version.model_version_id,
                    eval_result=eval_v2,
                ),
            )
        )

    def _do_retrain_lookup():
        # Exercises .training_registry.lock -> model_registry.get(v1) concurrently with transition.
        services.training_registry.register_result(
            factory_id=factory_id,
            key=key3,
            result=run_result3,
        )
        return services.training_registry.find_reusable_result(key=key3)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_promo = pool.submit(_do_promote)
        f_reg = pool.submit(_do_retrain_lookup)
        promo_entry = f_promo.result(timeout=15.0)
        retrain_res = f_reg.result(timeout=15.0)
    assert promo_entry.status == ModelStatus.ACTIVE
    assert retrain_res is not None
    assert retrain_res.training_run_id == run_result3.training_run_id
    assert config3 is not None and manifest3 is not None
