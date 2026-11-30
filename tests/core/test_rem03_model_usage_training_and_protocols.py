"""REM-03 regression suite — Model Lifecycle (REM03-D), Record Usage (REM03-E),
Training Reuse Integrity (REM03-F), and Unified Registry Trust Protocols (REM03-G).
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from taqamind.core.automl.training_registry import (
    LocalEvaluationRegistry,
    LocalTrainingRegistry,
)
from taqamind.core.contracts.dataset import DatasetContract, PredictionContext
from taqamind.core.contracts.enums import (
    ConfirmationStatus,
    DatasetPurpose,
    DataType,
    FeatureAvailability,
    FeatureOrigin,
    FeatureRole,
    MissingValuePolicy,
    PipelineStage,
    TargetKind,
    TaskType,
)
from taqamind.core.contracts.feature import FeatureConstraints, FeatureContract
from taqamind.core.contracts.target import TargetConfirmation, TargetContract, TargetDefinition
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactFormat,
    ArtifactReference,
    AuthoritativeBatchLineageRegistry,
    CandidateConfiguration,
    CandidateModelReference,
    CandidateResult,
    CandidateRole,
    CandidateStatus,
    DataAccessDeniedError,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMembershipManifest,
    DatasetMetadata,
    DatasetRecordMembership,
    DatasetState,
    DevelopmentSplit,
    EvaluationReservation,
    ExecutionError,
    FingerprintFormat,
    ModelFeatureSpecification,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PipelineContext,
    PredictionModelIdentity,
    PredictionObservationRegistry,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchResult,
    RecordMatchStatus,
    RecordScope,
    RecordUsage,
    RecordUsageRole,
    RecordVersion,
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryScopeError,
    RegressionMetric,
    SplitConfiguration,
    SplitManifest,
    SplitPartition,
    SplitRole,
    SplitStrategy,
    StageTiming,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    TrainingRunResult,
    TransformationRecord,
    ValidationMetric,
    calculate_bytes_sha256,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
)
from taqamind.core.interfaces.model_registry import ModelRegistryEntry, PromotionComparison
from taqamind.core.lineage import (
    LocalRecordLineageRegistry,
    RecordMembershipBuilder,
    ScopeLineageInventory,
)
from taqamind.core.prediction import CorePredictionEngine, LocalActiveModelProvider
from taqamind.core.registry import (
    LocalDatasetArtifactStorage,
    LocalDatasetRegistry,
    LocalModelArtifactStorage,
    LocalModelRegistry,
)
from taqamind.core.registry._json_store import atomic_write_text, dump_json_model
from taqamind.core.splitting.split_registry import LocalRecordUsageRegistry, LocalSplitRegistry


def _sha(label: str) -> str:
    return sha256(label.encode("utf-8")).hexdigest()


def _make_model_version(
    model_storage: LocalModelArtifactStorage,
    *,
    factory_id: UUID,
    num: int,
    task_id: str = "waste_target",
) -> ModelVersion:
    payload = f"rem03-bundle-{num}".encode()
    cand = CandidateConfiguration(family="ridge", role=CandidateRole.CHALLENGER)
    ref = CandidateModelReference(
        factory_id=factory_id,
        execution_id=uuid4(),
        candidate_id=cand.candidate_id,
        content_sha256=calculate_bytes_sha256(payload),
        size_bytes=len(payload),
    )
    model_storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
    return ModelVersion(
        identity=PredictionModelIdentity(
            model_version_id=uuid4(),
            factory_id=factory_id,
            domain="textile",
            process="weaving",
            task_id=task_id,
            dataset_id="rem03_ds",
            contract_version="1.0.0",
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
            feature_names=("qty",), target_name="waste"
        ),
        contract_sha256=_sha("contract"),
        implementation_sha256=_sha("impl"),
    )


def _mark_status(
    reg: LocalModelRegistry,
    scope: ModelScope,
    entry: ModelRegistryEntry,
    status: ModelStatus,
) -> None:
    updated = ModelRegistryEntry(
        version=entry.version,
        status=status,
        evaluation_id=uuid4(),
        updated_at=datetime.now(UTC),
    )
    atomic_write_text(
        reg._version_path(scope, entry.version.model_version_id),
        dump_json_model(updated),
    )


def _promo_request(
    scope: ModelScope, *, active_id: UUID, target_id: UUID
) -> ModelTransitionRequest:
    return ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=target_id,
        expected_active_model_version_id=active_id,
        requested_by="admin",
        reason="Promote challenger",
        comparison=PromotionComparison(
            scope=scope,
            active_model_version_id=active_id,
            challenger_model_version_id=target_id,
            evaluation_dataset_revision_id=uuid4(),
            evaluation_record_ids=(uuid4(),),
            metric=RegressionMetric.MAE,
            active_mae=2.0,
            challenger_mae=1.0,
            minimum_improvement_pct=1.0,
        ),
    )


# ---------------------------------------------------------------------------
# REM03-D — Model Registry Lifecycle Integrity & Failure Injection
# ---------------------------------------------------------------------------


class TestModelRegistryLifecycleIntegrity:
    """Verify atomic transitions, double-fault rollback, reader locking, and recovery gating."""

    def test_first_activation_promotion_rollback_and_rejected_model_blocked(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        reg = LocalModelRegistry(root_dir=tmp_path / "reg", model_storage=model_storage)
        scope = ModelScope(
            factory_id=factory_id, domain="textile", process="weaving", task_id="waste_target"
        )
        v1 = _make_model_version(model_storage, factory_id=factory_id, num=1)
        v2 = _make_model_version(model_storage, factory_id=factory_id, num=2)
        v_rej = _make_model_version(model_storage, factory_id=factory_id, num=3)
        e1 = reg.register_candidate(scope=scope, version=v1)
        e2 = reg.register_candidate(scope=scope, version=v2)
        e_rej = reg.register_candidate(scope=scope, version=v_rej)
        _mark_status(reg, scope, e1, ModelStatus.VALIDATED)
        _mark_status(reg, scope, e2, ModelStatus.VALIDATED)
        _mark_status(reg, scope, e_rej, ModelStatus.REJECTED)

        # Rejected model cannot be activated.
        with pytest.raises(ValueError, match="invalid lifecycle status"):
            reg.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.FIRST_ACTIVATION,
                    target_model_version_id=v_rej.model_version_id,
                    expected_active_model_version_id=None,
                    requested_by="admin",
                    reason="Illegal activation",
                )
            )
        assert reg.get_active(scope=scope) is None

        # First activation -> Promotion -> Rollback.
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=v1.model_version_id,
                expected_active_model_version_id=None,
                requested_by="admin",
                reason="Activate v1",
            )
        )
        active = reg.get_active(scope=scope)
        assert active is not None and active.version.model_version_id == v1.model_version_id

        reg.transition(
            request=_promo_request(
                scope, active_id=v1.model_version_id, target_id=v2.model_version_id
            )
        )
        active = reg.get_active(scope=scope)
        assert active is not None and active.version.model_version_id == v2.model_version_id
        assert reg.get(scope=scope, model_version_id=v1.model_version_id).status == (
            ModelStatus.ARCHIVED
        )

        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.ROLLBACK,
                target_model_version_id=v1.model_version_id,
                expected_active_model_version_id=v2.model_version_id,
                requested_by="admin",
                reason="Rollback to v1",
            )
        )
        active = reg.get_active(scope=scope)
        assert active is not None and active.version.model_version_id == v1.model_version_id
        audit_lines = reg._audit_log_path(scope).read_text(encoding="utf-8").strip().splitlines()
        assert len(audit_lines) == 3

    def test_failure_injection_on_first_activation_target_active_audit_and_recovery_marker(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        reg = LocalModelRegistry(root_dir=tmp_path / "reg", model_storage=model_storage)
        scope = ModelScope(
            factory_id=factory_id, domain="textile", process="weaving", task_id="waste_target"
        )
        v1 = _make_model_version(model_storage, factory_id=factory_id, num=1)
        v2 = _make_model_version(model_storage, factory_id=factory_id, num=2)
        e1 = reg.register_candidate(scope=scope, version=v1)
        e2 = reg.register_candidate(scope=scope, version=v2)
        _mark_status(reg, scope, e1, ModelStatus.VALIDATED)
        _mark_status(reg, scope, e2, ModelStatus.VALIDATED)

        real_atomic = atomic_write_text
        v1_path = reg._version_path(scope, v1.model_version_id)
        v2_path = reg._version_path(scope, v2.model_version_id)
        audit_path = reg._audit_log_path(scope)

        # 1) Failed first activation never exposes an unapproved active model.
        def _fail_audit_once(path: Path, content: str) -> None:
            if path == audit_path:
                raise OSError("Audit write failed on first activation")
            real_atomic(path, content)

        with (
            patch(
                "taqamind.core.registry.model_registry.atomic_write_text",
                side_effect=_fail_audit_once,
            ),
            pytest.raises(OSError, match="Audit write failed"),
        ):
            reg.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.FIRST_ACTIVATION,
                    target_model_version_id=v1.model_version_id,
                    expected_active_model_version_id=None,
                    requested_by="admin",
                    reason="Activate v1",
                )
            )
        assert reg.get_active(scope=scope) is None
        assert not audit_path.exists()

        # Succeed first activation of v1 cleanly.
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=v1.model_version_id,
                expected_active_model_version_id=None,
                requested_by="admin",
                reason="Activate v1",
            )
        )
        audit_before = audit_path.read_text(encoding="utf-8")

        # 2) Persistent target_path failure (WP03-F04 double-fault repro) still restores v1 ACTIVE!
        def _always_fail_target(path: Path, content: str) -> None:
            if path == v2_path:
                raise OSError("Persistent disk full on target")
            real_atomic(path, content)

        with (
            patch(
                "taqamind.core.registry.model_registry.atomic_write_text",
                side_effect=_always_fail_target,
            ),
            pytest.raises(OSError, match="Persistent disk full"),
        ):
            reg.transition(
                request=_promo_request(
                    scope, active_id=v1.model_version_id, target_id=v2.model_version_id
                )
            )
        active = reg.get_active(scope=scope)
        assert active is not None and active.version.model_version_id == v1.model_version_id
        assert reg.get(scope=scope, model_version_id=v2.model_version_id).status == (
            ModelStatus.VALIDATED
        )
        assert audit_path.read_text(encoding="utf-8") == audit_before

        # 3) Failure on previous-active write leaves state completely untouched.
        def _fail_active_write(path: Path, content: str) -> None:
            if path == v1_path:
                raise OSError("Previous active write failed")
            real_atomic(path, content)

        with (
            patch(
                "taqamind.core.registry.model_registry.atomic_write_text",
                side_effect=_fail_active_write,
            ),
            pytest.raises(OSError, match="Previous active write failed"),
        ):
            reg.transition(
                request=_promo_request(
                    scope, active_id=v1.model_version_id, target_id=v2.model_version_id
                )
            )
        active = reg.get_active(scope=scope)
        assert active is not None and active.version.model_version_id == v1.model_version_id

        # 4) Failure on audit log rolls back BOTH v1 and v2 and leaves audit log unchanged.
        with (
            patch(
                "taqamind.core.registry.model_registry.atomic_write_text",
                side_effect=_fail_audit_once,
            ),
            pytest.raises(OSError, match="Audit write failed"),
        ):
            reg.transition(
                request=_promo_request(
                    scope, active_id=v1.model_version_id, target_id=v2.model_version_id
                )
            )
        active = reg.get_active(scope=scope)
        assert active is not None and active.version.model_version_id == v1.model_version_id
        assert reg.get(scope=scope, model_version_id=v2.model_version_id).status == (
            ModelStatus.VALIDATED
        )
        assert audit_path.read_text(encoding="utf-8") == audit_before

        # 5) Reopening fresh registry after interrupted transition fails closed.
        reg._pending_transition_path(scope).write_text(
            json.dumps({"status": "interrupted"}), encoding="utf-8"
        )
        fresh = LocalModelRegistry(root_dir=tmp_path / "reg", model_storage=model_storage)
        with pytest.raises(RegistryConsistencyError, match="MODEL_REGISTRY_RECOVERY_REQUIRED"):
            fresh.get_active(scope=scope)

    def test_concurrent_active_reader_never_observes_zero_active_window_during_promotion(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        reg = LocalModelRegistry(root_dir=tmp_path / "reg", model_storage=model_storage)
        scope = ModelScope(
            factory_id=factory_id, domain="textile", process="weaving", task_id="waste_target"
        )
        v1 = _make_model_version(model_storage, factory_id=factory_id, num=1)
        v2 = _make_model_version(model_storage, factory_id=factory_id, num=2)
        e1 = reg.register_candidate(scope=scope, version=v1)
        e2 = reg.register_candidate(scope=scope, version=v2)
        _mark_status(reg, scope, e1, ModelStatus.VALIDATED)
        _mark_status(reg, scope, e2, ModelStatus.VALIDATED)
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=v1.model_version_id,
                expected_active_model_version_id=None,
                requested_by="admin",
                reason="Activate v1",
            )
        )

        stop_reading = threading.Event()
        observed_none = False
        reader_errors: list[BaseException] = []

        def _reader() -> None:
            nonlocal observed_none
            try:
                while not stop_reading.is_set():
                    active = reg.get_active(scope=scope)
                    if active is None:
                        observed_none = True
                        break
            except BaseException as exc:
                reader_errors.append(exc)

        t = threading.Thread(target=_reader)
        t.start()
        try:
            reg.transition(
                request=_promo_request(
                    scope, active_id=v1.model_version_id, target_id=v2.model_version_id
                )
            )
            reg.transition(
                request=ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.ROLLBACK,
                    target_model_version_id=v1.model_version_id,
                    expected_active_model_version_id=v2.model_version_id,
                    requested_by="admin",
                    reason="Rollback",
                )
            )
        finally:
            stop_reading.set()
            t.join(timeout=5.0)

        assert not reader_errors
        assert not observed_none


# ---------------------------------------------------------------------------
# REM03-E — Record Usage & Evaluation Exposure Integrity
# ---------------------------------------------------------------------------


class TestRecordUsageAndEvaluationIntegrity:
    """Verify usage idempotency, same-batch conflict detection, and conservative exposure."""

    def test_usage_idempotency_conflicts_same_batch_failure_rollback_and_corrupt_read(
        self, tmp_path: Path
    ) -> None:
        reg = LocalRecordUsageRegistry(tmp_path / "usage")
        scope = RecordScope(
            factory_id=uuid4(),
            domain="textile",
            process="weaving",
            dataset_id="rem03_ds",
            identity_namespace="production_record",
        )
        uid = uuid4()
        rec_a, rec_b = uuid4(), uuid4()
        ver_a, ver_b = uuid4(), uuid4()
        exec_a, exec_b = uuid4(), uuid4()
        split_id = uuid4()

        u1 = RecordUsage(
            usage_id=uid,
            scope=scope,
            record_id=rec_a,
            record_version_id=ver_a,
            execution_id=exec_a,
            split_id=split_id,
            role=RecordUsageRole.TRAIN,
        )
        # Same-batch conflicting usage_id rejected before writing anything (WP03-F06 / REV035).
        u_conflict_role = u1.model_copy(update={"role": RecordUsageRole.PROTECTED_TEST})
        with pytest.raises(RegistryConflictError, match="duplicate usage_id inside batch"):
            reg.record_usage(scope=scope, usages=(u1, u_conflict_role))
        assert reg.get_history(scope=scope, record_ids=(rec_a,)) == ()

        # Exact retry (both in-batch and across calls) is idempotent.
        reg.record_usage(scope=scope, usages=(u1, u1))
        reg.record_usage(scope=scope, usages=(u1,))
        assert len(reg.get_history(scope=scope, record_ids=(rec_a,))) == 1

        # Conflicts on different record, execution, or role rejected.
        for conflicting in (
            u1.model_copy(update={"record_id": rec_b}),
            u1.model_copy(update={"execution_id": exec_b}),
            u1.model_copy(update={"role": RecordUsageRole.VALIDATION}),
        ):
            with pytest.raises(RegistryConflictError):
                reg.record_usage(scope=scope, usages=(conflicting,))

        # Concurrent usage registrations preserve all entries.
        concurrent_usages = [
            RecordUsage(
                scope=scope,
                record_id=rec_a,
                record_version_id=ver_b,
                execution_id=uuid4(),
                split_id=split_id,
                role=RecordUsageRole.VALIDATION,
            )
            for _ in range(6)
        ]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda u: reg.record_usage(scope=scope, usages=(u,)), concurrent_usages))
        history = reg.get_history(scope=scope, record_ids=(rec_a,))
        assert len(history) == 7

        # Failure during batch persistence rolls back new files while preserving existing usage.
        u_new1 = RecordUsage(
            scope=scope,
            record_id=rec_b,
            record_version_id=ver_b,
            execution_id=exec_b,
            split_id=split_id,
            role=RecordUsageRole.TRAIN,
        )
        u_new2 = RecordUsage(
            scope=scope,
            record_id=rec_b,
            record_version_id=ver_b,
            execution_id=exec_b,
            split_id=split_id,
            role=RecordUsageRole.VALIDATION,
        )
        real_atomic = atomic_write_text
        writes = {"n": 0}

        def _fail_second(path: Path, content: str) -> None:
            writes["n"] += 1
            if writes["n"] == 2:
                raise OSError("Disk full on second usage write")
            real_atomic(path, content)

        with (
            patch(
                "taqamind.core.splitting.split_registry.atomic_write_text",
                side_effect=_fail_second,
            ),
            pytest.raises(OSError, match="Disk full"),
        ):
            reg.record_usage(scope=scope, usages=(u_new1, u_new2))
        assert reg.get_history(scope=scope, record_ids=(rec_b,)) == ()
        assert len(reg.get_history(scope=scope, record_ids=(rec_a,))) == 7

        # Corrupt usage file fails closed on get_history (never silently treated as unexposed).
        corrupt_path = reg._scope_dir(scope) / f"{uuid4()}.json"
        corrupt_path.write_text("{bad-json", encoding="utf-8")
        with pytest.raises(RegistryConsistencyError):
            reg.get_history(scope=scope, record_ids=(rec_a,))

    def test_evaluation_failure_after_protected_access_preserves_conservative_exposure(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        scope = RecordScope(
            factory_id=factory_id,
            domain="textile",
            process="weaving",
            dataset_id="eval_ds",
            identity_namespace="production_record",
        )
        split_reg = LocalSplitRegistry(tmp_path / "splits")
        usage_reg = LocalRecordUsageRegistry(tmp_path / "usage")
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin")
        eval_reg = LocalEvaluationRegistry(
            root_dir=tmp_path / "eval",
            split_registry=split_reg,
            usage_registry=usage_reg,
            lineage_registry=lin_reg,
        )

        # Register 3 historical records and membership manifest.
        rev_id = uuid4()
        rec_ids: list[UUID] = []
        memberships: list[DatasetRecordMembership] = []
        for pos in range(3):
            ident = RecordIdentity(
                scope=scope,
                business_key_sha256=_sha(f"eval-bk-{pos}"),
                business_key_fingerprint_version="3.0.0",
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.CONFIRMED,
            )
            lin_reg.register_identity(scope=scope, identity=ident)
            ver = RecordVersion(
                identity=ident,
                content_sha256=_sha(f"eval-c-{pos}"),
                content_fingerprint_version="3.0.0",
                source_dataset_revision_id=rev_id,
            )
            lin_reg.register_version(scope=scope, version=ver)
            rec_ids.append(ident.record_id)
            memberships.append(
                DatasetRecordMembership(
                    dataset_revision_id=rev_id,
                    scope=scope,
                    row_position=pos,
                    record_id=ident.record_id,
                    record_version_id=ver.record_version_id,
                )
            )
        lin_reg.register_membership(
            scope=scope,
            manifest=DatasetMembershipManifest(
                dataset_revision_id=rev_id, scope=scope, memberships=tuple(memberships)
            ),
        )
        ctx = PipelineContext(
            factory_id=factory_id,
            dataset_revision_id=rev_id,
            domain="textile",
            process="weaving",
            dataset_id="eval_ds",
            contract_version="1.0.0",
            task_id="waste_target",
            task_version="1.0.0",
            target_version="1.0.0",
            purpose=DatasetPurpose.TRAINING,
        )
        manifest = SplitManifest(
            context=ctx,
            dataset_revision_id=rev_id,
            configuration=SplitConfiguration(
                strategy=SplitStrategy.RANDOM,
                train_ratio=0.6,
                validation_ratio=0.2,
                test_ratio=0.2,
                justification="REM-03 eval test",
            ),
            train=SplitPartition(role=SplitRole.TRAIN, record_ids=(rec_ids[0],)),
            validation=SplitPartition(role=SplitRole.VALIDATION, record_ids=(rec_ids[1],)),
            test=SplitPartition(role=SplitRole.TEST, record_ids=(rec_ids[2],)),
        )
        split_reg.register_split(factory_id=factory_id, manifest=manifest)

        res1 = EvaluationReservation(
            scope=scope,
            execution_id=ctx.execution_id,
            split_id=manifest.split_id,
            selection_id=uuid4(),
            test_record_ids=(rec_ids[2],),
        )
        eval_reg.reserve_test_access(factory_id=factory_id, reservation=res1)

        # Simulate crash while writing exposed marker AFTER protected test usage was recorded.
        with (
            patch(
                "taqamind.core.automl.training_registry.atomic_write_text",
                side_effect=OSError("Crash during exposed marker write"),
            ),
            pytest.raises(OSError, match="Crash during exposed marker write"),
        ):
            eval_reg.mark_test_exposed(factory_id=factory_id, reservation_id=res1.reservation_id)

        # Conservative exposure evidence MUST remain permanently recorded!
        history = usage_reg.get_history(scope=scope, record_ids=(rec_ids[2],))
        assert len(history) == 1
        assert history[0].role == RecordUsageRole.PROTECTED_TEST

        # Subsequent reservation attempt on the exposed test record is denied!
        res2 = EvaluationReservation(
            scope=scope,
            execution_id=uuid4(),
            split_id=manifest.split_id,
            selection_id=uuid4(),
            test_record_ids=(rec_ids[2],),
        )
        with pytest.raises(DataAccessDeniedError, match="already exposed"):
            eval_reg.reserve_test_access(factory_id=factory_id, reservation=res2)


# ---------------------------------------------------------------------------
# REM03-F — Training Registry & Reuse Integrity
# ---------------------------------------------------------------------------


class TestTrainingRegistryReuseIntegrity:
    """Verify training reuse key validation, failed-run exclusion, and artifact checks."""

    def _build_run(
        self,
        *,
        factory_id: UUID,
        ds_storage: LocalDatasetArtifactStorage,
        ds_reg: LocalDatasetRegistry,
        lin_reg: LocalRecordLineageRegistry,
        split_reg: LocalSplitRegistry,
        train_reg: LocalTrainingRegistry,
        model_storage: LocalModelArtifactStorage | None = None,
        succeeded: bool = True,
        domain: str = "generic_domain",
        execution_id: UUID | None = None,
        register_intent: bool = True,
        seed_offset: int = 0,
    ) -> tuple[TrainingReuseKey, TrainingRunResult]:
        from tests.core.test_automl_and_evaluation import _build_contract

        contract = _build_contract().model_copy(update={"domain": domain})
        rev_id = uuid4()
        ctx = PipelineContext(
            execution_id=execution_id or uuid4(),
            factory_id=factory_id,
            dataset_revision_id=rev_id,
            domain=domain,
            process=contract.process,
            dataset_id=contract.dataset_id,
            contract_version=contract.version,
            task_id=contract.target.target_id,
            task_version="1.0.0",
            target_version=contract.target.version,
            purpose=DatasetPurpose.TRAINING,
        )
        ds_bytes = f"ds-{rev_id}".encode()
        ds_ref = ArtifactReference(
            factory_id=factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=calculate_bytes_sha256(ds_bytes),
            size_bytes=len(ds_bytes),
        )
        ds_storage.put(factory_id=factory_id, reference=ds_ref, stream=BytesIO(ds_bytes))
        raw_rev = uuid4()
        raw_ref = ArtifactReference(
            factory_id=factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=calculate_bytes_sha256(ds_bytes),
            size_bytes=len(ds_bytes),
        )
        ds_storage.put(factory_id=factory_id, reference=raw_ref, stream=BytesIO(ds_bytes))
        raw_artifact = DatasetArtifact(
            metadata=DatasetMetadata(
                revision_id=raw_rev,
                root_revision_id=raw_rev,
                factory_id=factory_id,
                domain=ctx.domain,
                process=ctx.process,
                dataset_id=ctx.dataset_id,
                contract_version=ctx.contract_version,
                task_id=ctx.task_id,
                task_version=ctx.task_version,
                target_version=ctx.target_version,
                source_file_sha256=raw_ref.content_sha256,
                state=DatasetState.RAW,
            ),
            reference=raw_ref,
        )
        ds_reg.register(factory_id=factory_id, artifact=raw_artifact)
        artifact = DatasetArtifact(
            metadata=DatasetMetadata(
                revision_id=rev_id,
                root_revision_id=raw_rev,
                factory_id=factory_id,
                domain=ctx.domain,
                process=ctx.process,
                dataset_id=ctx.dataset_id,
                contract_version=ctx.contract_version,
                task_id=ctx.task_id,
                task_version=ctx.task_version,
                target_version=ctx.target_version,
                source_file_sha256=ds_ref.content_sha256,
                state=DatasetState.INGESTED,
                row_count=3,
                columns=(DatasetColumnSchema(name="run_id", physical_dtype="string"),),
                transformation=TransformationRecord(
                    execution_id=ctx.execution_id,
                    parent_revision_id=raw_rev,
                    stage=PipelineStage.INGESTION,
                    operation="test_ingest",
                    implementation_version="1.0.0",
                    configuration_sha256=_sha("ing-cfg"),
                    description="Test dataset ingestion",
                ),
            ),
            reference=ds_ref,
        )
        ds_reg.register(factory_id=factory_id, artifact=artifact)

        lin_scope = RecordScope(
            factory_id=factory_id,
            domain=ctx.domain,
            process=ctx.process,
            dataset_id=ctx.dataset_id,
            identity_namespace="production_record",
        )
        rec_ids = (uuid4(), uuid4(), uuid4())
        identities = tuple(
            RecordIdentity(
                record_id=rid,
                scope=lin_scope,
                business_key_sha256=_sha(f"bk-{rev_id}-{idx}"),
                business_key_fingerprint_version="3.0.0",
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
                status=RecordIdentityStatus.CONFIRMED,
            )
            for idx, rid in enumerate(rec_ids)
        )
        versions = tuple(
            RecordVersion(
                identity=ident,
                content_sha256=_sha(f"c-{rev_id}-{idx}"),
                content_fingerprint_version="3.0.0",
                source_dataset_revision_id=rev_id,
            )
            for idx, ident in enumerate(identities)
        )
        membership = DatasetMembershipManifest(
            dataset_revision_id=rev_id,
            scope=lin_scope,
            memberships=tuple(
                DatasetRecordMembership(
                    dataset_revision_id=rev_id,
                    scope=lin_scope,
                    row_position=idx,
                    record_id=identities[idx].record_id,
                    record_version_id=versions[idx].record_version_id,
                )
                for idx in range(3)
            ),
        )
        lin_reg.register_batch(
            scope=lin_scope,
            identities=identities,
            versions=versions,
            manifest=membership,
        )

        manifest = SplitManifest(
            context=ctx,
            dataset_revision_id=rev_id,
            configuration=SplitConfiguration(
                strategy=SplitStrategy.RANDOM,
                train_ratio=0.6,
                validation_ratio=0.2,
                test_ratio=0.2,
                random_seed=42 + seed_offset,
                justification="REM-03 training reuse test",
            ),
            train=SplitPartition(role=SplitRole.TRAIN, record_ids=(rec_ids[0],)),
            validation=SplitPartition(role=SplitRole.VALIDATION, record_ids=(rec_ids[1],)),
            test=SplitPartition(role=SplitRole.TEST, record_ids=(rec_ids[2],)),
        )
        split_reg.register_split(factory_id=factory_id, manifest=manifest)
        cfg = TrainingConfiguration(
            random_seed=42 + seed_offset,
            candidates=(
                CandidateConfiguration(family="dummy_regressor", role=CandidateRole.BASELINE),
                CandidateConfiguration(family="ridge", role=CandidateRole.CHALLENGER),
            ),
            primary_metric=RegressionMetric.MAE,
            justification="REM-03 training config",
        )
        policy = AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="REM-03 training policy",
            created_at=ctx.created_at - timedelta(minutes=1),
        )
        impl_sha = _sha("rem03-impl")
        intent = TrainingIntent(
            context=ctx,
            mode=TrainingMode.INITIAL,
            requested_by="rem03-test",
            reason="REM-03 training reuse test",
        )
        if register_intent:
            train_reg.register_intent(
                factory_id=factory_id,
                intent=intent,
                contract=contract,
                policy=policy,
                implementation_sha256=impl_sha,
            )

        now = datetime.now(UTC)
        timing = StageTiming(started_at=now, finished_at=now)
        if succeeded:
            cand_results = []
            for cand in cfg.candidates:
                payload = f"cand-{cand.candidate_id}".encode()
                ref = CandidateModelReference(
                    factory_id=factory_id,
                    execution_id=ctx.execution_id,
                    candidate_id=cand.candidate_id,
                    content_sha256=calculate_bytes_sha256(payload),
                    size_bytes=len(payload),
                )
                if model_storage is not None:
                    model_storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
                cand_results.append(
                    CandidateResult(
                        candidate_id=cand.candidate_id,
                        status=CandidateStatus.SUCCEEDED,
                        timing=timing,
                        validation_metrics=(
                            ValidationMetric(metric=RegressionMetric.MAE, value=1.2),
                            ValidationMetric(metric=RegressionMetric.RMSE, value=1.5),
                            ValidationMetric(metric=RegressionMetric.WAPE, value=0.1),
                            ValidationMetric(metric=RegressionMetric.R2, value=0.85),
                        ),
                        evaluated_row_count=1,
                        model_reference=ref,
                    )
                )
            results = tuple(cand_results)
        else:
            results = tuple(
                CandidateResult(
                    candidate_id=cand.candidate_id,
                    status=CandidateStatus.FAILED,
                    timing=timing,
                    error=ExecutionError(code="FAIL", message="Failed candidate"),
                )
                for cand in cfg.candidates
            )

        run_result = TrainingRunResult(
            development_split=DevelopmentSplit.from_manifest(manifest),
            configuration=cfg,
            results=results,
        )
        key = TrainingReuseKey.from_intent(
            intent=intent,
            dataset_content_sha256=ds_ref.content_sha256,
            contract_sha256=calculate_contract_fingerprint(contract),
            split_sha256=calculate_split_fingerprint(manifest, membership),
            training_configuration_sha256=calculate_training_configuration_fingerprint(cfg, policy),
            implementation_sha256=impl_sha,
        )
        return key, run_result

    def test_reuse_provenance_validation_failed_run_exclusion_and_missing_metadata(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        ds_storage = LocalDatasetArtifactStorage(tmp_path / "ds_blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", ds_storage)
        lin_reg = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        split_reg = LocalSplitRegistry(tmp_path / "split_reg")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        reg = LocalTrainingRegistry(
            tmp_path / "train",
            model_storage=model_storage,
            dataset_registry=ds_reg,
            lineage_registry=lin_reg,
            split_registry=split_reg,
            require_current_preprocessing=False,
        )

        # 1) Mismatched key vs result provenance rejected.
        key_ok, run_ok = self._build_run(
            factory_id=factory_id,
            ds_storage=ds_storage,
            ds_reg=ds_reg,
            lin_reg=lin_reg,
            split_reg=split_reg,
            train_reg=reg,
            model_storage=model_storage,
        )
        bad_key = key_ok.model_copy(update={"contract_version": "9.9.9"})
        with pytest.raises(RegistryConflictError, match="contract_version"):
            reg.register_result(factory_id=factory_id, key=bad_key, result=run_ok)

        # 2) Failed run is auditable via get_result but NEVER returned by find_reusable_result.
        key_fail, run_fail = self._build_run(
            factory_id=factory_id,
            ds_storage=ds_storage,
            ds_reg=ds_reg,
            lin_reg=lin_reg,
            split_reg=split_reg,
            train_reg=reg,
            model_storage=model_storage,
            succeeded=False,
            seed_offset=1,
        )
        reg.register_result(factory_id=factory_id, key=key_fail, result=run_fail)
        assert reg.get_result(factory_id=factory_id, training_run_id=run_fail.training_run_id) == (
            run_fail
        )
        assert reg.find_reusable_result(key=key_fail) is None

        # 3) Completed run is reusable within same factory, never across factories.
        reg.register_result(factory_id=factory_id, key=key_ok, result=run_ok)
        assert reg.find_reusable_result(key=key_ok) == run_ok
        other_factory_key = key_ok.model_copy(update={"factory_id": uuid4()})
        assert reg.find_reusable_result(key=other_factory_key) is None

        # 4) Conflicting execution_id across distinct training_run_id rejected.
        run_same_exec = run_ok.model_copy(update={"training_run_id": uuid4()})
        with pytest.raises(RegistryConflictError, match="existing execution_id"):
            reg.register_result(factory_id=factory_id, key=key_ok, result=run_same_exec)

        # 5) Missing key metadata in reuse pointer fails closed (never treated as compatible).
        reuse_path = reg._reuse_path(factory_id=factory_id, fingerprint=key_ok.fingerprint)
        reuse_path.write_text(
            json.dumps(
                {"training_run_id": str(run_ok.training_run_id), "fingerprint": key_ok.fingerprint}
            ),
            encoding="utf-8",
        )
        with pytest.raises(RegistryConsistencyError, match="missing authoritative"):
            reg.find_reusable_result(key=key_ok)

        # 6) Cross-factory register_result rejected with RegistryScopeError.
        with pytest.raises(RegistryScopeError):
            reg.register_result(factory_id=uuid4(), key=key_ok, result=run_ok)


# ---------------------------------------------------------------------------
# REM03-G — Unified Registry Trust Protocols (TI-059, TI-060, TI-061)
# ---------------------------------------------------------------------------


class _LegacyNoBatchLineageRegistry:
    """Stub registry with inventory & version-aware match, but lacking batch/observation APIs."""

    def inspect_scope_inventory(self, *, scope: RecordScope) -> ScopeLineageInventory:
        return ScopeLineageInventory(
            identity_count=0,
            version_count=0,
            business_key_versions=frozenset(),
            business_key_formats=frozenset(),
            content_fingerprint_versions=frozenset(),
            has_unversioned_identities=False,
            has_unknown_business_key_formats=False,
            sibling_identity_versions=(),
            index_present=False,
            index_identity_count=None,
            index_version_count=None,
        )

    def match(
        self,
        *,
        scope: RecordScope,
        business_key_sha256,
        content_sha256,
        content_fingerprint_version,
        business_key_fingerprint_version=None,
        business_key_fingerprint_format=None,
    ) -> RecordMatchResult:
        return RecordMatchResult(status=RecordMatchStatus.NEW_RECORD)

    def register_identity(self, *, scope, identity):
        raise AssertionError("Unsafe per-record fallback must never be invoked!")

    def register_version(self, *, scope, version):
        raise AssertionError("Unsafe per-record fallback must never be invoked!")

    def register_membership(self, *, scope, manifest):
        raise AssertionError("Unsafe per-record fallback must never be invoked!")

    def register_prediction_observations(self, *, scope, batch):
        raise AssertionError("Unverified observation registration fallback must never run!")

    def get_prediction_observations(self, *, scope, dataset_revision_id):
        raise AssertionError("Should not reach unverified observation lookup!")


class TestUnifiedRegistryTrustProtocols:
    """Verify protocol conformance and fail-closed removal of unsafe fallbacks."""

    def test_local_lineage_registry_conforms_to_authoritative_protocols(
        self, tmp_path: Path
    ) -> None:
        lin = LocalRecordLineageRegistry(tmp_path / "lin")
        assert isinstance(lin, AuthoritativeBatchLineageRegistry)
        assert isinstance(lin, PredictionObservationRegistry)

    def test_unsupported_registries_fail_closed_with_zero_unsafe_fallbacks(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        model_storage = LocalModelArtifactStorage(tmp_path / "models")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        model_reg = LocalModelRegistry(root_dir=tmp_path / "model_reg", model_storage=model_storage)
        provider = LocalActiveModelProvider(model_registry=model_reg, model_storage=model_storage)
        stub = _LegacyNoBatchLineageRegistry()

        contract = DatasetContract(
            dataset_id="proto_ds",
            version="1.0.0",
            domain="textile",
            process="weaving",
            description="Protocol contract",
            granularity="batch",
            features=(
                FeatureContract(
                    name="batch_id",
                    display_name="Batch ID",
                    description="Key",
                    data_type=DataType.STRING,
                    role=FeatureRole.IDENTIFIER,
                    availability=FeatureAvailability.PRE_PRODUCTION,
                    origin=FeatureOrigin.RECORDED,
                    missing_policy=MissingValuePolicy.REJECT,
                ),
                FeatureContract(
                    name="qty",
                    display_name="Qty",
                    description="Qty",
                    data_type=DataType.FLOAT,
                    role=FeatureRole.PREDICTOR,
                    availability=FeatureAvailability.PRE_PRODUCTION,
                    origin=FeatureOrigin.RECORDED,
                    constraints=FeatureConstraints(minimum=0.0, minimum_inclusive=False),
                    missing_policy=MissingValuePolicy.REJECT,
                ),
            ),
            target=TargetContract(
                target_id="waste_target",
                version="1.0.0",
                feature=FeatureContract(
                    name="waste",
                    display_name="Waste",
                    description="Waste",
                    data_type=DataType.FLOAT,
                    unit="kg",
                    role=FeatureRole.TARGET,
                    availability=FeatureAvailability.POST_PRODUCTION,
                    origin=FeatureOrigin.MEASURED,
                    constraints=FeatureConstraints(minimum=0.0),
                    missing_policy=MissingValuePolicy.REJECT,
                ),
                task_type=TaskType.REGRESSION,
                target_kind=TargetKind.QUANTITY,
                definition=TargetDefinition(definition="Waste", granularity="batch"),
                confirmation=TargetConfirmation(
                    status=ConfirmationStatus.CONFIRMED,
                    confirmed_by="test",
                    confirmed_at=datetime(2026, 1, 1, tzinfo=UTC),
                ),
            ),
            prediction_context=PredictionContext(description="Pred"),
            business_keys=("batch_id",),
        )
        scope = RecordScope(
            factory_id=factory_id,
            domain="textile",
            process="weaving",
            dataset_id="proto_ds",
            identity_namespace="production_record",
        )

        # Register prediction artifact in ds_reg.
        csv_bytes = b"batch_id,qty\nB1,100.0\n"
        digest = calculate_bytes_sha256(csv_bytes)
        root_id = uuid4()
        raw_ref = ArtifactReference(
            factory_id=factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=digest,
            size_bytes=len(csv_bytes),
        )
        storage.put(factory_id=factory_id, reference=raw_ref, stream=BytesIO(csv_bytes))
        ds_reg.register(
            factory_id=factory_id,
            artifact=DatasetArtifact(
                metadata=DatasetMetadata(
                    revision_id=root_id,
                    root_revision_id=root_id,
                    factory_id=factory_id,
                    domain="textile",
                    process="weaving",
                    dataset_id="proto_ds",
                    contract_version="1.0.0",
                    task_id="waste_target",
                    task_version="1.0.0",
                    target_version="1.0.0",
                    source_file_sha256=digest,
                    state=DatasetState.RAW,
                ),
                reference=raw_ref,
            ),
        )
        ing_ref = ArtifactReference(
            factory_id=factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=digest,
            size_bytes=len(csv_bytes),
        )
        storage.put(factory_id=factory_id, reference=ing_ref, stream=BytesIO(csv_bytes))
        ing_id = uuid4()
        pred_art = DatasetArtifact(
            metadata=DatasetMetadata(
                revision_id=ing_id,
                root_revision_id=root_id,
                factory_id=factory_id,
                domain="textile",
                process="weaving",
                dataset_id="proto_ds",
                contract_version="1.0.0",
                task_id="waste_target",
                task_version="1.0.0",
                target_version="1.0.0",
                source_file_sha256=digest,
                state=DatasetState.INGESTED,
                row_count=1,
                columns=(
                    DatasetColumnSchema(name="batch_id", physical_dtype="object"),
                    DatasetColumnSchema(name="qty", physical_dtype="float64"),
                ),
                transformation=TransformationRecord(
                    execution_id=uuid4(),
                    parent_revision_id=root_id,
                    stage=PipelineStage.INGESTION,
                    operation="ingest",
                    implementation_version="1.0.0",
                    description="Ingested",
                ),
            ),
            reference=ing_ref,
        )
        ds_reg.register(factory_id=factory_id, artifact=pred_art)

        builder = RecordMembershipBuilder(
            storage,
            stub,  # type: ignore[arg-type]
            dataset_registry=ds_reg,
        )

        # Historical registration rejects non-batch registry instead of falling back.
        with pytest.raises(ValueError, match="UNSUPPORTED_LINEAGE_REGISTRY"):
            builder.build_and_register(scope=scope, artifact=pred_art, contract=contract)

        # Prediction observation registration rejects registry lacking verified_registration param.
        pred_ctx = PipelineContext(
            factory_id=factory_id,
            dataset_revision_id=ing_id,
            domain="textile",
            process="weaving",
            dataset_id="proto_ds",
            contract_version="1.0.0",
            task_id="waste_target",
            task_version="1.0.0",
            target_version="1.0.0",
            purpose=DatasetPurpose.PREDICTION,
            model_version_id=uuid4(),
        )
        with pytest.raises(ValueError, match="UNSUPPORTED_OBSERVATION_REGISTRY"):
            builder.resolve_prediction_observations(
                scope=scope, artifact=pred_art, contract=contract, context=pred_ctx
            )

        # CorePredictionEngine rejects unsupported registry at construction time.
        with pytest.raises(ValueError, match="UNSUPPORTED_OBSERVATION_REGISTRY"):
            CorePredictionEngine(
                active_model_provider=provider,
                dataset_storage=storage,
                lineage_registry=stub,  # type: ignore[arg-type]
                dataset_registry=ds_reg,
            )
