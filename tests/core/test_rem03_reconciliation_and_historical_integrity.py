"""REM-03 regression suite — Authoritative Reconciliation (REM03-B), Safe Historical Registration
(REM03-C), and Deterministic Failure Injection (REM03-H).
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from taqamind.core.contracts.dataset import DatasetContract, PredictionContext
from taqamind.core.contracts.enums import (
    ConfirmationStatus,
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
    FINGERPRINT_VERSION_V1,
    FINGERPRINT_VERSION_V3,
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMembershipManifest,
    DatasetMetadata,
    DatasetRecordMembership,
    DatasetState,
    FingerprintFormat,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchStatus,
    RecordScope,
    RecordVersion,
    RegistryConsistencyError,
    RegistryNotFoundError,
    TransformationRecord,
    calculate_bytes_sha256,
)
from taqamind.core.lineage import LocalRecordLineageRegistry, RecordMembershipBuilder
from taqamind.core.registry import LocalDatasetArtifactStorage, LocalDatasetRegistry
from taqamind.core.registry._json_store import atomic_write_text

HIST_COLS = (
    DatasetColumnSchema(name="batch_id", physical_dtype="object"),
    DatasetColumnSchema(name="qty", physical_dtype="float64"),
    DatasetColumnSchema(name="waste", physical_dtype="float64"),
)


def _sha(label: str) -> str:
    return sha256(label.encode("utf-8")).hexdigest()


def _scope(
    *,
    factory_id: UUID | None = None,
    dataset_id: str = "rem03_ds",
    identity_version: str = "1.0.0",
) -> RecordScope:
    return RecordScope(
        factory_id=factory_id or uuid4(),
        domain="textile",
        process="weaving",
        dataset_id=dataset_id,
        identity_namespace="production_record",
        identity_version=identity_version,
    )


def _contract(dataset_id: str = "rem03_ds") -> DatasetContract:
    return DatasetContract(
        dataset_id=dataset_id,
        version="1.0.0",
        domain="textile",
        process="weaving",
        description="REM-03 contract",
        granularity="batch",
        features=(
            FeatureContract(
                name="batch_id",
                display_name="Batch ID",
                description="Business key",
                data_type=DataType.STRING,
                role=FeatureRole.IDENTIFIER,
                availability=FeatureAvailability.PRE_PRODUCTION,
                origin=FeatureOrigin.RECORDED,
                missing_policy=MissingValuePolicy.REJECT,
            ),
            FeatureContract(
                name="qty",
                display_name="Qty",
                description="Quantity",
                data_type=DataType.FLOAT,
                unit="kg",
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
            definition=TargetDefinition(definition="Batch waste", granularity="batch"),
            confirmation=TargetConfirmation(
                status=ConfirmationStatus.CONFIRMED,
                confirmed_by="rem03_test",
                confirmed_at=datetime(2026, 1, 1, tzinfo=UTC),
            ),
        ),
        prediction_context=PredictionContext(description="Pre-production"),
        business_keys=("batch_id",),
    )


def _store_cleaned(
    storage: LocalDatasetArtifactStorage,
    *,
    factory_id: UUID,
    csv_bytes: bytes,
    dataset_id: str = "rem03_ds",
    ds_reg: LocalDatasetRegistry | None = None,
) -> DatasetArtifact:
    digest = calculate_bytes_sha256(csv_bytes)
    root_id = uuid4()
    row_count = len(csv_bytes.decode("utf-8").strip().splitlines()) - 1
    if ds_reg is not None:
        raw_ref = ArtifactReference(
            factory_id=factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=digest,
            size_bytes=len(csv_bytes),
        )
        storage.put(factory_id=factory_id, reference=raw_ref, stream=BytesIO(csv_bytes))
        raw_art = DatasetArtifact(
            metadata=DatasetMetadata(
                revision_id=root_id,
                root_revision_id=root_id,
                factory_id=factory_id,
                domain="textile",
                process="weaving",
                dataset_id=dataset_id,
                contract_version="1.0.0",
                task_id="waste_regression",
                task_version="1.0.0",
                target_version="1.0.0",
                source_file_sha256=digest,
                state=DatasetState.RAW,
            ),
            reference=raw_ref,
        )
        ds_reg.register(factory_id=factory_id, artifact=raw_art)
        parent_id = root_id
        last_art = raw_art
        for state, stage in (
            (DatasetState.INGESTED, PipelineStage.INGESTION),
            (DatasetState.MAPPED, PipelineStage.COLUMN_MAPPING),
            (DatasetState.CLEANED, PipelineStage.CLEANING),
        ):
            step_ref = ArtifactReference(
                factory_id=factory_id,
                format=ArtifactFormat.CSV,
                content_sha256=digest,
                size_bytes=len(csv_bytes),
            )
            storage.put(factory_id=factory_id, reference=step_ref, stream=BytesIO(csv_bytes))
            rev_id = uuid4()
            last_art = DatasetArtifact(
                metadata=DatasetMetadata(
                    revision_id=rev_id,
                    root_revision_id=root_id,
                    factory_id=factory_id,
                    domain="textile",
                    process="weaving",
                    dataset_id=dataset_id,
                    contract_version="1.0.0",
                    task_id="waste_regression",
                    task_version="1.0.0",
                    target_version="1.0.0",
                    source_file_sha256=digest,
                    state=state,
                    row_count=row_count,
                    columns=HIST_COLS,
                    transformation=TransformationRecord(
                        execution_id=uuid4(),
                        parent_revision_id=parent_id,
                        stage=stage,
                        operation="rem03_step",
                        implementation_version="1.0.0",
                        description="REM-03 test artifact",
                    ),
                ),
                reference=step_ref,
            )
            ds_reg.register(factory_id=factory_id, artifact=last_art)
            parent_id = rev_id
        return last_art

    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=digest,
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(csv_bytes))
    return DatasetArtifact(
        metadata=DatasetMetadata(
            revision_id=uuid4(),
            root_revision_id=root_id,
            factory_id=factory_id,
            domain="textile",
            process="weaving",
            dataset_id=dataset_id,
            contract_version="1.0.0",
            task_id="waste_regression",
            task_version="1.0.0",
            target_version="1.0.0",
            source_file_sha256=digest,
            state=DatasetState.CLEANED,
            row_count=row_count,
            columns=HIST_COLS,
            transformation=TransformationRecord(
                execution_id=uuid4(),
                parent_revision_id=root_id,
                stage=PipelineStage.CLEANING,
                operation="rem03_step",
                implementation_version="1.0.0",
                description="REM-03 test artifact",
            ),
        ),
        reference=ref,
    )


def _seed_v3_record(
    lin: LocalRecordLineageRegistry,
    scope: RecordScope,
    key_label: str,
    content_label: str,
) -> tuple[RecordIdentity, RecordVersion]:
    ident = RecordIdentity(
        scope=scope,
        business_key_sha256=_sha(key_label),
        business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
        business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
        status=RecordIdentityStatus.CONFIRMED,
    )
    lin.register_identity(scope=scope, identity=ident)
    ver = RecordVersion(
        identity=ident,
        content_sha256=_sha(content_label),
        content_fingerprint_version=FINGERPRINT_VERSION_V3,
        source_dataset_revision_id=uuid4(),
    )
    lin.register_version(scope=scope, version=ver)
    return ident, ver


# ---------------------------------------------------------------------------
# REM03-B — Authoritative Registry Reconciliation
# ---------------------------------------------------------------------------


class TestAuthoritativeRegistryReconciliation:
    """Detect all JSON/SQLite and structural divergences fail-closed without silent repair."""

    def test_missing_index_record_fails_closed_and_unrelated_factory_stays_operational(
        self, tmp_path: Path
    ) -> None:
        reg_dir = tmp_path / "reg"
        lin = LocalRecordLineageRegistry(reg_dir)
        scope_a = _scope()
        scope_b = _scope()
        _seed_v3_record(lin, scope_a, "bk-1", "c-1")
        id_b, _ = _seed_v3_record(lin, scope_b, "bk-b", "c-b")

        # Write a second JSON identity directly on disk without updating SQLite (WP03-F02).
        id2 = RecordIdentity(
            scope=scope_a,
            business_key_sha256=_sha("bk-2"),
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        atomic_write_text(lin._identity_path(scope_a, id2.record_id), id2.model_dump_json(indent=2))

        fresh = LocalRecordLineageRegistry(reg_dir)
        with pytest.raises(RegistryConsistencyError) as exc_info:
            fresh.match(
                scope=scope_a,
                business_key_sha256=_sha("bk-2"),
                content_sha256=_sha("c-2"),
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
            )
        assert exc_info.value.diagnostics

        # Unrelated factory scope_b remains fully operational.
        res_b = fresh.match(
            scope=scope_b,
            business_key_sha256=_sha("bk-b"),
            content_sha256=_sha("c-b"),
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
        )
        assert res_b.status == RecordMatchStatus.EXACT_MATCH
        assert res_b.matched_version is not None
        assert res_b.matched_version.identity.record_id == id_b.record_id

        # Explicit authorized recovery rebuilds index cleanly from valid JSON.
        inv = fresh.rebuild_scope_index(
            scope=scope_a,
            authorized_by="auditor",
            reason="Rebuild index after simulated SQLite omission",
        )
        assert inv.is_consistent
        assert inv.identity_count == 2
        assert inv.index_identity_count == 2

    def test_missing_json_record_and_equal_count_divergence_and_metadata_mismatch(
        self, tmp_path: Path
    ) -> None:
        # 1) Missing JSON record (present in SQLite, deleted from disk).
        lin1 = LocalRecordLineageRegistry(tmp_path / "r1")
        s1 = _scope()
        id1, _ = _seed_v3_record(lin1, s1, "bk-1", "c-1")
        lin1._identity_path(s1, id1.record_id).unlink()
        with pytest.raises(RegistryConsistencyError):
            LocalRecordLineageRegistry(tmp_path / "r1").match(
                scope=s1,
                business_key_sha256=_sha("bk-1"),
                content_sha256=_sha("c-1"),
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
            )

        # 2) Equal counts with different record_ids.
        lin2 = LocalRecordLineageRegistry(tmp_path / "r2")
        s2 = _scope()
        id2, _ = _seed_v3_record(lin2, s2, "bk-1", "c-1")
        fake_id = RecordIdentity(
            scope=s2,
            business_key_sha256=_sha("bk-other"),
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        with closing(sqlite3.connect(str(lin2._index_db_path(s2)))) as conn:
            conn.execute(
                "UPDATE identities SET record_id = ?, business_key_sha256 = ?, identity_json = ? "
                "WHERE record_id = ?",
                (
                    str(fake_id.record_id),
                    fake_id.business_key_sha256,
                    fake_id.model_dump_json(),
                    str(id2.record_id),
                ),
            )
            conn.commit()
        with pytest.raises(RegistryConsistencyError):
            LocalRecordLineageRegistry(tmp_path / "r2").match(
                scope=s2,
                business_key_sha256=_sha("bk-1"),
                content_sha256=_sha("c-1"),
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
            )

        # 3) Conflicting metadata between SQLite and JSON for same record_id.
        lin3 = LocalRecordLineageRegistry(tmp_path / "r3")
        s3 = _scope()
        id3, _ = _seed_v3_record(lin3, s3, "bk-1", "c-1")
        with closing(sqlite3.connect(str(lin3._index_db_path(s3)))) as conn:
            conn.execute(
                "UPDATE identities SET business_key_sha256 = ? WHERE record_id = ?",
                (_sha("tampered"), str(id3.record_id)),
            )
            conn.commit()
        with pytest.raises(RegistryConsistencyError):
            LocalRecordLineageRegistry(tmp_path / "r3").get_identity(
                scope=s3, record_id=id3.record_id
            )

    def test_corrupt_record_orphan_version_broken_chain_and_duplicate_confirmed_bk(
        self, tmp_path: Path
    ) -> None:
        # 1) Corrupt JSON record.
        lin1 = LocalRecordLineageRegistry(tmp_path / "c1")
        s1 = _scope()
        id1, _ = _seed_v3_record(lin1, s1, "bk-1", "c-1")
        lin1._identity_path(s1, id1.record_id).write_text("{corrupt-json", encoding="utf-8")
        with pytest.raises(RegistryConsistencyError):
            LocalRecordLineageRegistry(tmp_path / "c1").get_identity(
                scope=s1, record_id=id1.record_id
            )
        # Automated rebuild MUST refuse when authoritative JSON is corrupt.
        with pytest.raises(RegistryConsistencyError):
            LocalRecordLineageRegistry(tmp_path / "c1").rebuild_scope_index(
                scope=s1, authorized_by="admin", reason="Attempt rebuild on corrupt JSON"
            )

        # 2) Orphan version (version exists without parent identity).
        lin2 = LocalRecordLineageRegistry(tmp_path / "c2")
        s2 = _scope()
        ghost_id = RecordIdentity(
            scope=s2,
            business_key_sha256=_sha("ghost"),
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        orphan_ver = RecordVersion(
            identity=ghost_id,
            content_sha256=_sha("orphan"),
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            source_dataset_revision_id=uuid4(),
        )
        atomic_write_text(
            lin2._version_path(s2, orphan_ver.record_version_id),
            orphan_ver.model_dump_json(indent=2),
        )
        inv2 = lin2.inspect_scope_inventory(scope=s2)
        assert not inv2.is_consistent
        assert any("ORPHAN_HISTORICAL_VERSION" in e for e in inv2.inventory_errors)

        # 3) Broken version chain (version 2 references nonexistent previous_version_id).
        lin3 = LocalRecordLineageRegistry(tmp_path / "c3")
        s3 = _scope()
        id3, _ = _seed_v3_record(lin3, s3, "bk-chain", "c-1")
        broken_v2 = RecordVersion(
            identity=id3,
            content_sha256=_sha("c-2"),
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            source_dataset_revision_id=uuid4(),
            version_number=2,
            previous_version_id=uuid4(),
            revision_reason="Broken link",
            confirmed_by="admin",
        )
        atomic_write_text(
            lin3._version_path(s3, broken_v2.record_version_id),
            broken_v2.model_dump_json(indent=2),
        )
        inv3 = lin3.inspect_scope_inventory(scope=s3)
        assert not inv3.is_consistent
        assert any("BROKEN_VERSION_CHAIN" in e for e in inv3.inventory_errors)

        # 4) Duplicate confirmed business key injected on disk.
        lin4 = LocalRecordLineageRegistry(tmp_path / "c4")
        s4 = _scope()
        _seed_v3_record(lin4, s4, "dup-bk", "c-1")
        dup_id = RecordIdentity(
            scope=s4,
            business_key_sha256=_sha("dup-bk"),
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        atomic_write_text(
            lin4._identity_path(s4, dup_id.record_id),
            dup_id.model_dump_json(indent=2),
        )
        inv4 = lin4.inspect_scope_inventory(scope=s4)
        assert not inv4.is_consistent
        assert any("DUPLICATE_CONFIRMED_BUSINESS_KEY" in e for e in inv4.inventory_errors)

    def test_valid_legacy_v1_state_preserved_and_not_silently_reinterpreted(
        self, tmp_path: Path
    ) -> None:
        lin = LocalRecordLineageRegistry(tmp_path / "legacy_reg")
        scope = _scope()
        legacy_id = RecordIdentity(
            scope=scope,
            business_key_sha256=_sha("legacy-bk"),
            business_key_fingerprint_version=FINGERPRINT_VERSION_V1,
            business_key_fingerprint_format=FingerprintFormat.LEGACY_V1,
            status=RecordIdentityStatus.CONFIRMED,
        )
        lin.register_identity(scope=scope, identity=legacy_id)
        legacy_ver = RecordVersion(
            identity=legacy_id,
            content_sha256=_sha("legacy-c"),
            content_fingerprint_version=FINGERPRINT_VERSION_V1,
            source_dataset_revision_id=uuid4(),
        )
        lin.register_version(scope=scope, version=legacy_ver)

        fresh = LocalRecordLineageRegistry(tmp_path / "legacy_reg")
        inv = fresh.inspect_scope_inventory(scope=scope)
        assert inv.is_consistent
        assert inv.has_non_v3_state
        res = fresh.match(
            scope=scope,
            business_key_sha256=_sha("legacy-bk"),
            content_sha256=_sha("v3-c"),
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
        )
        assert res.status == RecordMatchStatus.MIGRATION_REQUIRED


# ---------------------------------------------------------------------------
# REM03-C & REM03-H — Safe Historical Registration & Failure Injection
# ---------------------------------------------------------------------------


class TestSafeHistoricalRegistrationAndFailureInjection:
    """Verify locked historical registration, sibling-version protection, and fault injection."""

    def test_concurrent_same_record_versions_conflicts_and_sibling_identity_versions(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin, dataset_registry=ds_reg)
        contract = _contract()
        scope_v1 = _scope(factory_id=factory_id, identity_version="1.0.0")
        scope_v2 = _scope(factory_id=factory_id, identity_version="2.0.0")

        # Concurrent registration of identical physical record across distinct dataset revisions.
        arts = [
            _store_cleaned(
                storage,
                factory_id=factory_id,
                csv_bytes=b"batch_id,qty,waste\nB001,100.0,2.0\n",
                ds_reg=ds_reg,
            )
            for _ in range(4)
        ]
        with ThreadPoolExecutor(max_workers=4) as pool:
            summaries = list(
                pool.map(
                    lambda a: builder.build_and_register(
                        scope=scope_v1, artifact=a, contract=contract
                    ),
                    arts,
                )
            )
        record_ids = {s.manifest.memberships[0].record_id for s in summaries}
        assert len(record_ids) == 1
        assert sum(s.new_records for s in summaries) == 1
        assert sum(s.exact_matches for s in summaries) == 3

        # Concurrent sibling identity_version registration is blocked by migration guard.
        art_sib = _store_cleaned(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB002,150.0,3.0\n",
            ds_reg=ds_reg,
        )
        with pytest.raises(ValueError, match="LEGACY_MIGRATION_REQUIRED"):
            RecordMembershipBuilder(
                storage, lin, dataset_registry=ds_reg, identity_version="2.0.0"
            ).build_and_register(scope=scope_v2, artifact=art_sib, contract=contract)

        # Concurrent conflicting updates to same record without confirmation fail closed.
        art_upd_a = _store_cleaned(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,5.0\n",
            ds_reg=ds_reg,
        )
        art_upd_b = _store_cleaned(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB001,100.0,6.0\n",
            ds_reg=ds_reg,
        )
        with pytest.raises(ValueError, match="without explicit confirmation"):
            builder.build_and_register(scope=scope_v1, artifact=art_upd_a, contract=contract)

        # Confirmed concurrent version updates serialize cleanly into contiguous versions 2 and 3.
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_a = pool.submit(
                builder.build_and_register,
                scope=scope_v1,
                artifact=art_upd_a,
                contract=contract,
                confirm_updates_by="supervisor_a",
            )
            f_b = pool.submit(
                builder.build_and_register,
                scope=scope_v1,
                artifact=art_upd_b,
                contract=contract,
                confirm_updates_by="supervisor_b",
            )
            f_a.result()
            f_b.result()

        rec_id = next(iter(record_ids))
        versions = lin.get_versions(scope=scope_v1, record_id=rec_id)
        assert [v.version_number for v in versions] == [1, 2, 3]
        assert lin.inspect_scope_inventory(scope=scope_v1).is_consistent

    def test_failure_injection_at_identity_version_membership_sqlite_and_rollback_boundaries(
        self, tmp_path: Path
    ) -> None:
        factory_id = uuid4()
        storage = LocalDatasetArtifactStorage(tmp_path / "blobs")
        ds_reg = LocalDatasetRegistry(tmp_path / "ds_reg", storage)
        lin = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        builder = RecordMembershipBuilder(storage, lin, dataset_registry=ds_reg)
        contract = _contract()
        scope = _scope(factory_id=factory_id)

        # Seed existing baseline record B000 so we verify existing lineage is preserved.
        base_art = _store_cleaned(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nB000,50.0,1.0\n",
            ds_reg=ds_reg,
        )
        base_summary = builder.build_and_register(scope=scope, artifact=base_art, contract=contract)
        base_rec_id = base_summary.manifest.memberships[0].record_id

        # 1) Failure before first write: unregistered source_dataset_revision_id.
        unreg_ver = RecordVersion(
            identity=lin.get_identity(scope=scope, record_id=base_rec_id),
            content_sha256=_sha("unreg-content"),
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            source_dataset_revision_id=uuid4(),
            version_number=2,
            previous_version_id=base_summary.manifest.memberships[0].record_version_id,
            revision_reason="Unregistered source test",
            confirmed_by="admin",
        )
        with pytest.raises(RegistryNotFoundError):
            lin.register_version(scope=scope, version=unreg_ver)

        # 2) Failure during identity write, version write, and membership write.
        real_atomic = atomic_write_text
        for fail_dir in ("identities", "versions", "memberships"):
            art_fail = _store_cleaned(
                storage,
                factory_id=factory_id,
                csv_bytes=f"batch_id,qty,waste\nFAIL_{fail_dir},100.0,2.0\n".encode(),
                ds_reg=ds_reg,
            )

            def _inject_dir_failure(path: Path, content: str, target_dir: str = fail_dir) -> None:
                if path.parent.name == target_dir:
                    raise OSError(f"Simulated fault writing {target_dir}")
                real_atomic(path, content)

            with (
                patch(
                    "taqamind.core.lineage.record_lineage.atomic_write_text",
                    side_effect=_inject_dir_failure,
                ),
                pytest.raises(OSError, match=f"Simulated fault writing {fail_dir}"),
            ):
                builder.build_and_register(scope=scope, artifact=art_fail, contract=contract)

            # Reopen fresh registry: baseline preserved, zero partial writes, no pending marker.
            fresh = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
            inv = fresh.inspect_scope_inventory(scope=scope)
            assert inv.is_consistent
            assert inv.identity_count == 1
            assert inv.version_count == 1
            assert not fresh._pending_mutation_path(scope).exists()

        # 3) Failure during SQLite commit rolls back all created JSON files cleanly.
        art_sql = _store_cleaned(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nFAIL_SQL,100.0,2.0\n",
            ds_reg=ds_reg,
        )
        real_open_write = lin._open_write_index

        class _FailingCommitConn:
            def __init__(self, inner: sqlite3.Connection) -> None:
                self._inner = inner

            def execute(self, *args, **kwargs):
                return self._inner.execute(*args, **kwargs)

            def commit(self) -> None:
                raise sqlite3.OperationalError("Simulated SQLite commit failure")

            def rollback(self) -> None:
                self._inner.rollback()

            def close(self) -> None:
                self._inner.close()

        with (
            patch.object(
                lin,
                "_open_write_index",
                side_effect=lambda sc: _FailingCommitConn(real_open_write(sc)),
            ),
            pytest.raises(sqlite3.OperationalError, match="Simulated SQLite commit failure"),
        ):
            builder.build_and_register(scope=scope, artifact=art_sql, contract=contract)

        fresh = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        inv = fresh.inspect_scope_inventory(scope=scope)
        assert inv.is_consistent
        assert inv.identity_count == 1
        assert inv.version_count == 1

        # 4) Unrecoverable cleanup failure retains .pending_mutation.json and blocks readers.
        art_rb = _store_cleaned(
            storage,
            factory_id=factory_id,
            csv_bytes=b"batch_id,qty,waste\nFAIL_RB,100.0,2.0\n",
            ds_reg=ds_reg,
        )

        def _fail_membership_write(path: Path, content: str) -> None:
            if path.parent.name == "memberships":
                raise OSError("Simulated membership failure")
            real_atomic(path, content)

        real_unlink = Path.unlink

        def _fail_version_unlink(self_path: Path, *args, **kwargs) -> None:
            if self_path.parent.name == "versions":
                raise PermissionError("Simulated locked file during rollback")
            real_unlink(self_path, *args, **kwargs)

        with (
            patch(
                "taqamind.core.lineage.record_lineage.atomic_write_text",
                side_effect=_fail_membership_write,
            ),
            patch.object(Path, "unlink", _fail_version_unlink),
            pytest.raises(OSError, match="Simulated membership failure"),
        ):
            builder.build_and_register(scope=scope, artifact=art_rb, contract=contract)

        blocked_fresh = LocalRecordLineageRegistry(tmp_path / "lin_reg", dataset_registry=ds_reg)
        assert blocked_fresh._pending_mutation_path(scope).is_file()
        with pytest.raises(RegistryConsistencyError, match="REGISTRY_RECOVERY_REQUIRED"):
            blocked_fresh.get_identity(scope=scope, record_id=base_rec_id)
        with pytest.raises(RegistryConsistencyError, match="REGISTRY_RECOVERY_REQUIRED"):
            blocked_fresh.match(
                scope=scope,
                business_key_sha256=_sha("anything"),
                content_sha256=_sha("anything"),
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
            )

    def test_register_batch_canonical_version_reuse_remaps_manifest_cleanly(
        self, tmp_path: Path
    ) -> None:
        lin = LocalRecordLineageRegistry(tmp_path / "reuse_reg")
        scope = _scope()
        ident, v1 = _seed_v3_record(lin, scope, "bk-reuse", "c-same")

        # Incoming duplicate version with same content_sha256 but a fresh record_version_id.
        dup_v1 = RecordVersion(
            identity=ident,
            content_sha256=v1.content_sha256,
            content_fingerprint_version=FINGERPRINT_VERSION_V3,
            source_dataset_revision_id=uuid4(),
        )
        rev_id = uuid4()
        manifest = DatasetMembershipManifest(
            dataset_revision_id=rev_id,
            scope=scope,
            memberships=(
                DatasetRecordMembership(
                    dataset_revision_id=rev_id,
                    scope=scope,
                    row_position=0,
                    record_id=ident.record_id,
                    record_version_id=dup_v1.record_version_id,
                ),
            ),
        )
        canonical = lin.register_batch(scope=scope, versions=(dup_v1,), manifest=manifest)
        assert canonical is not None
        assert canonical.memberships[0].record_version_id == v1.record_version_id
        assert lin.get_membership(scope=scope, dataset_revision_id=rev_id) == canonical
        assert lin.inspect_scope_inventory(scope=scope).is_consistent
