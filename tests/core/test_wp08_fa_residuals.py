"""WP08 Final Acceptance (FA01/FA02) reproductions and scope-index recovery regressions."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core.interfaces.dataset_registry import RegistryConsistencyError
from taqamind.core.interfaces.model_registry import (
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.registry import LocalModelArtifactStorage
from taqamind.core.registry._json_store import atomic_write_text, dump_json_model, load_json_model
from taqamind.core.registry.model_registry import (
    _PendingRegistrationJournal,
    _PendingTransitionJournal,
    _ScopeIndex,
)
from tests.core._lifecycle_test_doubles import (
    create_test_model_registry,
    promotion_comparison,
    register_and_validate_with_double,
)
from tests.core.test_automl_and_evaluation import _build_contract
from tests.core.test_wp08_c_residuals import _make_dummy_version


def _init_two_version_scope(tmp_path: Path):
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
            requested_by="fa01",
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
        requested_by="fa01",
        reason="Promote v2",
        comparison=promotion_comparison(
            scope=scope, active_entry=a1, challenger_entry=e2, evaluation=ev2
        ),
    )
    return reg, auth, storage, contract, scope, v1, v2, a1, promo_req


def _interrupt_promotion_at_events(
    reg, scope: ModelScope, promo_req: ModelTransitionRequest
) -> None:
    events_dir = reg._events_dir(scope)

    def _fail_on_event(path: Path, content: str) -> None:
        if path.parent == events_dir:
            raise OSError("Simulated crash after target+pointer before event")
        atomic_write_text(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text", side_effect=_fail_on_event
        ),
        pytest.raises(OSError, match="Simulated crash"),
    ):
        reg.transition(request=promo_req)


def _interrupt_promotion_pre_target(
    reg, scope: ModelScope, v2_id, promo_req: ModelTransitionRequest
) -> None:
    target_path = reg._version_path(scope, v2_id)
    pending_path = reg._pending_transition_path(scope)
    saved: dict[str, str] = {}

    def _fail_before_target(path: Path, content: str) -> None:
        if path == target_path:
            saved["marker"] = pending_path.read_text(encoding="utf-8")
            raise OSError("Simulated crash pre-target")
        atomic_write_text(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text",
            side_effect=_fail_before_target,
        ),
        pytest.raises(OSError, match="Simulated crash pre-target"),
    ):
        reg.transition(request=promo_req)
    atomic_write_text(pending_path, saved["marker"])


@pytest.mark.parametrize(
    "tamper_kind",
    [
        "corrupt_json",
        "other_scope",
        "missing_initialized",
        "contradictory_highest_version",
        "contradictory_event_seq",
        "contradictory_activated_ids",
    ],
)
def test_fa01_pending_transition_rejects_invalid_or_missing_scope_index(
    tmp_path: Path, tamper_kind: str
) -> None:
    reg, _, _, _, scope, v1, v2, _, promo_req = _init_two_version_scope(tmp_path)
    _interrupt_promotion_at_events(reg, scope, promo_req)

    idx_path = reg._scope_index_path(scope)
    orig_idx = load_json_model(idx_path, _ScopeIndex)
    orig_raw = idx_path.read_text(encoding="utf-8")

    if tamper_kind == "corrupt_json":
        idx_path.write_text("{corrupt-scope-index", encoding="utf-8")
    elif tamper_kind == "other_scope":
        other = scope.model_copy(update={"factory_id": uuid4()})
        atomic_write_text(idx_path, dump_json_model(orig_idx.model_copy(update={"scope": other})))
    elif tamper_kind == "missing_initialized":
        idx_path.unlink()
    elif tamper_kind == "contradictory_highest_version":
        atomic_write_text(
            idx_path, dump_json_model(orig_idx.model_copy(update={"highest_version_number": 99}))
        )
    elif tamper_kind == "contradictory_event_seq":
        atomic_write_text(
            idx_path, dump_json_model(orig_idx.model_copy(update={"last_event_sequence": 77}))
        )
    elif tamper_kind == "contradictory_activated_ids":
        atomic_write_text(
            idx_path,
            dump_json_model(orig_idx.model_copy(update={"activated_version_ids": (uuid4(),)})),
        )

    before_tamper_raw = idx_path.read_text(encoding="utf-8") if idx_path.is_file() else None
    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)

    # Fail closed without silently overwriting unexplained state!
    if before_tamper_raw is not None:
        assert idx_path.read_text(encoding="utf-8") == before_tamper_raw
    else:
        assert not idx_path.is_file()
    assert reg._pending_transition_path(scope).is_file()
    _ = (v1, v2, orig_raw)


def test_fa01_pending_transition_rejects_after_index_when_target_not_committed(
    tmp_path: Path,
) -> None:
    reg, _, _, _, scope, v1, v2, _, promo_req = _init_two_version_scope(tmp_path)
    _interrupt_promotion_pre_target(reg, scope, v2.model_version_id, promo_req)

    journal = load_json_model(reg._pending_transition_path(scope), _PendingTransitionJournal)
    assert journal.after_index is not None
    idx_path = reg._scope_index_path(scope)
    # Contradiction: target is still VALIDATED, yet index already matches after_index!
    atomic_write_text(idx_path, dump_json_model(journal.after_index))

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)
    assert load_json_model(idx_path, _ScopeIndex) == journal.after_index
    _ = v1


@pytest.mark.parametrize(
    "tamper_kind",
    [
        "corrupt_json",
        "other_scope",
        "missing_subsequent_initialized",
        "after_index_when_version_absent",
        "contradictory_highest_version",
    ],
)
def test_fa01_pending_registration_rejects_contradictory_scope_index(
    tmp_path: Path, tamper_kind: str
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
    v2 = _make_dummy_version(storage, factory_id=factory_id, contract=contract, num=2)
    auth.issue_version_and_evaluation(version=v1)
    auth.issue_version_and_evaluation(version=v2)
    reg.register_candidate(scope=scope, version=v1)

    v2_path = reg._version_path(scope, v2.model_version_id)
    pending_reg_path = reg._pending_registration_path(scope)
    saved_reg: dict[str, str] = {}

    def _fail_before_v2(path: Path, content: str) -> None:
        if path == v2_path:
            saved_reg["marker"] = pending_reg_path.read_text(encoding="utf-8")
            raise OSError("Simulated crash pre version commit")
        atomic_write_text(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text", side_effect=_fail_before_v2
        ),
        pytest.raises(OSError, match="Simulated crash pre version commit"),
    ):
        reg.register_candidate(scope=scope, version=v2)
    atomic_write_text(pending_reg_path, saved_reg["marker"])

    idx_path = reg._scope_index_path(scope)
    journal = load_json_model(reg._pending_registration_path(scope), _PendingRegistrationJournal)

    if tamper_kind == "corrupt_json":
        idx_path.write_text("{bad-json", encoding="utf-8")
    elif tamper_kind == "other_scope":
        other = scope.model_copy(update={"factory_id": uuid4()})
        atomic_write_text(
            idx_path, dump_json_model(journal.before_index.model_copy(update={"scope": other}))
        )
    elif tamper_kind == "missing_subsequent_initialized":
        idx_path.unlink()
    elif tamper_kind == "after_index_when_version_absent":
        atomic_write_text(idx_path, dump_json_model(journal.after_index))
    elif tamper_kind == "contradictory_highest_version":
        atomic_write_text(
            idx_path,
            dump_json_model(journal.before_index.model_copy(update={"highest_version_number": 55})),
        )

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)
    assert reg._pending_registration_path(scope).is_file()


def test_fa01_coexisting_pending_registration_and_transition_fails_closed(tmp_path: Path) -> None:
    reg, auth, storage, contract, scope, _, v2, _, promo_req = _init_two_version_scope(tmp_path)
    _interrupt_promotion_at_events(reg, scope, promo_req)

    # Plant an orphaned .pending_registration.json alongside .pending_transition.json.
    v3 = _make_dummy_version(storage, factory_id=scope.factory_id, contract=contract, num=3)
    auth.issue_version_and_evaluation(version=v3)
    idx = load_json_model(reg._scope_index_path(scope), _ScopeIndex)
    from taqamind.core.interfaces.model_registry import (
        ActiveScopeState,
        ModelRegistryEntry,
        ModelStatus,
    )

    dummy_entry = ModelRegistryEntry(
        version=v3, status=ModelStatus.CANDIDATE, updated_at=datetime.now(UTC)
    )
    bogus_ptr = ActiveScopeState(
        scope=scope,
        initialized=True,
        active_model_version_id=None,
        active_generation=0,
    )
    reg_journal = _PendingRegistrationJournal(
        registration_id=uuid4(),
        scope=scope,
        entry=dummy_entry,
        before_index=idx,
        after_index=idx.model_copy(update={"highest_version_number": 3}),
        before_pointer=bogus_ptr,
        after_pointer=bogus_ptr,
        started_at=datetime.now(UTC),
    )
    atomic_write_text(reg._pending_registration_path(scope), dump_json_model(reg_journal))

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)
    # Neither marker was destructively cleared!
    assert reg._pending_registration_path(scope).is_file()
    assert reg._pending_transition_path(scope).is_file()
    _ = v2


@pytest.mark.parametrize(
    "tamper_kind",
    [
        "corrupt_json",
        "other_scope",
        "contradictory_highest_version",
        "contradictory_event_seq",
        "contradictory_activated_ids",
    ],
)
def test_fa01_unmarked_reconcile_rejects_corrupt_or_contradictory_index(
    tmp_path: Path, tamper_kind: str
) -> None:
    reg, _, _, _, scope, v1, _, _, promo_req = _init_two_version_scope(tmp_path)
    reg.transition(request=promo_req)
    idx_path = reg._scope_index_path(scope)
    orig_idx = load_json_model(idx_path, _ScopeIndex)

    if tamper_kind == "corrupt_json":
        idx_path.write_text("{corrupt", encoding="utf-8")
    elif tamper_kind == "other_scope":
        other = scope.model_copy(update={"factory_id": uuid4()})
        atomic_write_text(idx_path, dump_json_model(orig_idx.model_copy(update={"scope": other})))
    elif tamper_kind == "contradictory_highest_version":
        atomic_write_text(
            idx_path, dump_json_model(orig_idx.model_copy(update={"highest_version_number": 1}))
        )
    elif tamper_kind == "contradictory_event_seq":
        atomic_write_text(
            idx_path, dump_json_model(orig_idx.model_copy(update={"last_event_sequence": 99}))
        )
    elif tamper_kind == "contradictory_activated_ids":
        atomic_write_text(
            idx_path,
            dump_json_model(
                orig_idx.model_copy(
                    update={"activated_version_ids": (v1.model_version_id, uuid4())}
                )
            ),
        )

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)


def test_fa01_pending_transition_journal_index_cross_fields_validated(tmp_path: Path) -> None:
    reg, _, _, _, scope, _, v2, _, promo_req = _init_two_version_scope(tmp_path)
    _interrupt_promotion_at_events(reg, scope, promo_req)

    pending_path = reg._pending_transition_path(scope)
    raw = json.loads(pending_path.read_text(encoding="utf-8"))
    raw["after_index"]["last_event_sequence"] = 999
    pending_path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.reconcile_scope(scope=scope)
    _ = v2


def test_fa01_runtime_read_detects_pointer_vs_index_contradiction(tmp_path: Path) -> None:
    reg, _, _, _, scope, _, _, _, promo_req = _init_two_version_scope(tmp_path)
    reg.transition(request=promo_req)
    idx_path = reg._scope_index_path(scope)
    orig_idx = load_json_model(idx_path, _ScopeIndex)
    atomic_write_text(
        idx_path,
        dump_json_model(
            orig_idx.model_copy(update={"highest_version_number": 1, "last_event_sequence": 0})
        ),
    )

    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.get_active(scope=scope)


def test_fa01_authorized_first_reg_absent_index_and_valid_before_after_succeed(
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
    auth.issue_version_and_evaluation(version=v1)

    # Simulate abrupt pre-version-commit crash leaving .pending_registration.json on disk.
    pending_reg_path = reg._pending_registration_path(scope)
    now = datetime.now(UTC)
    before_idx = _ScopeIndex(scope=scope)
    after_idx = before_idx.model_copy(update={"highest_version_number": 1, "updated_at": now})
    from taqamind.core.interfaces.model_registry import (
        ActiveScopeState,
        ModelRegistryEntry,
        ModelStatus,
    )

    before_ptr = ActiveScopeState(
        scope=scope,
        initialized=False,
        active_model_version_id=None,
        active_generation=0,
        activation_id=None,
    )
    after_ptr = ActiveScopeState(
        scope=scope,
        initialized=True,
        active_model_version_id=None,
        active_generation=0,
        activation_id=None,
        updated_at=now,
    )
    entry1 = ModelRegistryEntry(
        version=v1,
        status=ModelStatus.CANDIDATE,
        updated_at=now,
    )
    reg_journal = _PendingRegistrationJournal(
        registration_id=uuid4(),
        scope=scope,
        entry=entry1,
        before_index=before_idx,
        after_index=after_idx,
        before_pointer=before_ptr,
        after_pointer=after_ptr,
        started_at=now,
    )
    atomic_write_text(pending_reg_path, dump_json_model(reg_journal))

    assert not reg._scope_index_path(scope).is_file()
    rep = reg.reconcile_scope(scope=scope)
    assert rep.recovered_pending_registration is True
    assert rep.registration_outcome == "rolled_back"
    assert rep.highest_version_number == 0

    # Register v1, activate, promote v2 interrupting post-commit while index == before_index.
    register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
    a1 = reg.transition(
        request=ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1.model_version_id,
            expected_active_model_version_id=None,
            requested_by="fa01",
            reason="Activate v1",
        )
    )
    v2 = _make_dummy_version(
        storage,
        factory_id=factory_id,
        contract=contract,
        num=2,
        previous_model_version_id=v1.model_version_id,
    )
    e2, ev2 = register_and_validate_with_double(
        reg=reg, auth=auth, scope=scope, version=v2, active_entry=a1, active_generation=1
    )
    promo = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2.model_version_id,
        expected_active_model_version_id=v1.model_version_id,
        requested_by="fa01",
        reason="Promote v2",
        comparison=promotion_comparison(
            scope=scope, active_entry=a1, challenger_entry=e2, evaluation=ev2
        ),
    )
    _interrupt_promotion_at_events(reg, scope, promo)
    rep2 = reg.reconcile_scope(scope=scope)
    assert rep2.pending_outcome == "rolled_forward"
    assert rep2.active_model_version_id == v2.model_version_id
    assert reg.transition(request=promo).version.model_version_id == v2.model_version_id


def _snapshot_scope_files(scope_dir: Path) -> dict[str, bytes]:
    """Capture byte-for-byte authoritative scope files excluding registry.lock."""
    snap: dict[str, bytes] = {}
    for path in sorted(scope_dir.rglob("*")):
        if path.is_file() and path.name != "registry.lock":
            snap[path.relative_to(scope_dir).as_posix()] = path.read_bytes()
    return snap


@pytest.mark.parametrize(
    "tamper_kind",
    [
        "corrupt_json",
        "contradictory_event_seq",
        "other_scope",
        "contradictory_highest_version",
        "contradictory_activated_ids",
    ],
)
def test_gate_b_missing_pointer_with_invalid_index_mutates_zero_persistent_state(
    tmp_path: Path, tamper_kind: str
) -> None:
    from sklearn.linear_model import LinearRegression

    from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator

    reg, _, _, _, scope, v1, _, _, promo_req = _init_two_version_scope(tmp_path)
    reg.transition(request=promo_req)

    pointer_path = reg._active_pointer_path(scope)
    idx_path = reg._scope_index_path(scope)
    orig_idx = load_json_model(idx_path, _ScopeIndex)

    pointer_path.unlink()
    if tamper_kind == "corrupt_json":
        idx_path.write_text("{corrupt-json", encoding="utf-8")
    elif tamper_kind == "contradictory_event_seq":
        atomic_write_text(
            idx_path, dump_json_model(orig_idx.model_copy(update={"last_event_sequence": 99}))
        )
    elif tamper_kind == "other_scope":
        other = scope.model_copy(update={"factory_id": uuid4()})
        atomic_write_text(idx_path, dump_json_model(orig_idx.model_copy(update={"scope": other})))
    elif tamper_kind == "contradictory_highest_version":
        atomic_write_text(
            idx_path, dump_json_model(orig_idx.model_copy(update={"highest_version_number": 77}))
        )
    elif tamper_kind == "contradictory_activated_ids":
        atomic_write_text(
            idx_path,
            dump_json_model(
                orig_idx.model_copy(
                    update={"activated_version_ids": (v1.model_version_id, uuid4())}
                )
            ),
        )

    scope_dir = reg._scope_dir(scope)
    before_files = _snapshot_scope_files(scope_dir)
    assert "active_pointer.json" not in before_files

    with (
        patch.object(LinearRegression, "fit", side_effect=AssertionError("fit!")) as fit_spy,
        patch.object(
            ProtectedFinalEvaluator, "evaluate", side_effect=AssertionError("eval!")
        ) as eval_spy,
    ):
        with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
            reg.reconcile_scope(scope=scope)
        assert fit_spy.call_count == 0
        assert eval_spy.call_count == 0

    after_files = _snapshot_scope_files(scope_dir)
    assert not pointer_path.exists()
    assert after_files == before_files
    assert not reg._pending_registration_path(scope).exists()
    assert not reg._pending_transition_path(scope).exists()


def test_gate_b_interrupted_repair_and_valid_missing_pointer_reconstruction(
    tmp_path: Path,
) -> None:
    from sklearn.linear_model import LinearRegression

    from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator

    reg, _, _, _, scope, v1, v2, _, promo_req = _init_two_version_scope(tmp_path)
    reg.transition(request=promo_req)

    pointer_path = reg._active_pointer_path(scope)
    idx_path = reg._scope_index_path(scope)
    pointer_path.unlink()
    idx_path.unlink()

    # Interrupt reconcile_scope right after writing pointer, before writing scope_index.json.
    def _fail_on_index_repair(path: Path, content: str) -> None:
        if path == idx_path:
            raise OSError("Simulated interruption between pointer and index repair")
        atomic_write_text(path, content)

    with (
        patch(
            "taqamind.core.registry.model_registry.atomic_write_text",
            side_effect=_fail_on_index_repair,
        ),
        patch.object(LinearRegression, "fit", side_effect=AssertionError("fit!")) as fit_spy,
        patch.object(
            ProtectedFinalEvaluator, "evaluate", side_effect=AssertionError("eval!")
        ) as eval_spy,
        pytest.raises(OSError, match="Simulated interruption"),
    ):
        reg.reconcile_scope(scope=scope)

    assert pointer_path.exists()
    assert not idx_path.exists()
    with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
        reg.get_active(scope=scope)

    # Subsequent valid reconcile completes index repair while preserving generation and v1..v2.
    with (
        patch.object(LinearRegression, "fit", side_effect=AssertionError("fit!")) as fit_spy2,
        patch.object(
            ProtectedFinalEvaluator, "evaluate", side_effect=AssertionError("eval!")
        ) as eval_spy2,
    ):
        rep1 = reg.reconcile_scope(scope=scope)
        rep2 = reg.reconcile_scope(scope=scope)
        replay = reg.transition(request=promo_req)
        assert fit_spy.call_count == 0 and eval_spy.call_count == 0
        assert fit_spy2.call_count == 0 and eval_spy2.call_count == 0

    assert rep1.active_model_version_id == v2.model_version_id
    assert rep1.active_generation == 2
    assert rep1.highest_version_number == 2
    assert rep1.event_count == 2
    assert rep1.index_repaired is True
    assert rep2.active_generation == 2
    assert rep2.pointer_repaired is False
    assert rep2.index_repaired is False
    assert replay.version.model_version_id == v2.model_version_id
    idx_final = load_json_model(idx_path, _ScopeIndex)
    assert idx_final.highest_version_number == 2
    assert idx_final.last_event_sequence == 2
    assert set(idx_final.activated_version_ids) == {v1.model_version_id, v2.model_version_id}
