"""Local filesystem implementation of RecordLineageRegistry with authoritative reconciliation."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from taqamind.core.contracts.target import ContractVersion
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.dataset_registry import (
    DatasetMembershipManifest,
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.fingerprint import (
    FINGERPRINT_VERSION_V3,
    SUPPORTED_FINGERPRINT_VERSIONS,
    FingerprintFormat,
)
from taqamind.core.interfaces.lineage import (
    PredictionObservationBatch,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchResult,
    RecordMatchStatus,
    RecordScope,
    RecordVersion,
)
from taqamind.core.lineage._observation_trust import (
    VerifiedObservationRegistration,
    validate_authoritative_v3_observation_batch,
)
from taqamind.core.registry._concurrency import locked_path
from taqamind.core.registry._json_store import (
    atomic_write_text,
    fsync_directory,
    load_json_model,
    safe_resolve,
    write_marker_text,
)


@dataclass(frozen=True, slots=True)
class ScopeLineageInventory:
    """Read-only inventory of persisted lineage metadata for migration and consistency checks."""

    identity_count: int
    version_count: int
    business_key_versions: frozenset[str]
    business_key_formats: frozenset[FingerprintFormat]
    content_fingerprint_versions: frozenset[str]
    has_unversioned_identities: bool
    has_unknown_business_key_formats: bool
    sibling_identity_versions: tuple[str, ...]
    index_present: bool
    index_identity_count: int | None
    index_version_count: int | None
    inventory_errors: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self.identity_count == 0 and self.version_count == 0

    @property
    def is_consistent(self) -> bool:
        if self.inventory_errors:
            return False
        if self.index_present and (
            self.index_identity_count != self.identity_count
            or self.index_version_count != self.version_count
        ):
            return False
        return True

    @property
    def has_sibling_identity_versions(self) -> bool:
        return bool(self.sibling_identity_versions)

    @property
    def has_non_v3_state(self) -> bool:
        if self.is_empty:
            return False
        if self.has_unversioned_identities or self.has_unknown_business_key_formats:
            return True
        if any(ver != FINGERPRINT_VERSION_V3 for ver in self.business_key_versions):
            return True
        if any(fmt != FingerprintFormat.CANONICAL_V3 for fmt in self.business_key_formats):
            return True
        if any(ver != FINGERPRINT_VERSION_V3 for ver in self.content_fingerprint_versions):
            return True
        return False


def _stat_sig(path: Path) -> tuple[bool, int, int]:
    try:
        st = os.stat(path)
        return (True, st.st_mtime_ns, st.st_size)
    except OSError:
        return (False, 0, 0)


def _connect_readonly_sqlite(db_path: Path, *, timeout: float = 15.0) -> sqlite3.Connection:
    """Open an existing SQLite index read-only, safely handling Windows \\\\?\\ extended paths."""
    raw = str(db_path)
    if raw.startswith("\\\\?\\UNC\\"):
        uri_path = Path("\\\\" + raw[8:])
    elif raw.startswith("\\\\?\\"):
        uri_path = Path(raw[4:])
    else:
        uri_path = db_path
    try:
        uri = f"{uri_path.as_uri()}?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=timeout)
    except sqlite3.OperationalError:
        if raw.startswith("\\\\?\\") and db_path.is_file():
            conn = sqlite3.connect(raw, timeout=timeout)
            conn.execute("PRAGMA query_only = ON")
            return conn
        raise


class LocalRecordLineageRegistry(RecordLineageRegistry):
    """Persist industrial record identities, versions, memberships, and observations.

    Authority Model (ADR009 / REM03-B):
    - JSON files under ``identities/``, ``versions/``, ``memberships/``, and
      ``prediction_observations/`` are the authoritative persisted records.
    - ``index.sqlite3`` is a derived lookup index that must stay strictly consistent
      with the authoritative JSON files. Divergent index state fails closed with
      ``RegistryConsistencyError`` rather than silently treating records as new.
    """

    def __init__(
        self,
        registry_dir: str | Path,
        *,
        dataset_registry: DatasetRegistry | None = None,
    ) -> None:
        self._root = Path(registry_dir).resolve()
        self._dataset_registry = dataset_registry
        self._namespace_dir_cache: dict[tuple[UUID, str, str, str, str], Path] = {}
        self._scope_dir_cache: dict[RecordScope, Path] = {}
        self._verified_scopes: dict[Path, tuple[tuple[tuple[bool, int, int], ...], bool]] = {}
        self._verified_guard = threading.Lock()
        self._thread_local = threading.local()

    def _namespace_dir(self, scope: RecordScope) -> Path:
        key = (
            scope.factory_id,
            scope.domain,
            scope.process,
            scope.dataset_id,
            scope.identity_namespace,
        )
        cached = self._namespace_dir_cache.get(key)
        if cached is not None:
            return cached
        resolved = safe_resolve(
            self._root,
            "lineage",
            str(scope.factory_id),
            scope.domain,
            scope.process,
            scope.dataset_id,
            scope.identity_namespace,
        )
        with self._verified_guard:
            self._namespace_dir_cache[key] = resolved
        return resolved

    def _scope_dir(self, scope: RecordScope) -> Path:
        cached = self._scope_dir_cache.get(scope)
        if cached is not None:
            return cached
        resolved = safe_resolve(self._namespace_dir(scope), scope.identity_version)
        with self._verified_guard:
            self._scope_dir_cache[scope] = resolved
        return resolved

    def _identity_path(self, scope: RecordScope, record_id: UUID) -> Path:
        return self._scope_dir(scope) / "identities" / f"{record_id}.json"

    def _version_path(self, scope: RecordScope, record_version_id: UUID) -> Path:
        return self._scope_dir(scope) / "versions" / f"{record_version_id}.json"

    def _membership_path(self, scope: RecordScope, dataset_revision_id: UUID) -> Path:
        return self._scope_dir(scope) / "memberships" / f"{dataset_revision_id}.json"

    def _prediction_observation_path(self, scope: RecordScope, dataset_revision_id: UUID) -> Path:
        return self._scope_dir(scope) / "prediction_observations" / f"{dataset_revision_id}.json"

    def _scope_family_lock(self, scope: RecordScope) -> Path:
        return self._namespace_dir(scope) / ".family.lock"

    def _scope_lock(self, scope: RecordScope) -> Path:
        return self._scope_dir(scope) / ".scope.lock"

    def _pending_mutation_path(self, scope: RecordScope) -> Path:
        return self._scope_dir(scope) / ".pending_mutation.json"

    def _index_db_path(self, scope: RecordScope) -> Path:
        return self._scope_dir(scope) / "index.sqlite3"

    def _active_locked_scopes(self) -> set[Path]:
        held = getattr(self._thread_local, "scopes", None)
        if held is None:
            held = set()
            self._thread_local.scopes = held
        return held

    def _active_locked_families(self) -> set[Path]:
        held = getattr(self._thread_local, "families", None)
        if held is None:
            held = set()
            self._thread_local.families = held
        return held

    @contextmanager
    def _acquire_scope_lock(self, scope: RecordScope) -> Iterator[None]:
        scope_dir = self._scope_dir(scope)
        active = self._active_locked_scopes()
        if scope_dir in active:
            yield
            return
        with locked_path(self._scope_lock(scope)):
            active.add(scope_dir)
            try:
                yield
            finally:
                active.discard(scope_dir)

    @contextmanager
    def scope_registration_lock(self, scope: RecordScope) -> Iterator[None]:
        """Acquire outer scope-family lock then inner scope lock for historical mutations."""
        family_dir = self._namespace_dir(scope)
        scope_dir = self._scope_dir(scope)
        active_families = self._active_locked_families()
        active_scopes = self._active_locked_scopes()
        if family_dir in active_families and scope_dir in active_scopes:
            yield
            return
        with locked_path(self._scope_family_lock(scope)):
            active_families.add(family_dir)
            try:
                with locked_path(self._scope_lock(scope)):
                    active_scopes.add(scope_dir)
                    try:
                        yield
                    finally:
                        active_scopes.discard(scope_dir)
            finally:
                active_families.discard(family_dir)

    def _scope_state_signature(self, scope: RecordScope) -> tuple[tuple[bool, int, int], ...]:
        scope_dir = self._scope_dir(scope)
        return (
            _stat_sig(scope_dir / "identities"),
            _stat_sig(scope_dir / "versions"),
            _stat_sig(scope_dir / "memberships"),
            _stat_sig(scope_dir / "index.sqlite3"),
            _stat_sig(scope_dir / ".pending_mutation.json"),
        )

    def _mark_scope_verified(self, scope: RecordScope, *, is_empty: bool = False) -> None:
        scope_dir = self._scope_dir(scope)
        sig = self._scope_state_signature(scope)
        with self._verified_guard:
            self._verified_scopes[scope_dir] = (sig, is_empty)

    def _invalidate_scope_verified(self, scope: RecordScope) -> None:
        scope_dir = self._scope_dir(scope)
        with self._verified_guard:
            self._verified_scopes.pop(scope_dir, None)

    @staticmethod
    def _ensure_index_schema(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS identities (
                record_id TEXT PRIMARY KEY,
                business_key_sha256 TEXT,
                status TEXT NOT NULL,
                identity_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_identities_biz_sha
            ON identities (business_key_sha256)
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_identities_confirmed_biz_sha
            ON identities (business_key_sha256)
            WHERE status = 'confirmed' AND business_key_sha256 IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS versions (
                record_version_id TEXT PRIMARY KEY,
                record_id TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                content_sha256 TEXT NOT NULL,
                version_json TEXT NOT NULL,
                UNIQUE (record_id, version_number)
            )
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_versions_record_num
            ON versions (record_id, version_number)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_versions_content_sha
            ON versions (content_sha256)
            """
        )

    def _open_write_index(self, scope: RecordScope) -> sqlite3.Connection:
        db_path = self._index_db_path(scope)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=15.0)
        return conn

    def _open_readonly_index(self, scope: RecordScope) -> sqlite3.Connection:
        return _connect_readonly_sqlite(self._index_db_path(scope), timeout=15.0)

    def _build_index_from_validated_json(self, scope: RecordScope) -> None:
        """Atomically create index.sqlite3 from already-validated authoritative JSON files."""
        scope_dir = self._scope_dir(scope)
        identities_dir = safe_resolve(scope_dir, "identities")
        versions_dir = safe_resolve(scope_dir, "versions")
        identity_files = sorted(identities_dir.glob("*.json")) if identities_dir.is_dir() else []
        version_files = sorted(versions_dir.glob("*.json")) if versions_dir.is_dir() else []

        scope_dir.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(prefix=".tmp-index-", suffix=".sqlite3", dir=scope_dir)
        os.close(fd)
        tmp_db = Path(raw_tmp)
        try:
            with closing(sqlite3.connect(str(tmp_db), timeout=15.0)) as conn:
                self._ensure_index_schema(conn)
                for id_file in identity_files:
                    item = load_json_model(id_file, RecordIdentity)
                    conn.execute(
                        """
                        INSERT INTO identities
                        (record_id, business_key_sha256, status, identity_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            str(item.record_id),
                            item.business_key_sha256,
                            item.status.value,
                            item.model_dump_json(),
                        ),
                    )
                for ver_file in version_files:
                    ver = load_json_model(ver_file, RecordVersion)
                    conn.execute(
                        """
                        INSERT INTO versions
                        (record_version_id, record_id, version_number, content_sha256, version_json)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            str(ver.record_version_id),
                            str(ver.identity.record_id),
                            ver.version_number,
                            ver.content_sha256,
                            ver.model_dump_json(),
                        ),
                    )
                conn.commit()
            os.replace(tmp_db, self._index_db_path(scope))
        except BaseException:
            tmp_db.unlink(missing_ok=True)
            raise

        try:
            fsync_directory(scope_dir)
        except OSError as exc:
            self._invalidate_scope_verified(scope)
            pending_path = self._pending_mutation_path(scope)
            if not pending_path.is_file():
                try:
                    write_marker_text(
                        pending_path,
                        json.dumps(
                            {
                                "operation": "index_rebuild",
                                "status": "reconciliation_required",
                                "error": str(exc),
                                "started_at": datetime.now(UTC).isoformat(),
                            },
                            indent=2,
                        ),
                    )
                except OSError:
                    pass
            raise RegistryConsistencyError(
                "INDEX_POST_REPLACE_FSYNC_FAILED: index.sqlite3 replacement succeeded but "
                f"directory fsync failed; reconciliation against disk is required: {exc}",
                diagnostics=(str(exc),),
            ) from exc

    def _ensure_scope_verified_locked(
        self,
        scope: RecordScope,
        *,
        for_write: bool,
    ) -> None:
        """Verify authoritative scope consistency without per-row inventory scans."""
        pending_path = self._pending_mutation_path(scope)
        if pending_path.is_file():
            self._invalidate_scope_verified(scope)
            raise RegistryConsistencyError(
                "REGISTRY_RECOVERY_REQUIRED: Incomplete historical registration marker "
                "detected in scope; authoritative access is blocked until explicit recovery.",
                diagnostics=(f"Pending mutation marker exists: {pending_path.name}",),
            )

        scope_dir = self._scope_dir(scope)
        sig = self._scope_state_signature(scope)
        db_path = self._index_db_path(scope)
        with self._verified_guard:
            cached = self._verified_scopes.get(scope_dir)

        if cached is not None and cached[0] == sig:
            if not for_write or db_path.is_file():
                return
            if cached[1]:
                with closing(self._open_write_index(scope)) as conn:
                    self._ensure_index_schema(conn)
                    conn.commit()
                self._mark_scope_verified(scope, is_empty=True)
                return

        inventory = self.inspect_scope_inventory(scope=scope)
        if not inventory.is_consistent:
            self._invalidate_scope_verified(scope)
            detail = "; ".join(inventory.inventory_errors) or "JSON/SQLite divergence detected."
            raise RegistryConsistencyError(
                f"REGISTRY_INVENTORY_INCONSISTENT: Scope lineage failed authoritative "
                f"reconciliation: {detail}",
                diagnostics=inventory.inventory_errors,
            )

        if db_path.is_file():
            if for_write:
                try:
                    with closing(self._open_write_index(scope)) as conn:
                        self._ensure_index_schema(conn)
                        conn.commit()
                except sqlite3.IntegrityError as exc:
                    self._invalidate_scope_verified(scope)
                    raise RegistryConsistencyError(
                        "REGISTRY_INVENTORY_INCONSISTENT: Existing SQLite index violates "
                        f"uniqueness constraints: {exc}",
                        diagnostics=(str(exc),),
                    ) from exc
                except sqlite3.Error as exc:
                    self._invalidate_scope_verified(scope)
                    raise RegistryConsistencyError(
                        f"REGISTRY_INVENTORY_INCONSISTENT: SQLite index schema check failed: {exc}",
                        diagnostics=(str(exc),),
                    ) from exc
        elif for_write:
            if inventory.is_empty:
                with closing(self._open_write_index(scope)) as conn:
                    self._ensure_index_schema(conn)
                    conn.commit()
            else:
                self._build_index_from_validated_json(scope)
        elif not inventory.is_empty:
            # Validated legacy JSON-only scope accessed read-only: build derived index safely.
            self._build_index_from_validated_json(scope)

        self._mark_scope_verified(scope, is_empty=inventory.is_empty)

    def _validate_dataset_revision_in_scope(
        self,
        *,
        scope: RecordScope,
        dataset_revision_id: UUID,
    ) -> None:
        if self._dataset_registry is None:
            return
        artifact = self._dataset_registry.get(
            factory_id=scope.factory_id,
            dataset_revision_id=dataset_revision_id,
        )
        meta = artifact.metadata
        for field in ("factory_id", "domain", "process", "dataset_id"):
            if getattr(meta, field) != getattr(scope, field):
                raise RegistryScopeError(
                    f"Source dataset revision '{dataset_revision_id}' scope mismatch for '{field}'."
                )

    @staticmethod
    def _sibling_dir_has_lineage_data(sibling_dir: Path) -> bool:
        for subdir_name in ("identities", "versions", "memberships"):
            subdir = sibling_dir / subdir_name
            if subdir.is_dir() and any(subdir.glob("*.json")):
                return True
        if (sibling_dir / ".pending_mutation.json").is_file():
            return True
        db_path = sibling_dir / "index.sqlite3"
        if db_path.is_file():
            try:
                with closing(_connect_readonly_sqlite(db_path, timeout=5.0)) as conn:
                    for table in ("identities", "versions"):
                        exists = conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                            (table,),
                        ).fetchone()
                        if exists is not None:
                            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                            if count > 0:
                                return True
            except sqlite3.Error:
                return True
        return False

    def inspect_scope_inventory(self, *, scope: RecordScope) -> ScopeLineageInventory:
        """Inspect persisted scope metadata read-only without creating files or SQLite DBs."""
        return self._inspect_scope_inventory_internal(scope=scope, ignore_pending_marker=False)

    def _inspect_scope_inventory_internal(
        self,
        *,
        scope: RecordScope,
        ignore_pending_marker: bool = False,
    ) -> ScopeLineageInventory:
        namespace_dir = self._namespace_dir(scope)
        sibling_versions: list[str] = []
        if namespace_dir.is_dir():
            for child in sorted(namespace_dir.iterdir(), key=lambda p: p.name):
                if child.is_dir() and child.name != scope.identity_version:
                    if self._sibling_dir_has_lineage_data(child):
                        sibling_versions.append(child.name)

        scope_dir = self._scope_dir(scope)
        identities_dir = safe_resolve(scope_dir, "identities")
        versions_dir = safe_resolve(scope_dir, "versions")
        memberships_dir = safe_resolve(scope_dir, "memberships")
        identity_files = sorted(identities_dir.glob("*.json")) if identities_dir.is_dir() else []
        version_files = sorted(versions_dir.glob("*.json")) if versions_dir.is_dir() else []
        membership_files = (
            sorted(memberships_dir.glob("*.json")) if memberships_dir.is_dir() else []
        )

        bk_versions: set[str] = set()
        bk_formats: set[FingerprintFormat] = set()
        content_versions: set[str] = set()
        has_unversioned = False
        has_unknown_fmt = False
        errors: list[str] = []
        json_identities: dict[str, RecordIdentity] = {}
        json_versions: dict[str, RecordVersion] = {}
        confirmed_bks: dict[str, str] = {}

        if not ignore_pending_marker and self._pending_mutation_path(scope).is_file():
            errors.append(
                "REGISTRY_RECOVERY_REQUIRED: Incomplete historical registration marker "
                "'.pending_mutation.json' exists in scope."
            )

        def _record_identity_meta(identity: RecordIdentity) -> None:
            nonlocal has_unversioned, has_unknown_fmt
            if identity.business_key_sha256 is None:
                return
            if identity.business_key_fingerprint_version is None:
                has_unversioned = True
            else:
                if identity.business_key_fingerprint_version not in SUPPORTED_FINGERPRINT_VERSIONS:
                    errors.append(
                        f"UNSUPPORTED_FINGERPRINT_VERSION: Identity '{identity.record_id}' has "
                        f"unsupported business_key_fingerprint_version "
                        f"'{identity.business_key_fingerprint_version}'."
                    )
                bk_versions.add(identity.business_key_fingerprint_version)
            resolved_fmt = identity.resolved_business_key_fingerprint_format
            if resolved_fmt == FingerprintFormat.UNKNOWN:
                has_unknown_fmt = True
            else:
                bk_formats.add(resolved_fmt)

        for id_file in identity_files:
            try:
                item = load_json_model(id_file, RecordIdentity)
            except (OSError, ValueError) as exc:
                errors.append(f"Corrupt or unreadable identity file '{id_file.name}': {exc}")
                continue
            if item.scope != scope:
                errors.append(f"Stored identity '{id_file.name}' scope mismatch.")
                continue
            rec_id_str = str(item.record_id)
            if id_file.stem != rec_id_str:
                errors.append(
                    f"Identity filename '{id_file.name}' does not match record_id '{rec_id_str}'."
                )
                continue
            json_identities[rec_id_str] = item
            _record_identity_meta(item)
            if item.eligible_for_automatic_matching and item.business_key_sha256 is not None:
                prior_rec = confirmed_bks.get(item.business_key_sha256)
                if prior_rec is not None and prior_rec != rec_id_str:
                    errors.append(
                        f"DUPLICATE_CONFIRMED_BUSINESS_KEY: Confirmed identities '{prior_rec}' "
                        f"and '{rec_id_str}' share business_key_sha256."
                    )
                else:
                    confirmed_bks[item.business_key_sha256] = rec_id_str

        versions_by_record: dict[str, list[RecordVersion]] = {}
        for ver_file in version_files:
            try:
                ver = load_json_model(ver_file, RecordVersion)
            except (OSError, ValueError) as exc:
                errors.append(f"Corrupt or unreadable version file '{ver_file.name}': {exc}")
                continue
            if ver.identity.scope != scope:
                errors.append(f"Stored version '{ver_file.name}' scope mismatch.")
                continue
            ver_id_str = str(ver.record_version_id)
            if ver_file.stem != ver_id_str:
                errors.append(
                    f"Version filename '{ver_file.name}' does not match "
                    f"record_version_id '{ver_id_str}'."
                )
                continue
            if ver.content_fingerprint_version not in SUPPORTED_FINGERPRINT_VERSIONS:
                errors.append(
                    f"UNSUPPORTED_FINGERPRINT_VERSION: Version '{ver_id_str}' has unsupported "
                    f"content_fingerprint_version '{ver.content_fingerprint_version}'."
                )
            rec_id_str = str(ver.identity.record_id)
            parent_identity = json_identities.get(rec_id_str)
            if parent_identity is None:
                errors.append(
                    f"ORPHAN_HISTORICAL_VERSION: Version '{ver_id_str}' references nonexistent "
                    f"identity '{rec_id_str}'."
                )
            elif parent_identity != ver.identity:
                errors.append(
                    f"ORPHAN_HISTORICAL_VERSION: Version '{ver_id_str}' embedded identity "
                    f"diverges from authoritative identity '{rec_id_str}'."
                )
            json_versions[ver_id_str] = ver
            versions_by_record.setdefault(rec_id_str, []).append(ver)
            content_versions.add(ver.content_fingerprint_version)
            _record_identity_meta(ver.identity)

        for rec_id_str, rec_versions in versions_by_record.items():
            rec_versions.sort(key=lambda v: (v.version_number, str(v.record_version_id)))
            seen_nums: set[int] = set()
            for v in rec_versions:
                if v.version_number in seen_nums:
                    errors.append(
                        f"DUPLICATE_VERSION_NUMBER: Record '{rec_id_str}' has duplicate "
                        f"version_number {v.version_number}."
                    )
                seen_nums.add(v.version_number)
            expected_nums = list(range(1, len(rec_versions) + 1))
            actual_nums = [v.version_number for v in rec_versions]
            if actual_nums != expected_nums:
                errors.append(
                    f"BROKEN_VERSION_CHAIN: Record '{rec_id_str}' has non-contiguous version "
                    f"numbers {actual_nums} (expected {expected_nums})."
                )
                continue
            if rec_versions[0].previous_version_id is not None:
                errors.append(
                    f"BROKEN_VERSION_CHAIN: Initial version of '{rec_id_str}' must not have "
                    "previous_version_id."
                )
            for idx in range(1, len(rec_versions)):
                prev_v = rec_versions[idx - 1]
                cur_v = rec_versions[idx]
                if cur_v.previous_version_id != prev_v.record_version_id:
                    errors.append(
                        f"BROKEN_VERSION_CHAIN: Record '{rec_id_str}' version "
                        f"{cur_v.version_number} previous_version_id does not match version "
                        f"{prev_v.version_number}."
                    )
                    continue
                try:
                    cur_v.validate_previous(prev_v)
                except ValueError as exc:
                    errors.append(
                        f"BROKEN_VERSION_CHAIN: Record '{rec_id_str}' version "
                        f"{cur_v.version_number} failed previous validation: {exc}"
                    )

        for mem_file in membership_files:
            try:
                manifest = load_json_model(mem_file, DatasetMembershipManifest)
            except (OSError, ValueError) as exc:
                errors.append(f"Corrupt or unreadable membership file '{mem_file.name}': {exc}")
                continue
            if manifest.scope != scope:
                errors.append(f"Stored membership '{mem_file.name}' scope mismatch.")
                continue
            if mem_file.stem != str(manifest.dataset_revision_id):
                errors.append(
                    f"Membership filename '{mem_file.name}' does not match "
                    f"dataset_revision_id '{manifest.dataset_revision_id}'."
                )
                continue
            for m in manifest.memberships:
                m_rec = str(m.record_id)
                m_ver = str(m.record_version_id)
                if m_rec not in json_identities:
                    errors.append(
                        f"INVALID_MEMBERSHIP_REFERENCE: Membership '{manifest.dataset_revision_id}'"
                        f" row {m.row_position} references nonexistent identity '{m_rec}'."
                    )
                ver_obj = json_versions.get(m_ver)
                if ver_obj is None:
                    errors.append(
                        f"INVALID_MEMBERSHIP_REFERENCE: Membership '{manifest.dataset_revision_id}'"
                        f" row {m.row_position} references nonexistent version '{m_ver}'."
                    )
                else:
                    try:
                        m.validate_record_version(ver_obj)
                    except ValueError as exc:
                        errors.append(
                            f"INVALID_MEMBERSHIP_REFERENCE: Membership "
                            f"'{manifest.dataset_revision_id}' row {m.row_position} failed "
                            f"version validation: {exc}"
                        )

        db_path = self._index_db_path(scope)
        index_present = db_path.is_file()
        index_id_count: int | None = None
        index_ver_count: int | None = None
        if index_present:
            try:
                with closing(_connect_readonly_sqlite(db_path, timeout=5.0)) as conn:
                    id_rows = conn.execute(
                        "SELECT record_id, business_key_sha256, status, identity_json "
                        "FROM identities"
                    ).fetchall()
                    ver_rows = conn.execute(
                        "SELECT record_version_id, record_id, version_number, "
                        "content_sha256, version_json FROM versions"
                    ).fetchall()
                index_id_count = len(id_rows)
                index_ver_count = len(ver_rows)
                db_id_keys = {row[0] for row in id_rows}
                db_ver_keys = {row[0] for row in ver_rows}
                if db_id_keys != set(json_identities):
                    errors.append(
                        "SQLite identities index does not match authoritative JSON identity files."
                    )
                else:
                    for rec_id_str, bk_sha, status_str, id_json in id_rows:
                        try:
                            db_item = RecordIdentity.model_validate_json(id_json)
                        except ValueError as exc:
                            errors.append(f"Corrupt SQLite identity_json for '{rec_id_str}': {exc}")
                            continue
                        if (
                            str(db_item.record_id) != rec_id_str
                            or db_item.business_key_sha256 != bk_sha
                            or db_item.status.value != status_str
                            or db_item != json_identities[rec_id_str]
                        ):
                            errors.append(
                                f"SQLite identity metadata for '{rec_id_str}' diverges from "
                                "authoritative JSON file."
                            )
                if db_ver_keys != set(json_versions):
                    errors.append(
                        "SQLite versions index does not match authoritative JSON version files."
                    )
                else:
                    for ver_id_str, rec_id_str, ver_num, content_sha, ver_json in ver_rows:
                        try:
                            db_ver = RecordVersion.model_validate_json(ver_json)
                        except ValueError as exc:
                            errors.append(f"Corrupt SQLite version_json for '{ver_id_str}': {exc}")
                            continue
                        if (
                            str(db_ver.record_version_id) != ver_id_str
                            or str(db_ver.identity.record_id) != rec_id_str
                            or db_ver.version_number != ver_num
                            or db_ver.content_sha256 != content_sha
                            or db_ver != json_versions[ver_id_str]
                        ):
                            errors.append(
                                f"SQLite version metadata for '{ver_id_str}' diverges from "
                                "authoritative JSON file."
                            )
            except sqlite3.Error as exc:
                errors.append(f"Unreadable SQLite lineage index: {exc}")

        inventory = ScopeLineageInventory(
            identity_count=len(identity_files),
            version_count=len(version_files),
            business_key_versions=frozenset(bk_versions),
            business_key_formats=frozenset(bk_formats),
            content_fingerprint_versions=frozenset(content_versions),
            has_unversioned_identities=has_unversioned,
            has_unknown_business_key_formats=has_unknown_fmt,
            sibling_identity_versions=tuple(sibling_versions),
            index_present=index_present,
            index_identity_count=index_id_count,
            index_version_count=index_ver_count,
            inventory_errors=tuple(errors),
        )
        if (
            not ignore_pending_marker
            and inventory.is_consistent
            and scope_dir in self._active_locked_scopes()
        ):
            self._mark_scope_verified(scope, is_empty=inventory.is_empty)
        return inventory

    def _validate_pending_marker_for_clear(self, scope: RecordScope, pending_path: Path) -> None:
        """Verify whether the pending operation in .pending_mutation.json is resolvable."""
        try:
            raw = pending_path.read_text(encoding="utf-8")
            marker = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                "REGISTRY_RECOVERY_REQUIRED: Corrupt pending mutation marker "
                f"'{pending_path.name}': {exc}",
                diagnostics=(str(exc),),
            ) from exc

        if not isinstance(marker, dict):
            raise RegistryConsistencyError(
                "REGISTRY_RECOVERY_REQUIRED: Pending mutation marker must be a JSON object."
            )

        status = marker.get("status")
        if status == "rollback_incomplete":
            raise RegistryConsistencyError(
                "REGISTRY_RECOVERY_REQUIRED: Prior operation rollback failed; manual audit "
                "required before clearing pending marker.",
                diagnostics=tuple(str(err) for err in marker.get("rollback_errors", ())),
            )

        operation = marker.get("operation")
        if operation == "register_batch":
            has_expected_targets = any(
                key in marker for key in ("identities", "versions", "manifest_revision_id")
            )
            if has_expected_targets:
                expected_ids = marker.get("identities") or ()
                expected_vers = marker.get("versions") or ()
                expected_manifest = marker.get("manifest_revision_id")
                target_paths: list[Path] = []
                for rid in expected_ids:
                    target_paths.append(self._identity_path(scope, UUID(str(rid))))
                for vid in expected_vers:
                    target_paths.append(self._version_path(scope, UUID(str(vid))))
                if expected_manifest is not None:
                    target_paths.append(self._membership_path(scope, UUID(str(expected_manifest))))
                if target_paths:
                    present_count = sum(1 for p in target_paths if p.is_file())
                    if 0 < present_count < len(target_paths):
                        missing = [p.name for p in target_paths if not p.is_file()]
                        raise RegistryConsistencyError(
                            "INCOMPLETE_BATCH_OPERATION: Interrupted register_batch left a "
                            "partial multi-file publication on disk; index rebuild alone cannot "
                            "restore missing batch records.",
                            diagnostics=tuple(missing[:20]),
                        )

    def rebuild_scope_index(
        self,
        *,
        scope: RecordScope,
        authorized_by: str,
        reason: str,
        clear_pending_marker: bool = False,
    ) -> ScopeLineageInventory:
        """Explicitly authorized recovery operation to rebuild index.sqlite3 from valid JSON.

        Never deletes, re-keys, or modifies authoritative JSON files. Preserves the
        pending recovery marker until index build, publication, and verification complete,
        and refuses to clear markers representing unresolvable partial batch operations.
        """
        if not authorized_by or not authorized_by.strip():
            raise ValueError("rebuild_scope_index requires a non-empty authorized_by actor.")
        if not reason or not reason.strip():
            raise ValueError("rebuild_scope_index requires a non-empty audit reason.")

        with self.scope_registration_lock(scope):
            self._invalidate_scope_verified(scope)
            pending_path = self._pending_mutation_path(scope)
            if pending_path.is_file():
                if not clear_pending_marker:
                    raise RegistryConsistencyError(
                        "REGISTRY_RECOVERY_REQUIRED: Pending mutation marker exists; pass "
                        "clear_pending_marker=True only after auditing authoritative JSON files."
                    )
                self._validate_pending_marker_for_clear(scope, pending_path)

            # Inspect JSON integrity before building replacement index.
            db_path = self._index_db_path(scope)
            inv_before = self._inspect_scope_inventory_internal(
                scope=scope, ignore_pending_marker=True
            )
            json_errors = tuple(
                err
                for err in inv_before.inventory_errors
                if not err.startswith("SQLite ")
                and not err.startswith("Unreadable SQLite ")
                and not err.startswith("Corrupt SQLite ")
                and not err.startswith("INDEX_POST_REPLACE_FSYNC_FAILED")
            )
            if json_errors:
                raise RegistryConsistencyError(
                    "Authoritative JSON lineage state is invalid; refusing automated index "
                    f"rebuild: {'; '.join(json_errors)}",
                    diagnostics=json_errors,
                )

            cleared_marker: str | None = None
            try:
                if inv_before.is_empty:
                    db_path.unlink(missing_ok=True)
                    fsync_directory(self._scope_dir(scope))
                else:
                    self._build_index_from_validated_json(scope)

                inv_pre_clear = self._inspect_scope_inventory_internal(
                    scope=scope, ignore_pending_marker=True
                )
                if not inv_pre_clear.is_consistent:
                    raise RegistryConsistencyError(
                        "Index rebuild completed but pre-clear SQLite/JSON verification failed.",
                        diagnostics=inv_pre_clear.inventory_errors,
                    )

                if clear_pending_marker and pending_path.is_file():
                    cleared_marker = pending_path.read_text(encoding="utf-8")
                    pending_path.unlink()
                    fsync_directory(self._scope_dir(scope))

                inv_after = self.inspect_scope_inventory(scope=scope)
                if not inv_after.is_consistent:
                    raise RegistryConsistencyError(
                        "Index rebuild completed but post-rebuild verification failed.",
                        diagnostics=inv_after.inventory_errors,
                    )
            except BaseException:
                self._invalidate_scope_verified(scope)
                if cleared_marker is not None and not pending_path.exists():
                    write_marker_text(pending_path, cleared_marker)
                raise

            self._mark_scope_verified(scope, is_empty=inv_after.is_empty)
            return inv_after

    def _find_identities_by_business_key_unlocked(
        self,
        scope: RecordScope,
        business_key_sha256: SHA256Digest,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> list[RecordIdentity]:
        db_path = self._index_db_path(scope)
        if not db_path.is_file():
            return []
        if conn is not None:
            rows = conn.execute(
                "SELECT identity_json FROM identities WHERE business_key_sha256 = ?",
                (business_key_sha256,),
            ).fetchall()
        else:
            with closing(self._open_readonly_index(scope)) as ro_conn:
                rows = ro_conn.execute(
                    "SELECT identity_json FROM identities WHERE business_key_sha256 = ?",
                    (business_key_sha256,),
                ).fetchall()
        return [RecordIdentity.model_validate_json(row[0]) for row in rows]

    def _find_identities_by_business_key(
        self, scope: RecordScope, business_key_sha256: SHA256Digest
    ) -> list[RecordIdentity]:
        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)
            return self._find_identities_by_business_key_unlocked(scope, business_key_sha256)

    def _get_identity_unlocked(self, *, scope: RecordScope, record_id: UUID) -> RecordIdentity:
        path = self._identity_path(scope, record_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Record identity '{record_id}' not found in scope.")
        identity = load_json_model(path, RecordIdentity)
        if identity.scope != scope:
            raise RegistryScopeError("Stored record identity scope mismatch.")
        return identity

    def _get_version_unlocked(
        self, *, scope: RecordScope, record_version_id: UUID
    ) -> RecordVersion:
        path = self._version_path(scope, record_version_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Record version '{record_version_id}' not found in scope.")
        version = load_json_model(path, RecordVersion)
        if version.identity.scope != scope:
            raise RegistryScopeError("Stored record version scope mismatch.")
        return version

    def _get_versions_unlocked(
        self,
        *,
        scope: RecordScope,
        record_id: UUID,
        conn: sqlite3.Connection | None = None,
    ) -> tuple[RecordVersion, ...]:
        self._get_identity_unlocked(scope=scope, record_id=record_id)
        if not self._index_db_path(scope).is_file():
            return ()
        if conn is not None:
            rows = conn.execute(
                """
                SELECT version_json FROM versions
                WHERE record_id = ?
                ORDER BY version_number ASC
                """,
                (str(record_id),),
            ).fetchall()
        else:
            with closing(self._open_readonly_index(scope)) as ro_conn:
                rows = ro_conn.execute(
                    """
                    SELECT version_json FROM versions
                    WHERE record_id = ?
                    ORDER BY version_number ASC
                    """,
                    (str(record_id),),
                ).fetchall()
        return tuple(RecordVersion.model_validate_json(row[0]) for row in rows)

    def match(
        self,
        *,
        scope: RecordScope,
        business_key_sha256: SHA256Digest | None,
        content_sha256: SHA256Digest,
        content_fingerprint_version: ContractVersion,
        business_key_fingerprint_version: ContractVersion | None = None,
        business_key_fingerprint_format: FingerprintFormat | None = None,
    ) -> RecordMatchResult:
        if business_key_sha256 is None:
            return RecordMatchResult(
                status=RecordMatchStatus.UNVERIFIED,
                reason="Business key fingerprint is unavailable; identity requires review.",
            )

        if not self._scope_dir(scope).is_dir():
            return RecordMatchResult(status=RecordMatchStatus.NEW_RECORD)

        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)
            db_path = self._index_db_path(scope)
            if not db_path.is_file():
                return RecordMatchResult(status=RecordMatchStatus.NEW_RECORD)

            with closing(self._open_readonly_index(scope)) as conn:
                candidates = self._find_identities_by_business_key_unlocked(
                    scope, business_key_sha256, conn=conn
                )

                if not candidates:
                    return RecordMatchResult(status=RecordMatchStatus.NEW_RECORD)

                if len(candidates) > 1 or any(
                    item.status == RecordIdentityStatus.AMBIGUOUS for item in candidates
                ):
                    return RecordMatchResult(
                        status=RecordMatchStatus.AMBIGUOUS,
                        reason="Business key matches ambiguous or multiple record identities.",
                    )

                identity = candidates[0]
                if identity.status != RecordIdentityStatus.CONFIRMED:
                    return RecordMatchResult(
                        status=RecordMatchStatus.UNVERIFIED,
                        reason="Matched record identity is unverified.",
                    )

                version_rows = conn.execute(
                    """
                    SELECT version_json FROM versions
                    WHERE record_id = ?
                    ORDER BY version_number ASC
                    """,
                    (str(identity.record_id),),
                ).fetchall()
                versions = tuple(RecordVersion.model_validate_json(row[0]) for row in version_rows)

        if not versions:
            if (
                business_key_fingerprint_version is not None
                and identity.business_key_fingerprint_version != business_key_fingerprint_version
            ) or (
                business_key_fingerprint_format is not None
                and identity.resolved_business_key_fingerprint_format
                != business_key_fingerprint_format
            ):
                return RecordMatchResult(
                    status=RecordMatchStatus.MIGRATION_REQUIRED,
                    reason=(
                        "Business key fingerprint version or format changed or is unspecified; "
                        "explicit migration required."
                    ),
                )
            return RecordMatchResult(
                status=RecordMatchStatus.UNVERIFIED,
                reason="Confirmed identity has no registered content versions yet.",
            )

        latest = versions[-1]
        if (
            business_key_fingerprint_version is not None
            and identity.business_key_fingerprint_version != business_key_fingerprint_version
        ) or (
            business_key_fingerprint_format is not None
            and identity.resolved_business_key_fingerprint_format != business_key_fingerprint_format
        ):
            return RecordMatchResult(
                status=RecordMatchStatus.MIGRATION_REQUIRED,
                matched_version=latest,
                reason=(
                    "Business key fingerprint version or format changed or is unspecified; "
                    "explicit migration required."
                ),
            )

        if latest.content_fingerprint_version != content_fingerprint_version:
            return RecordMatchResult(
                status=RecordMatchStatus.MIGRATION_REQUIRED,
                matched_version=latest,
                reason="Content fingerprint version changed; explicit migration required.",
            )

        if latest.content_sha256 == content_sha256:
            return RecordMatchResult(
                status=RecordMatchStatus.EXACT_MATCH,
                matched_version=latest,
            )

        if any(
            ver.content_sha256 == content_sha256
            and ver.content_fingerprint_version == content_fingerprint_version
            for ver in versions[:-1]
        ):
            return RecordMatchResult(
                status=RecordMatchStatus.CONTENT_CHANGED,
                matched_version=latest,
                reason=(
                    "Incoming content matches an older historical version rather than "
                    "the latest version; explicit review required."
                ),
            )

        return RecordMatchResult(
            status=RecordMatchStatus.CONTENT_CHANGED,
            matched_version=latest,
            reason="Incoming content differs from the latest registered version.",
        )

    def register_identity(
        self,
        *,
        scope: RecordScope,
        identity: RecordIdentity,
    ) -> RecordIdentity:
        if identity.scope != scope:
            raise RegistryScopeError("Record identity scope does not match requested scope.")

        with self.scope_registration_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=True)
            path = self._identity_path(scope, identity.record_id)
            if path.is_file():
                existing = load_json_model(path, RecordIdentity)
                if existing == identity:
                    return existing
                raise RegistryConflictError("Conflicting metadata for existing record identity.")

            if (
                identity.eligible_for_automatic_matching
                and identity.business_key_sha256 is not None
            ):
                for existing in self._find_identities_by_business_key_unlocked(
                    scope, identity.business_key_sha256
                ):
                    if existing.eligible_for_automatic_matching:
                        raise RegistryConflictError(
                            "Business key fingerprint already belongs to a confirmed identity."
                        )

            self._invalidate_scope_verified(scope)
            marker_path = self._pending_mutation_path(scope)
            write_marker_text(
                marker_path,
                json.dumps(
                    {
                        "operation": "register_identity",
                        "record_id": str(identity.record_id),
                        "started_at": datetime.now(UTC).isoformat(),
                    }
                ),
            )
            created_json = False
            try:
                atomic_write_text(path, identity.model_dump_json(indent=2))
                created_json = True
                with closing(self._open_write_index(scope)) as conn:
                    try:
                        conn.execute(
                            """
                            INSERT INTO identities
                            (record_id, business_key_sha256, status, identity_json)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                str(identity.record_id),
                                identity.business_key_sha256,
                                identity.status.value,
                                identity.model_dump_json(),
                            ),
                        )
                        conn.commit()
                    except sqlite3.IntegrityError as exc:
                        conn.rollback()
                        raise RegistryConflictError(
                            f"Identity uniqueness constraint violated: {exc}"
                        ) from exc
            except BaseException:
                self._invalidate_scope_verified(scope)
                rollback_failed = False
                if created_json:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        rollback_failed = True
                if not rollback_failed:
                    try:
                        marker_path.unlink(missing_ok=True)
                        fsync_directory(self._scope_dir(scope))
                    except OSError:
                        pass
                raise

            try:
                marker_path.unlink(missing_ok=True)
                fsync_directory(self._scope_dir(scope))
            except BaseException:
                self._invalidate_scope_verified(scope)
                raise
            self._mark_scope_verified(scope)
            return identity

    def register_version(
        self,
        *,
        scope: RecordScope,
        version: RecordVersion,
    ) -> RecordVersion:
        if version.identity.scope != scope:
            raise RegistryScopeError("Record version scope does not match requested scope.")

        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=True)
            self._validate_dataset_revision_in_scope(
                scope=scope,
                dataset_revision_id=version.source_dataset_revision_id,
            )

            registered_identity = self._get_identity_unlocked(
                scope=scope,
                record_id=version.identity.record_id,
            )
            if registered_identity != version.identity:
                raise RegistryConflictError(
                    "Record version identity does not match registered identity."
                )

            version_path = self._version_path(scope, version.record_version_id)
            if version_path.is_file():
                existing = load_json_model(version_path, RecordVersion)
                if existing == version:
                    return existing
                raise RegistryConflictError("Conflicting metadata for existing record_version_id.")

            existing_versions = self._get_versions_unlocked(
                scope=scope,
                record_id=version.identity.record_id,
            )

            if version.version_number == 1:
                if existing_versions:
                    latest = existing_versions[-1]
                    if (
                        latest.content_sha256 == version.content_sha256
                        and latest.content_fingerprint_version
                        == version.content_fingerprint_version
                    ):
                        return latest
                    raise RegistryConflictError(
                        "Initial version already exists with different content."
                    )
            else:
                if not existing_versions:
                    raise RegistryNotFoundError(
                        "Cannot register updated version without an existing initial version."
                    )
                latest = existing_versions[-1]
                if (
                    latest.content_sha256 == version.content_sha256
                    and latest.content_fingerprint_version == version.content_fingerprint_version
                ):
                    return latest
                if version.previous_version_id != latest.record_version_id:
                    raise RegistryConflictError(
                        "Updated record version must extend the latest registered version."
                    )
                try:
                    version.validate_previous(latest)
                except ValueError as exc:
                    raise RegistryConflictError(str(exc)) from exc

            self._invalidate_scope_verified(scope)
            marker_path = self._pending_mutation_path(scope)
            write_marker_text(
                marker_path,
                json.dumps(
                    {
                        "operation": "register_version",
                        "record_version_id": str(version.record_version_id),
                        "started_at": datetime.now(UTC).isoformat(),
                    }
                ),
            )
            created_json = False
            try:
                atomic_write_text(version_path, version.model_dump_json(indent=2))
                created_json = True
                with closing(self._open_write_index(scope)) as conn:
                    try:
                        conn.execute(
                            """
                            INSERT INTO versions
                            (record_version_id, record_id, version_number,
                             content_sha256, version_json)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                str(version.record_version_id),
                                str(version.identity.record_id),
                                version.version_number,
                                version.content_sha256,
                                version.model_dump_json(),
                            ),
                        )
                        conn.commit()
                    except sqlite3.IntegrityError as exc:
                        conn.rollback()
                        raise RegistryConflictError(
                            f"Version uniqueness constraint violated: {exc}"
                        ) from exc
            except BaseException:
                self._invalidate_scope_verified(scope)
                rollback_failed = False
                if created_json:
                    try:
                        version_path.unlink(missing_ok=True)
                    except OSError:
                        rollback_failed = True
                if not rollback_failed:
                    try:
                        marker_path.unlink(missing_ok=True)
                        fsync_directory(self._scope_dir(scope))
                    except OSError:
                        pass
                raise

            try:
                marker_path.unlink(missing_ok=True)
                fsync_directory(self._scope_dir(scope))
            except BaseException:
                self._invalidate_scope_verified(scope)
                raise
            self._mark_scope_verified(scope)
            return version

    def get_identity(
        self,
        *,
        scope: RecordScope,
        record_id: UUID,
    ) -> RecordIdentity:
        if not self._scope_dir(scope).is_dir():
            raise RegistryNotFoundError(f"Record identity '{record_id}' not found in scope.")
        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)
            return self._get_identity_unlocked(scope=scope, record_id=record_id)

    def get_version(
        self,
        *,
        scope: RecordScope,
        record_version_id: UUID,
    ) -> RecordVersion:
        if not self._scope_dir(scope).is_dir():
            raise RegistryNotFoundError(f"Record version '{record_version_id}' not found in scope.")
        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)
            return self._get_version_unlocked(scope=scope, record_version_id=record_version_id)

    def get_versions(
        self,
        *,
        scope: RecordScope,
        record_id: UUID,
    ) -> tuple[RecordVersion, ...]:
        if not self._scope_dir(scope).is_dir():
            raise RegistryNotFoundError(f"Record identity '{record_id}' not found in scope.")
        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)
            return self._get_versions_unlocked(scope=scope, record_id=record_id)

    def register_membership(
        self,
        *,
        scope: RecordScope,
        manifest: DatasetMembershipManifest,
    ) -> None:
        if manifest.scope != scope:
            raise RegistryScopeError("Membership manifest scope does not match requested scope.")

        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)

            if self._dataset_registry is not None:
                artifact = self._dataset_registry.get(
                    factory_id=scope.factory_id,
                    dataset_revision_id=manifest.dataset_revision_id,
                )
                try:
                    manifest.validate_artifact(artifact)
                except ValueError as exc:
                    raise RegistryConflictError(str(exc)) from exc

            for membership in manifest.memberships:
                version = self._get_version_unlocked(
                    scope=scope,
                    record_version_id=membership.record_version_id,
                )
                try:
                    membership.validate_record_version(version)
                except ValueError as exc:
                    raise RegistryConflictError(str(exc)) from exc

            path = self._membership_path(scope, manifest.dataset_revision_id)
            if path.is_file():
                existing = load_json_model(path, DatasetMembershipManifest)
                if existing == manifest:
                    return
                raise RegistryConflictError(
                    "Conflicting membership manifest for existing dataset revision."
                )

            atomic_write_text(path, manifest.model_dump_json(indent=2))
            self._mark_scope_verified(scope)

    def get_membership(
        self,
        *,
        scope: RecordScope,
        dataset_revision_id: UUID,
    ) -> DatasetMembershipManifest:
        if not self._scope_dir(scope).is_dir():
            raise RegistryNotFoundError(
                f"Membership manifest for '{dataset_revision_id}' not found in scope."
            )
        with self._acquire_scope_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=False)
            path = self._membership_path(scope, dataset_revision_id)
            if not path.is_file():
                raise RegistryNotFoundError(
                    f"Membership manifest for '{dataset_revision_id}' not found in scope."
                )
            manifest = load_json_model(path, DatasetMembershipManifest)
            if manifest.scope != scope:
                raise RegistryScopeError("Stored membership manifest scope mismatch.")
            return manifest

    def register_batch(
        self,
        *,
        scope: RecordScope,
        identities: tuple[RecordIdentity, ...] = (),
        versions: tuple[RecordVersion, ...] = (),
        manifest: DatasetMembershipManifest | None = None,
    ) -> DatasetMembershipManifest | None:
        """Pre-validate and atomically persist identities, versions, and membership manifest.

        All validation runs in memory under scope-family and scope locks BEFORE any
        filesystem or SQLite mutation. Returns the canonical persisted manifest (if provided).
        """
        for identity in identities:
            if identity.scope != scope:
                raise RegistryScopeError("Record identity scope does not match requested scope.")
        for version in versions:
            if version.identity.scope != scope:
                raise RegistryScopeError("Record version scope does not match requested scope.")
        if manifest is not None and manifest.scope != scope:
            raise RegistryScopeError("Membership manifest scope does not match requested scope.")

        with self.scope_registration_lock(scope):
            self._ensure_scope_verified_locked(scope, for_write=True)

            if self._dataset_registry is not None:
                checked_revs: set[UUID] = set()
                if manifest is not None:
                    artifact = self._dataset_registry.get(
                        factory_id=scope.factory_id,
                        dataset_revision_id=manifest.dataset_revision_id,
                    )
                    try:
                        manifest.validate_artifact(artifact)
                    except ValueError as exc:
                        raise RegistryConflictError(str(exc)) from exc
                    checked_revs.add(manifest.dataset_revision_id)
                for version in versions:
                    if version.source_dataset_revision_id not in checked_revs:
                        self._validate_dataset_revision_in_scope(
                            scope=scope,
                            dataset_revision_id=version.source_dataset_revision_id,
                        )
                        checked_revs.add(version.source_dataset_revision_id)

            # Phase 1: Complete in-memory pre-validation and mutation planning (ZERO disk writes).
            staged_identities: dict[UUID, RecordIdentity] = {}
            new_identities_to_write: list[tuple[Path, RecordIdentity]] = []
            staged_biz_keys: set[str] = set()

            staged_versions: dict[UUID, RecordVersion] = {}
            canonical_version_by_input_id: dict[UUID, RecordVersion] = {}
            new_versions_to_write: list[tuple[Path, RecordVersion]] = []
            staged_record_versions: dict[UUID, list[RecordVersion]] = {}

            with closing(self._open_write_index(scope)) as conn:
                for identity in identities:
                    id_path = self._identity_path(scope, identity.record_id)
                    if id_path.is_file():
                        existing = load_json_model(id_path, RecordIdentity)
                        if existing != identity:
                            raise RegistryConflictError(
                                "Conflicting metadata for existing record identity."
                            )
                        staged_identities[identity.record_id] = existing
                        continue
                    if identity.record_id in staged_identities:
                        if staged_identities[identity.record_id] != identity:
                            raise RegistryConflictError("Conflicting record identity within batch.")
                        continue
                    if (
                        identity.eligible_for_automatic_matching
                        and identity.business_key_sha256 is not None
                    ):
                        if identity.business_key_sha256 in staged_biz_keys:
                            raise RegistryConflictError(
                                "Business key fingerprint already belongs to a confirmed identity."
                            )
                        for row in conn.execute(
                            "SELECT identity_json FROM identities WHERE business_key_sha256 = ?",
                            (identity.business_key_sha256,),
                        ).fetchall():
                            existing = RecordIdentity.model_validate_json(row[0])
                            if existing.eligible_for_automatic_matching:
                                raise RegistryConflictError(
                                    "Business key fingerprint already belongs "
                                    "to a confirmed identity."
                                )
                        staged_biz_keys.add(identity.business_key_sha256)

                    staged_identities[identity.record_id] = identity
                    new_identities_to_write.append((id_path, identity))

                for version in versions:
                    rec_id = version.identity.record_id
                    reg_id = staged_identities.get(rec_id)
                    if reg_id is None:
                        reg_id = self._get_identity_unlocked(scope=scope, record_id=rec_id)
                    if reg_id != version.identity:
                        raise RegistryConflictError(
                            "Record version identity does not match registered identity."
                        )

                    ver_path = self._version_path(scope, version.record_version_id)
                    if ver_path.is_file():
                        existing_ver = load_json_model(ver_path, RecordVersion)
                        if existing_ver != version:
                            raise RegistryConflictError(
                                "Conflicting metadata for existing record_version_id."
                            )
                        staged_versions[existing_ver.record_version_id] = existing_ver
                        canonical_version_by_input_id[version.record_version_id] = existing_ver
                        continue

                    if version.record_version_id in staged_versions:
                        if staged_versions[version.record_version_id] != version:
                            raise RegistryConflictError("Conflicting record version within batch.")
                        continue

                    prior_rows = conn.execute(
                        """
                        SELECT version_json FROM versions
                        WHERE record_id = ?
                        ORDER BY version_number ASC
                        """,
                        (str(rec_id),),
                    ).fetchall()
                    prior_versions = [RecordVersion.model_validate_json(r[0]) for r in prior_rows]
                    prior_versions.extend(staged_record_versions.get(rec_id, ()))

                    if version.version_number == 1:
                        if prior_versions:
                            latest = prior_versions[-1]
                            if (
                                latest.content_sha256 == version.content_sha256
                                and latest.content_fingerprint_version
                                == version.content_fingerprint_version
                            ):
                                staged_versions[latest.record_version_id] = latest
                                canonical_version_by_input_id[version.record_version_id] = latest
                                continue
                            raise RegistryConflictError(
                                "Initial version already exists with different content."
                            )
                    else:
                        if not prior_versions:
                            raise RegistryNotFoundError(
                                "Cannot register updated version without an "
                                "existing initial version."
                            )
                        latest = prior_versions[-1]
                        if (
                            latest.content_sha256 == version.content_sha256
                            and latest.content_fingerprint_version
                            == version.content_fingerprint_version
                        ):
                            staged_versions[latest.record_version_id] = latest
                            canonical_version_by_input_id[version.record_version_id] = latest
                            continue
                        if version.previous_version_id != latest.record_version_id:
                            raise RegistryConflictError(
                                "Updated record version must extend the latest registered version."
                            )
                        try:
                            version.validate_previous(latest)
                        except ValueError as exc:
                            raise RegistryConflictError(str(exc)) from exc

                    staged_versions[version.record_version_id] = version
                    canonical_version_by_input_id[version.record_version_id] = version
                    staged_record_versions.setdefault(rec_id, []).append(version)
                    new_versions_to_write.append((ver_path, version))

                canonical_manifest: DatasetMembershipManifest | None = None
                mem_path: Path | None = None
                write_manifest = False
                if manifest is not None:
                    resolved_memberships = []
                    for membership in manifest.memberships:
                        ver = canonical_version_by_input_id.get(membership.record_version_id)
                        if ver is None:
                            ver = staged_versions.get(membership.record_version_id)
                        if ver is None:
                            ver = self._get_version_unlocked(
                                scope=scope,
                                record_version_id=membership.record_version_id,
                            )
                        effective_membership = (
                            membership.model_copy(
                                update={"record_version_id": ver.record_version_id}
                            )
                            if membership.record_version_id != ver.record_version_id
                            else membership
                        )
                        try:
                            effective_membership.validate_record_version(ver)
                        except ValueError as exc:
                            raise RegistryConflictError(str(exc)) from exc
                        resolved_memberships.append(effective_membership)

                    canonical_manifest = DatasetMembershipManifest(
                        dataset_revision_id=manifest.dataset_revision_id,
                        scope=manifest.scope,
                        memberships=tuple(resolved_memberships),
                    )
                    mem_path = self._membership_path(scope, canonical_manifest.dataset_revision_id)
                    if mem_path.is_file():
                        existing_mem = load_json_model(mem_path, DatasetMembershipManifest)
                        if existing_mem != canonical_manifest:
                            raise RegistryConflictError(
                                "Conflicting membership manifest for existing dataset revision."
                            )
                    else:
                        write_manifest = True

                # No new mutations required -> return canonical manifest cleanly.
                if not new_identities_to_write and not new_versions_to_write and not write_manifest:
                    return canonical_manifest

                # Phase 2: Durable marker + filesystem writes + SQLite commit.
                self._invalidate_scope_verified(scope)
                marker_path = self._pending_mutation_path(scope)
                write_marker_text(
                    marker_path,
                    json.dumps(
                        {
                            "operation": "register_batch",
                            "identities": [str(i.record_id) for _, i in new_identities_to_write],
                            "versions": [
                                str(v.record_version_id) for _, v in new_versions_to_write
                            ],
                            "manifest_revision_id": (
                                str(canonical_manifest.dataset_revision_id)
                                if canonical_manifest is not None and write_manifest
                                else None
                            ),
                            "started_at": datetime.now(UTC).isoformat(),
                        },
                        indent=2,
                    ),
                )

                created_paths: list[Path] = []
                try:
                    for id_path, identity in new_identities_to_write:
                        atomic_write_text(id_path, identity.model_dump_json(indent=2))
                        created_paths.append(id_path)
                        conn.execute(
                            """
                            INSERT INTO identities
                            (record_id, business_key_sha256, status, identity_json)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                str(identity.record_id),
                                identity.business_key_sha256,
                                identity.status.value,
                                identity.model_dump_json(),
                            ),
                        )

                    for ver_path, version in new_versions_to_write:
                        atomic_write_text(ver_path, version.model_dump_json(indent=2))
                        created_paths.append(ver_path)
                        conn.execute(
                            """
                            INSERT INTO versions
                            (record_version_id, record_id, version_number,
                             content_sha256, version_json)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                str(version.record_version_id),
                                str(version.identity.record_id),
                                version.version_number,
                                version.content_sha256,
                                version.model_dump_json(),
                            ),
                        )

                    if write_manifest and mem_path is not None and canonical_manifest is not None:
                        atomic_write_text(mem_path, canonical_manifest.model_dump_json(indent=2))
                        created_paths.append(mem_path)

                    conn.commit()
                except BaseException as exc:
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                    self._invalidate_scope_verified(scope)
                    rollback_errors: list[str] = []
                    for created in reversed(created_paths):
                        try:
                            created.unlink(missing_ok=True)
                        except OSError as unlink_exc:
                            rollback_errors.append(f"{created.name}: {unlink_exc}")
                    if not rollback_errors:
                        marker_path.unlink(missing_ok=True)
                        fsync_directory(self._scope_dir(scope))
                    else:
                        try:
                            write_marker_text(
                                marker_path,
                                json.dumps(
                                    {
                                        "operation": "register_batch",
                                        "status": "rollback_incomplete",
                                        "rollback_errors": rollback_errors,
                                    },
                                    indent=2,
                                ),
                            )
                        except OSError:
                            pass
                    if isinstance(exc, sqlite3.IntegrityError):
                        raise RegistryConflictError(
                            f"Batch SQLite uniqueness constraint violated: {exc}"
                        ) from exc
                    raise

                try:
                    marker_path.unlink(missing_ok=True)
                    fsync_directory(self._scope_dir(scope))
                except BaseException:
                    self._invalidate_scope_verified(scope)
                    raise
                self._mark_scope_verified(scope)
                return canonical_manifest

    @staticmethod
    def _prediction_batches_equivalent(
        existing: PredictionObservationBatch,
        incoming: PredictionObservationBatch,
    ) -> bool:
        """Compare authoritative prediction observation provenance independent of tuple order."""
        if (
            existing.scope != incoming.scope
            or existing.prediction_dataset_revision_id != incoming.prediction_dataset_revision_id
            or existing.row_count != incoming.row_count
        ):
            return False
        existing_by_pos = existing.observations_by_row_position
        incoming_by_pos = incoming.observations_by_row_position
        if set(existing_by_pos) != set(incoming_by_pos):
            return False
        for pos, ex in existing_by_pos.items():
            inc = incoming_by_pos[pos]
            if (
                ex.scope != inc.scope
                or ex.prediction_dataset_revision_id != inc.prediction_dataset_revision_id
                or ex.row_position != inc.row_position
                or ex.observation_id != inc.observation_id
                or ex.business_key_sha256 != inc.business_key_sha256
                or ex.prediction_input_sha256 != inc.prediction_input_sha256
                or ex.prediction_fingerprint_version != inc.prediction_fingerprint_version
            ):
                return False
        return True

    def register_prediction_observations(
        self,
        *,
        scope: RecordScope,
        batch: PredictionObservationBatch,
        verified_registration: VerifiedObservationRegistration | None = None,
    ) -> PredictionObservationBatch:
        """Persist immutable PredictionObservationBatch idempotently, isolated from history."""
        if batch.scope != scope:
            raise RegistryScopeError(
                "PredictionObservationBatch scope does not match requested scope."
            )
        if batch.row_count == 0:
            raise RegistryConflictError("Cannot register an empty prediction observation batch.")
        if self._dataset_registry is None:
            raise RegistryConflictError(
                "DATASET_REGISTRY_REQUIRED: Persisting prediction observations requires an "
                "authoritative dataset_registry."
            )

        registered_artifact = self._dataset_registry.get(
            factory_id=scope.factory_id,
            dataset_revision_id=batch.prediction_dataset_revision_id,
        )

        with self._acquire_scope_lock(scope):
            try:
                batch.validate_artifact(registered_artifact)
                validate_authoritative_v3_observation_batch(
                    lineage_registry=self,
                    scope=scope,
                    batch=batch,
                )
            except ValueError as exc:
                raise RegistryConflictError(str(exc)) from exc

            if (
                verified_registration is None
                or not isinstance(verified_registration, VerifiedObservationRegistration)
                or not verified_registration.matches(
                    scope=scope,
                    artifact=registered_artifact,
                    batch=batch,
                )
            ):
                raise RegistryConflictError(
                    "UNVERIFIED_OBSERVATION_REGISTRATION: Direct registration of unverified "
                    "prediction observation batches is prohibited; resolve observations through "
                    "RecordMembershipBuilder against a registered dataset artifact."
                )

            path = self._prediction_observation_path(scope, batch.prediction_dataset_revision_id)
            if path.is_file():
                existing = load_json_model(path, PredictionObservationBatch)
                try:
                    existing.validate_artifact(registered_artifact)
                    validate_authoritative_v3_observation_batch(
                        lineage_registry=self,
                        scope=scope,
                        batch=existing,
                    )
                except ValueError as exc:
                    raise RegistryConflictError(
                        "EXISTING_OBSERVATION_BATCH_INVALID: Existing persisted observation "
                        f"batch failed authoritative V3 or historical reference verification: {exc}"
                    ) from exc
                if self._prediction_batches_equivalent(existing, batch):
                    return existing
                raise RegistryConflictError(
                    "Conflicting prediction observation batch for existing dataset revision."
                )
            atomic_write_text(path, batch.model_dump_json(indent=2))
            return batch

    def get_prediction_observations(
        self,
        *,
        scope: RecordScope,
        dataset_revision_id: UUID,
    ) -> PredictionObservationBatch:
        """Load a previously persisted PredictionObservationBatch without mutating legacy IDs."""
        if not self._scope_dir(scope).is_dir():
            raise RegistryNotFoundError(
                f"Prediction observations for '{dataset_revision_id}' not found in scope."
            )
        with self._acquire_scope_lock(scope):
            path = self._prediction_observation_path(scope, dataset_revision_id)
            if not path.is_file():
                raise RegistryNotFoundError(
                    f"Prediction observations for '{dataset_revision_id}' not found in scope."
                )
            batch = load_json_model(path, PredictionObservationBatch)
            if batch.scope != scope:
                raise RegistryScopeError("Stored prediction observation batch scope mismatch.")
            if batch.prediction_dataset_revision_id != dataset_revision_id:
                raise RegistryConflictError(
                    "Stored prediction observation batch dataset revision mismatch."
                )
            return batch
