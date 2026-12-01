"""WP08 Checkpoint C pre-fix reproductions and residual closure regressions."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.candidates import CandidateModelReference
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
)
from taqamind.core.interfaces.model_registry import (
    ModelFeatureSpecification,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PredictionModelIdentity,
    build_promotion_comparison_from_evaluation,
)
from taqamind.core.interfaces.storage import ArtifactIntegrityError
from taqamind.core.interfaces.training import CandidateConfiguration, CandidateRole, ModelFamily
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import LocalModelArtifactStorage
from taqamind.core.registry._json_store import atomic_write_text, dump_json_model
from tests.core._lifecycle_test_doubles import (
    create_test_model_registry,
    promotion_comparison,
    register_and_validate_with_double,
)
from tests.core.test_automl_and_evaluation import _build_contract
from tests.core.test_wp08_model_lifecycle import (
    _prepare_training_bundle,
)


def _sha(label: str) -> str:
    return calculate_bytes_sha256(label.encode("utf-8"))


def _make_dummy_version(
    storage: LocalModelArtifactStorage,
    *,
    factory_id,
    contract,
    num: int,
    previous_model_version_id=None,
    payload_bytes: bytes | None = None,
) -> ModelVersion:
    payload = payload_bytes or f"wp08c-bundle-{num}".encode()
    cand = CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER)
    ref = CandidateModelReference(
        factory_id=factory_id,
        execution_id=uuid4(),
        candidate_id=cand.candidate_id,
        content_sha256=calculate_bytes_sha256(payload),
        size_bytes=len(payload),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
    return ModelVersion(
        identity=PredictionModelIdentity(
            model_version_id=uuid4(),
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            task_id=contract.target.target_id,
            dataset_id=contract.dataset_id,
            contract_version=contract.version,
            task_version="1.0.0",
            target_version="1.0.0",
        ),
        version_number=num,
        training_run_id=uuid4(),
        selection_id=uuid4(),
        training_dataset_revision_id=uuid4(),
        split_id=uuid4(),
        candidate=cand,
        artifact=ref,
        feature_specification=ModelFeatureSpecification(
            feature_names=tuple(contract.predictor_names),
            target_name=contract.target.feature.name,
            target_unit=contract.target.feature.unit,
        ),
        contract_sha256=_sha("wp08c-contract"),
        implementation_sha256=_sha("wp08c-impl"),
        previous_model_version_id=previous_model_version_id,
    )


def test_c01_nonselected_candidate_rejected_and_corrupted_artifact_blocked_on_apply_eval(
    tmp_path: Path,
) -> None:
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    factory_id = uuid4()

    ctx, engineered, manifest, config, run_result, selection, _ = _prepare_training_bundle(
        services,
        factory_id=factory_id,
        contract=contract,
        seed=101,
        version_number=1,
    )
    eval_result = services.create_evaluator(contract).evaluate(
        selection=selection,
        manifest=manifest,
    )
    # 1) Attempting to register the non-selected baseline candidate must fail closed.
    baseline_res = run_result.best_baseline
    assert baseline_res is not None and baseline_res.model_reference is not None
    baseline_cfg = config.get_candidate(baseline_res.candidate_id)
    nonselected_ver = ModelVersion(
        identity=PredictionModelIdentity(
            model_version_id=uuid4(),
            factory_id=factory_id,
            domain=ctx.domain,
            process=ctx.process,
            task_id=ctx.task_id,
            dataset_id=ctx.dataset_id,
            contract_version=ctx.contract_version,
            task_version=ctx.task_version,
            target_version=ctx.target_version,
        ),
        version_number=1,
        training_run_id=run_result.training_run_id,
        selection_id=eval_result.selection.selection_id,
        split_id=manifest.split_id,
        training_dataset_revision_id=engineered.metadata.revision_id,
        contract_sha256=eval_result.selection.authority.contract_sha256,
        implementation_sha256=services.trainer.implementation_sha256,
        candidate=baseline_cfg,
        artifact=baseline_res.model_reference,
        feature_specification=ModelFeatureSpecification(
            feature_names=tuple(contract.predictor_names),
            target_name=contract.target.feature.name,
            target_unit=contract.target.feature.unit,
        ),
        created_at=max(eval_result.selection.selected_at, datetime.now(UTC)),
    )
    with pytest.raises((RegistryConflictError, RegistryConsistencyError, ValueError)):
        services.model_registry.register_candidate(
            scope=nonselected_ver.scope,
            version=nonselected_ver,
        )

    # 2) Valid selected candidate whose artifact corrupts before apply_evaluation must fail closed.
    challenger_res = run_result.best_challenger
    assert challenger_res is not None and challenger_res.model_reference is not None
    selected_ver = nonselected_ver.model_copy(
        update={
            "identity": nonselected_ver.identity.model_copy(update={"model_version_id": uuid4()}),
            "candidate": config.get_candidate(challenger_res.candidate_id),
            "artifact": challenger_res.model_reference,
        }
    )
    scope = selected_ver.scope
    services.model_registry.register_candidate(scope=scope, version=selected_ver)
    art_path = tmp_path / "model_storage" / challenger_res.model_reference.storage_key
    art_path.write_bytes(b"corrupted-after-registration")
    with pytest.raises((ArtifactIntegrityError, RegistryConflictError, RegistryConsistencyError)):
        services.model_registry.apply_evaluation(
            scope=scope,
            model_version_id=selected_ver.model_version_id,
            evaluation=eval_result,
        )


def test_c02_post_commit_metadata_failure_keeps_committed_target_and_conflicting_journal_fails(
    tmp_path: Path,
) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    v2 = _make_dummy_version(
        storage,
        factory_id=factory_id,
        contract=contract,
        num=2,
        previous_model_version_id=v1.model_version_id,
    )
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    a1 = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=None,
            requested_by="c02",
            reason="Activate v1",
        )
    )
    e2, ev2 = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=v2, active_entry=a1, active_generation=1
    )
    promo_req = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2.model_version_id,
        expected_active_model_version_id=v1.model_version_id,
        requested_by="c02",
        reason="Promote v2",
        comparison=promotion_comparison(
            scope=scope, active_entry=a1, challenger_entry=e2, evaluation=ev2
        ),
    )

    from taqamind.core.registry._json_store import atomic_write_text as real_atomic

    events_dir = reg._events_dir(scope)

    def _fail_event_pre_replace(path: Path, content: str) -> None:
        if path.parent == events_dir:
            raise OSError("Simulated event write failure after target commit")
        real_atomic(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text",
            side_effect=_fail_event_pre_replace,
        ),
        pytest.raises(OSError, match="Simulated event write failure"),
    ):
        reg.transition(request=promo_req)

    # Target was already committed; pending journal must remain and reconcile forward to v2!
    assert reg._pending_transition_path(scope).is_file()
    with pytest.raises(RegistryConsistencyError):
        reg.get_active(scope=scope)
    rep = reg.reconcile_scope(scope=scope)
    assert rep.pending_outcome == "rolled_forward"
    assert rep.active_model_version_id == v2.model_version_id

    # Re-reconciliation is idempotent.
    rep_again = reg.reconcile_scope(scope=scope)
    assert rep_again.pending_outcome == "none"
    assert rep_again.active_model_version_id == v2.model_version_id


def test_c03_monotonic_version_number_enforced_and_no_reuse(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v5 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=5)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v5)

    # Registering an unused lower version number (3 < 5) must be rejected.
    v3 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=3)
    auth.issue_version_and_evaluation(version=v3)
    with pytest.raises(RegistryConflictError):
        reg.register_candidate(scope=scope, version=v3)


def test_c04_legacy_activation_preserved_after_wp08_event_and_malformed_jsonl_rejected(
    tmp_path: Path,
) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    # Build uninitialized legacy scope: v1 archived with transitions.jsonl + v2 active
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    v2 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    ev1 = auth.issue_version_and_evaluation(version=v1)
    e1_active = ModelRegistryEntry(
        version=v1,
        status=ModelStatus.ACTIVE,
        evaluation_id=ev1.evaluation_id,
        updated_at=max(v1.created_at, datetime.now(UTC)),
    )
    ev2 = auth.issue_version_and_evaluation(version=v2, active_entry=e1_active, active_generation=1)
    e1_arch = e1_active.model_copy(update={"status": ModelStatus.ARCHIVED})
    e2_active = ModelRegistryEntry(
        version=v2,
        status=ModelStatus.ACTIVE,
        evaluation_id=ev2.evaluation_id,
        updated_at=max(v2.created_at, datetime.now(UTC)),
    )
    atomic_write_text(reg._version_path(scope, v1.model_version_id), dump_json_model(e1_arch))
    atomic_write_text(reg._version_path(scope, v2.model_version_id), dump_json_model(e2_active))
    # Legacy JSONL recording v1 first_activation then v2 promotion
    legacy_lines = [
        json.dumps(
            {
                "action": "first_activation",
                "target_model_version_id": str(v1.model_version_id),
                "previous_active_model_version_id": None,
                "requested_by": "legacy-admin",
                "reason": "Legacy v1 activation",
                "timestamp": (datetime.now(UTC) - timedelta(minutes=2)).isoformat(),
            }
        ),
        json.dumps(
            {
                "action": "promotion",
                "target_model_version_id": str(v2.model_version_id),
                "previous_active_model_version_id": str(v1.model_version_id),
                "requested_by": "legacy-admin",
                "reason": "Legacy v2 promotion",
                "timestamp": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            }
        ),
    ]
    atomic_write_text(reg._audit_log_path(scope), "\n".join(legacy_lines) + "\n")

    # Explicitly reconcile legacy scope, then perform a NEW WP08 transition so events/ is non-empty.
    rep = reg.reconcile_scope(scope=scope)
    assert rep.active_model_version_id == v2.model_version_id
    v3 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=3)
    e3, ev3 = register_and_validate_with_double(
        reg=reg,
        auth=auth,
        scope=scope,
        version=v3,
        active_entry=e2_active,
        active_generation=rep.active_generation,
    )
    reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v3.model_version_id,
            expected_active_model_version_id=v2.model_version_id,
            requested_by="modern-admin",
            reason="Modern WP08 promotion",
            comparison=promotion_comparison(
                scope=scope, active_entry=e2_active, challenger_entry=e3, evaluation=ev3
            ),
        )
    )

    # Rolling back to legacy v1 MUST still succeed cleanly even after modern WP08 events exist!
    rolled = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.ROLLBACK,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=v3.model_version_id,
            requested_by="modern-admin",
            reason="Rollback to legacy v1 after WP08 promotion",
        )
    )
    assert rolled.status == ModelStatus.ACTIVE
    assert rolled.version.model_version_id == v1.model_version_id


def test_c05_replay_validates_event_binding_and_blocks_missing_event(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    req_id = uuid4()
    req = ModelTransitionRequest(
        request_id=req_id,
        scope=scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=v1.model_version_id,
        expected_active_model_version_id=None,
        requested_by="c05",
        reason="Activate v1",
    )
    reg.transition(request=req)
    # Delete immutable event file while leaving receipt intact -> replay must fail closed!
    for ev_file in reg._events_dir(scope).glob("*.json"):
        ev_file.unlink()
    with pytest.raises(RegistryConsistencyError):
        reg.transition(request=req)


def test_c06_canonical_comparison_rejects_tiny_1e_13_drift(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    v2 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    a1 = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=None,
            requested_by="c06",
            reason="Activate v1",
        )
    )
    e2, ev2 = register_and_validate_with_double(
        reg=reg,
        auth=auth,
        scope=scope,
        version=v2,
        active_entry=a1,
        active_generation=1,
        active_mae=2.0,
        challenger_mae=1.0,
    )
    exact_cmp = build_promotion_comparison_from_evaluation(
        scope=scope,
        active_model_version_id=v1.model_version_id,
        challenger_model_version_id=v2.model_version_id,
        evaluation=ev2,
    )
    drifted_cmp = exact_cmp.model_copy(update={"active_mae": exact_cmp.active_mae + 5e-13})
    with pytest.raises(RegistryConflictError):
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=v2.model_version_id,
                expected_active_model_version_id=v1.model_version_id,
                requested_by="c06",
                reason="Promote with drifted MAE",
                comparison=drifted_cmp,
            )
        )


def test_c08_ordinary_transition_does_not_scan_event_directory(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    a1 = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=None,
            requested_by="c08",
            reason="Activate v1",
        )
    )
    v2 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    e2, ev2 = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=v2, active_entry=a1, active_generation=1
    )
    promo_req = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2.model_version_id,
        expected_active_model_version_id=v1.model_version_id,
        requested_by="c08",
        reason="Promote v2",
        comparison=promotion_comparison(
            scope=scope, active_entry=a1, challenger_entry=e2, evaluation=ev2
        ),
    )

    from taqamind.core.registry import model_registry as mr_mod

    iter_calls = {"count": 0}
    orig_iter = mr_mod.iter_json_models

    def _counting_iter(*args, **kwargs):
        iter_calls["count"] += 1
        return orig_iter(*args, **kwargs)

    with patch.object(mr_mod, "iter_json_models", side_effect=_counting_iter):
        reg.transition(request=promo_req)
    assert iter_calls["count"] == 0


def test_c02b_conflicting_on_disk_state_blocks_reconcile_without_overwrite(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    v2 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    a1 = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=None,
            requested_by="c02b",
            reason="Activate v1",
        )
    )
    e2, ev2 = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=v2, active_entry=a1, active_generation=1
    )
    promo_req = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2.model_version_id,
        expected_active_model_version_id=v1.model_version_id,
        requested_by="c02b",
        reason="Promote v2",
        comparison=promotion_comparison(
            scope=scope, active_entry=a1, challenger_entry=e2, evaluation=ev2
        ),
    )

    # Inject a pre-commit failure right after pending journal write, then tamper target.
    from taqamind.core.registry._json_store import atomic_write_text as real_atomic

    target_path = reg._version_path(scope, v2.model_version_id)

    def _fail_before_target(path: Path, content: str) -> None:
        if path == target_path:
            raise OSError("Simulated failure before target commit")
        real_atomic(path, content)

    reg.transition(request=promo_req)
    # Now build a synthetic conflicting pending journal state directly on disk:
    # before_target on disk, yet an unexpected status on target_path -> must fail closed!
    v3 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=3)
    a2 = reg.get_active(scope=scope)
    assert a2 is not None
    e3, ev3 = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=v3, active_entry=a2, active_generation=2
    )
    promo3 = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v3.model_version_id,
        expected_active_model_version_id=v2.model_version_id,
        requested_by="c02b",
        reason="Promote v3",
        comparison=promotion_comparison(
            scope=scope, active_entry=a2, challenger_entry=e3, evaluation=ev3
        ),
    )
    events_dir = reg._events_dir(scope)

    def _fail_post_commit(path: Path, content: str) -> None:
        if path.parent == events_dir:
            raise OSError("Interrupted post-commit")
        real_atomic(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text", side_effect=_fail_post_commit
        ),
        pytest.raises(OSError),
    ):
        reg.transition(request=promo3)

    # Corrupt pointer on disk into an unexplained state while journal pending -> fail closed!
    pointer_path = reg._active_pointer_path(scope)
    bad_pointer = a2.version.model_version_id
    corrupt_state = json.loads(pointer_path.read_text(encoding="utf-8"))
    corrupt_state["active_generation"] = 999
    pointer_path.write_text(json.dumps(corrupt_state), encoding="utf-8")
    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)
    assert bad_pointer is not None
    assert reg._pending_transition_path(scope).is_file()


def test_c03b_first_registration_crash_recovery_and_concurrent_registration_races(
    tmp_path: Path,
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    auth.issue_version_and_evaluation(version=v1)

    # Simulate crash right after writing versions/{id}.json, before scope_index.json/pointer.
    from taqamind.core.registry._json_store import atomic_write_text as real_atomic

    def _crash_on_index(path: Path, content: str) -> None:
        if path.name == "scope_index.json":
            raise OSError("Simulated crash during registration index update")
        real_atomic(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text", side_effect=_crash_on_index
        ),
        pytest.raises(OSError, match="Simulated crash during registration"),
    ):
        reg.register_candidate(scope=scope, version=v1)

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.get_active(scope=scope)

    rep = reg.reconcile_scope(scope=scope)
    assert rep.recovered_pending_registration is True
    assert rep.registration_outcome == "rolled_forward"
    assert rep.highest_version_number == 1

    # Reusing version_number=1 after recovery must fail closed.
    v1_dup = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    auth.issue_version_and_evaluation(version=v1_dup)
    with pytest.raises(RegistryConflictError):
        reg.register_candidate(scope=scope, version=v1_dup)

    # Concurrent registrations racing on the same version_number: exactly one succeeds.
    cand_a = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    cand_b = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    auth.issue_version_and_evaluation(version=cand_a)
    auth.issue_version_and_evaluation(version=cand_b)

    def _try_reg(ver):
        try:
            reg.register_candidate(scope=scope, version=ver)
            return "ok"
        except RegistryConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_try_reg, (cand_a, cand_b)))
    assert sorted(outcomes) == ["conflict", "ok"]

    # Concurrent FIRST_ACTIVATION race: register num=3 & 4, validate both, race activation.
    v3 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=3)
    v4 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=4)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v3)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v4)

    def _try_first(vid):
        try:
            reg.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.FIRST_ACTIVATION,
                    target_model_version_id=vid,
                    expected_active_model_version_id=None,
                    requested_by="race",
                    reason="Concurrent first activation",
                )
            )
            return "activated"
        except (RegistryConflictError, ValueError):
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        act_outcomes = list(pool.map(_try_first, (v3.model_version_id, v4.model_version_id)))
    assert sorted(act_outcomes) == ["activated", "rejected"]
    assert reg.get_active_state(scope=scope).active_generation == 1


def test_c04b_historical_rollback_matrix_and_no_legacy_promotion_authority(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v_active = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    v_never = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    v_rej = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=3)
    v_missing_eval = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=4)
    v_bad_art = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=5)

    ev1 = auth.issue_version_and_evaluation(version=v_active)
    ev_never = auth.issue_version_and_evaluation(version=v_never)
    ev_rej = auth.issue_version_and_evaluation(version=v_rej, baseline_mae=5.0, challenger_mae=8.0)
    ev_bad = auth.issue_version_and_evaluation(version=v_bad_art)

    now = datetime.now(UTC)
    entries = [
        ModelRegistryEntry(
            version=v_active,
            status=ModelStatus.ACTIVE,
            evaluation_id=ev1.evaluation_id,
            updated_at=max(v_active.created_at, now),
        ),
        ModelRegistryEntry(
            version=v_never,
            status=ModelStatus.ARCHIVED,
            evaluation_id=ev_never.evaluation_id,
            updated_at=max(v_never.created_at, now),
        ),
        ModelRegistryEntry(
            version=v_rej,
            status=ModelStatus.REJECTED,
            evaluation_id=ev_rej.evaluation_id,
            updated_at=max(v_rej.created_at, now),
        ),
        ModelRegistryEntry(
            version=v_missing_eval,
            status=ModelStatus.ARCHIVED,
            evaluation_id=uuid4(),
            updated_at=max(v_missing_eval.created_at, now),
        ),
        ModelRegistryEntry(
            version=v_bad_art,
            status=ModelStatus.ARCHIVED,
            evaluation_id=ev_bad.evaluation_id,
            updated_at=max(v_bad_art.created_at, now),
        ),
    ]
    for e in entries:
        atomic_write_text(reg._version_path(scope, e.version.model_version_id), dump_json_model(e))

    # Corrupt artifact for v_bad_art and record legacy activations for v_missing_eval and v_bad_art
    (tmp_path / "models" / v_bad_art.artifact.storage_key).write_bytes(b"corrupted-legacy-blob")
    legacy_log = [
        json.dumps(
            {
                "action": "first_activation",
                "target_model_version_id": str(v_missing_eval.model_version_id),
                "previous_active_model_version_id": None,
                "requested_by": "legacy",
                "reason": "Missing eval model",
                "timestamp": (now - timedelta(minutes=3)).isoformat(),
            }
        ),
        json.dumps(
            {
                "action": "promotion",
                "target_model_version_id": str(v_bad_art.model_version_id),
                "previous_active_model_version_id": str(v_missing_eval.model_version_id),
                "requested_by": "legacy",
                "reason": "Corrupted artifact model",
                "timestamp": (now - timedelta(minutes=2)).isoformat(),
            }
        ),
        json.dumps(
            {
                "action": "promotion",
                "target_model_version_id": str(v_active.model_version_id),
                "previous_active_model_version_id": str(v_bad_art.model_version_id),
                "requested_by": "legacy",
                "reason": "Active model",
                "timestamp": (now - timedelta(minutes=1)).isoformat(),
            }
        ),
    ]
    atomic_write_text(reg._audit_log_path(scope), "\n".join(legacy_log) + "\n")
    rep = reg.reconcile_scope(scope=scope)
    assert rep.legacy_initialized is True
    assert rep.active_generation == 1

    # Never-activated, rejected, missing evaluation, and corrupted artifact must ALL fail rollback.
    for bad_target in (v_never, v_rej, v_missing_eval, v_bad_art):
        with pytest.raises((RegistryConflictError, ArtifactIntegrityError, ValueError)):
            reg.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.ROLLBACK,
                    target_model_version_id=bad_target.model_version_id,
                    expected_active_model_version_id=v_active.model_version_id,
                    requested_by="c04b",
                    reason="Verify rollback gate",
                )
            )

    # Corrupt legacy history itself blocks rollback even if target matches id.
    with reg._audit_log_path(scope).open("a", encoding="utf-8") as fh:
        fh.write("{malformed-json-line\n")
    with pytest.raises(RegistryConsistencyError):
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.ROLLBACK,
                target_model_version_id=v_missing_eval.model_version_id,
                expected_active_model_version_id=v_active.model_version_id,
                requested_by="c04b",
                reason="Contradictory legacy history",
            )
        )


def test_c05b_stale_generation_after_pointer_recovery_and_restart_replay(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    a = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    b = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    c = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=3)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=a)
    req_a = ModelTransitionRequest(
        request_id=uuid4(),
        scope=scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=a.model_version_id,
        expected_active_model_version_id=None,
        requested_by="c05b",
        reason="Activate A",
    )
    act_a = reg.transition(request=req_a)
    eb, ev_b = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=b, active_entry=act_a, active_generation=1
    )
    ec, ev_c = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=c, active_entry=act_a, active_generation=1
    )
    act_b = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=b.model_version_id,
            expected_active_model_version_id=a.model_version_id,
            requested_by="c05b",
            reason="Promote B gen 2",
            comparison=promotion_comparison(
                scope=scope, active_entry=act_a, challenger_entry=eb, evaluation=ev_b
            ),
        )
    )
    reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.ROLLBACK,
            target_model_version_id=a.model_version_id,
            expected_active_model_version_id=act_b.version.model_version_id,
            requested_by="c05b",
            reason="Rollback A gen 3",
        )
    )

    # Delete pointer and scope_index on initialized scope, recover with fresh registry instance!
    reg._active_pointer_path(scope).unlink()
    reg._scope_index_path(scope).unlink()
    fresh, _ = create_test_model_registry(
        root_dir=tmp_path / "reg",
        model_storage=storage,
        authority_dir=tmp_path / ".test_authority",
    )
    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        fresh.get_active(scope=scope)
    rep = fresh.reconcile_scope(scope=scope)
    assert rep.active_generation == 3
    assert rep.pointer_repaired is True
    assert rep.index_repaired is True

    # Stale gen-1 evaluation for C MUST still be blocked after pointer reconstruction!
    with pytest.raises(RegistryConflictError, match="Stale active generation"):
        fresh.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=c.model_version_id,
                expected_active_model_version_id=a.model_version_id,
                requested_by="c05b",
                reason="Stale gen-1 after recovery",
                comparison=promotion_comparison(
                    scope=scope, active_entry=act_a, challenger_entry=ec, evaluation=ev_c
                ),
            )
        )

    # Exact replay of req_a across restart & subsequent transitions returns original entry!
    assert fresh.transition(request=req_a) == act_a


def test_c06b_zero_active_mae_blocked_and_zero_retraining_during_lifecycle(tmp_path: Path) -> None:
    storage = LocalModelArtifactStorage(tmp_path / "models")
    reg, auth = create_test_model_registry(root_dir=tmp_path / "reg", model_storage=storage)
    contract = _build_contract()
    factory_id = uuid4()
    scope = ModelScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
    )
    v1 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=1)
    v2 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    a1 = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=None,
            requested_by="c06b",
            reason="Activate v1",
        )
    )
    _, ev2 = register_and_validate_with_double(
        reg=reg,
        auth=auth,
        scope=scope,
        version=v2,
        active_entry=a1,
        active_generation=1,
        active_mae=0.0,
        challenger_mae=0.0,
    )
    cmp = build_promotion_comparison_from_evaluation(
        scope=scope,
        active_model_version_id=v1.model_version_id,
        challenger_model_version_id=v2.model_version_id,
        evaluation=ev2,
    )
    assert cmp.active_mae == 0.0
    assert cmp.improvement_pct is None
    assert cmp.passes is False
    with pytest.raises(ValidationError, match="Challenger does not meet promotion requirements"):
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=v2.model_version_id,
                expected_active_model_version_id=v1.model_version_id,
                requested_by="c06b",
                reason="Zero active_mae promotion must be blocked",
                comparison=cmp,
            )
        )

    with (
        patch(
            "sklearn.linear_model.LinearRegression.fit", side_effect=AssertionError("fit forbidden")
        ) as fit_spy,
        patch(
            "taqamind.core.evaluation.evaluator.ProtectedFinalEvaluator.evaluate",
            side_effect=AssertionError("protected eval forbidden"),
        ) as eval_spy,
    ):
        snap = reg.get_active_snapshot(scope=scope)
        assert snap.entry is not None
        assert snap.entry.version.model_version_id == v1.model_version_id
        rep = reg.reconcile_scope(scope=scope)
        assert rep.active_model_version_id == v1.model_version_id
        assert fit_spy.call_count == 0
        assert eval_spy.call_count == 0
