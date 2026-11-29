"""Local filesystem implementation of RecordLineageRegistry."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from taqamind.core.contracts.target import ContractVersion
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.dataset_registry import (
    DatasetMembershipManifest,
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryConflictError,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.fingerprint import (
    FINGERPRINT_VERSION_V3,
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
    iter_json_models,
    load_json_model,
    safe_resolve,
)


@dataclass(frozen=True, slots=True)
class ScopeLineageInventory:
    """Read-only inventory of persisted lineage metadata for migration safety checks."""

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


class LocalRecordLineageRegistry(RecordLineageRegistry):
    """Persist industrial record identities, versions, and dataset memberships."""

    def __init__(
        self,
        registry_dir: str | Path,
        *,
        dataset_registry: DatasetRegistry | None = None,
    ) -> None:
        self._root = Path(registry_dir).resolve()
        self._dataset_registry = dataset_registry

    def _namespace_dir(self, scope: RecordScope) -> Path:
        return safe_resolve(
            self._root,
            "lineage",
            str(scope.factory_id),
            scope.domain,
            scope.process,
            scope.dataset_id,
            scope.identity_namespace,
        )

    def _scope_dir(self, scope: RecordScope) -> Path:
        return safe_resolve(
            self._namespace_dir(scope),
            scope.identity_version,
        )

    def _identity_path(self, scope: RecordScope, record_id: UUID) -> Path:
        return safe_resolve(self._scope_dir(scope), "identities", f"{record_id}.json")

    def _version_path(self, scope: RecordScope, record_version_id: UUID) -> Path:
        return safe_resolve(self._scope_dir(scope), "versions", f"{record_version_id}.json")

    def _membership_path(self, scope: RecordScope, dataset_revision_id: UUID) -> Path:
        return safe_resolve(self._scope_dir(scope), "memberships", f"{dataset_revision_id}.json")

    def _prediction_observation_path(self, scope: RecordScope, dataset_revision_id: UUID) -> Path:
        return safe_resolve(
            self._scope_dir(scope),
            "prediction_observations",
            f"{dataset_revision_id}.json",
        )

    def _scope_lock(self, scope: RecordScope) -> Path:
        return safe_resolve(self._scope_dir(scope), ".scope.lock")

    def _index_db_path(self, scope: RecordScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "index.sqlite3")

    def _connect_index(self, scope: RecordScope) -> sqlite3.Connection:
        db_path = self._index_db_path(scope)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=15.0)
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
            CREATE TABLE IF NOT EXISTS versions (
                record_version_id TEXT PRIMARY KEY,
                record_id TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                content_sha256 TEXT NOT NULL,
                version_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_versions_record_num
            ON versions (record_id, version_number)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_versions_content_sha
            ON versions (content_sha256)
            """
        )
        self._backfill_index_if_empty(conn, scope)
        conn.commit()
        return conn

    def _backfill_index_if_empty(self, conn: sqlite3.Connection, scope: RecordScope) -> None:
        id_count = conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0]
        if id_count == 0:
            identities_dir = safe_resolve(self._scope_dir(scope), "identities")
            for item in iter_json_models(identities_dir, RecordIdentity):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO identities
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
        ver_count = conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0]
        if ver_count == 0:
            versions_dir = safe_resolve(self._scope_dir(scope), "versions")
            for ver in iter_json_models(versions_dir, RecordVersion):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO versions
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

    @staticmethod
    def _sibling_dir_has_lineage_data(sibling_dir: Path) -> bool:
        for subdir_name in ("identities", "versions", "memberships"):
            subdir = sibling_dir / subdir_name
            if subdir.is_dir() and any(subdir.glob("*.json")):
                return True
        db_path = sibling_dir / "index.sqlite3"
        if db_path.is_file():
            try:
                uri = f"{db_path.as_uri()}?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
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
        identity_files = sorted(identities_dir.glob("*.json")) if identities_dir.is_dir() else []
        version_files = sorted(versions_dir.glob("*.json")) if versions_dir.is_dir() else []

        bk_versions: set[str] = set()
        bk_formats: set[FingerprintFormat] = set()
        content_versions: set[str] = set()
        has_unversioned = False
        has_unknown_fmt = False
        errors: list[str] = []
        json_identities: dict[str, RecordIdentity] = {}
        json_versions: dict[str, RecordVersion] = {}

        def _record_identity_meta(identity: RecordIdentity) -> None:
            nonlocal has_unversioned, has_unknown_fmt
            if identity.business_key_sha256 is None:
                return
            if identity.business_key_fingerprint_version is None:
                has_unversioned = True
            else:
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
            json_versions[ver_id_str] = ver
            content_versions.add(ver.content_fingerprint_version)
            _record_identity_meta(ver.identity)

        db_path = self._index_db_path(scope)
        index_present = db_path.is_file()
        index_id_count: int | None = None
        index_ver_count: int | None = None
        if index_present:
            try:
                uri = f"{db_path.as_uri()}?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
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

        return ScopeLineageInventory(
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

    def _find_identities_by_business_key(
        self, scope: RecordScope, business_key_sha256: SHA256Digest
    ) -> list[RecordIdentity]:
        db_path = self._index_db_path(scope)
        identities_dir = safe_resolve(self._scope_dir(scope), "identities")
        if not db_path.is_file() and not (
            identities_dir.is_dir() and any(identities_dir.glob("*.json"))
        ):
            return []
        with closing(self._connect_index(scope)) as conn:
            rows = conn.execute(
                "SELECT identity_json FROM identities WHERE business_key_sha256 = ?",
                (business_key_sha256,),
            ).fetchall()
        return [RecordIdentity.model_validate_json(row[0]) for row in rows]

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

        candidates = self._find_identities_by_business_key(scope, business_key_sha256)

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

        versions = self.get_versions(scope=scope, record_id=identity.record_id)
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

        with locked_path(self._scope_lock(scope)):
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
                for existing in self._find_identities_by_business_key(
                    scope, identity.business_key_sha256
                ):
                    if existing.eligible_for_automatic_matching:
                        raise RegistryConflictError(
                            "Business key fingerprint already belongs to a confirmed identity."
                        )

            atomic_write_text(path, identity.model_dump_json(indent=2))
            try:
                with closing(self._connect_index(scope)) as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO identities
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
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            return identity

    def register_version(
        self,
        *,
        scope: RecordScope,
        version: RecordVersion,
    ) -> RecordVersion:
        if version.identity.scope != scope:
            raise RegistryScopeError("Record version scope does not match requested scope.")

        with locked_path(self._scope_lock(scope)):
            registered_identity = self.get_identity(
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

            existing_versions = self.get_versions(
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

            atomic_write_text(version_path, version.model_dump_json(indent=2))
            try:
                with closing(self._connect_index(scope)) as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO versions
                        (record_version_id, record_id, version_number, content_sha256, version_json)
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
            except BaseException:
                version_path.unlink(missing_ok=True)
                raise
            return version

    def get_identity(
        self,
        *,
        scope: RecordScope,
        record_id: UUID,
    ) -> RecordIdentity:
        path = self._identity_path(scope, record_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Record identity '{record_id}' not found in scope.")
        identity = load_json_model(path, RecordIdentity)
        if identity.scope != scope:
            raise RegistryScopeError("Stored record identity scope mismatch.")
        return identity

    def get_version(
        self,
        *,
        scope: RecordScope,
        record_version_id: UUID,
    ) -> RecordVersion:
        path = self._version_path(scope, record_version_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Record version '{record_version_id}' not found in scope.")
        version = load_json_model(path, RecordVersion)
        if version.identity.scope != scope:
            raise RegistryScopeError("Stored record version scope mismatch.")
        return version

    def get_versions(
        self,
        *,
        scope: RecordScope,
        record_id: UUID,
    ) -> tuple[RecordVersion, ...]:
        self.get_identity(scope=scope, record_id=record_id)
        with closing(self._connect_index(scope)) as conn:
            rows = conn.execute(
                """
                SELECT version_json FROM versions
                WHERE record_id = ?
                ORDER BY version_number ASC
                """,
                (str(record_id),),
            ).fetchall()
        return tuple(RecordVersion.model_validate_json(row[0]) for row in rows)

    def register_membership(
        self,
        *,
        scope: RecordScope,
        manifest: DatasetMembershipManifest,
    ) -> None:
        if manifest.scope != scope:
            raise RegistryScopeError("Membership manifest scope does not match requested scope.")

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
            version = self.get_version(
                scope=scope,
                record_version_id=membership.record_version_id,
            )
            try:
                membership.validate_record_version(version)
            except ValueError as exc:
                raise RegistryConflictError(str(exc)) from exc

        with locked_path(self._scope_lock(scope)):
            path = self._membership_path(scope, manifest.dataset_revision_id)
            if path.is_file():
                existing = load_json_model(path, DatasetMembershipManifest)
                if existing == manifest:
                    return
                raise RegistryConflictError(
                    "Conflicting membership manifest for existing dataset revision."
                )

            atomic_write_text(path, manifest.model_dump_json(indent=2))

    def get_membership(
        self,
        *,
        scope: RecordScope,
        dataset_revision_id: UUID,
    ) -> DatasetMembershipManifest:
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
    ) -> None:
        """Atomically persist identities, versions, and membership manifest with rollback."""
        for identity in identities:
            if identity.scope != scope:
                raise RegistryScopeError("Record identity scope does not match requested scope.")
        for version in versions:
            if version.identity.scope != scope:
                raise RegistryScopeError("Record version scope does not match requested scope.")
        if manifest is not None and manifest.scope != scope:
            raise RegistryScopeError("Membership manifest scope does not match requested scope.")

        if manifest is not None and self._dataset_registry is not None:
            artifact = self._dataset_registry.get(
                factory_id=scope.factory_id,
                dataset_revision_id=manifest.dataset_revision_id,
            )
            try:
                manifest.validate_artifact(artifact)
            except ValueError as exc:
                raise RegistryConflictError(str(exc)) from exc

        with locked_path(self._scope_lock(scope)):
            created_paths: list[Path] = []
            staged_identities: dict[UUID, RecordIdentity] = {}
            staged_biz_keys: set[str] = set()
            staged_versions: dict[UUID, RecordVersion] = {}
            staged_record_versions: dict[UUID, list[RecordVersion]] = {}

            with closing(self._connect_index(scope)) as conn:
                try:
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
                                raise RegistryConflictError(
                                    "Conflicting record identity within batch."
                                )
                            continue
                        if (
                            identity.eligible_for_automatic_matching
                            and identity.business_key_sha256 is not None
                        ):
                            if identity.business_key_sha256 in staged_biz_keys:
                                raise RegistryConflictError(
                                    "Business key fingerprint already belongs "
                                    "to a confirmed identity."
                                )
                            for row in conn.execute(
                                "SELECT identity_json FROM identities "
                                "WHERE business_key_sha256 = ?",
                                (identity.business_key_sha256,),
                            ).fetchall():
                                existing = RecordIdentity.model_validate_json(row[0])
                                if existing.eligible_for_automatic_matching:
                                    raise RegistryConflictError(
                                        "Business key fingerprint already belongs "
                                        "to a confirmed identity."
                                    )
                            staged_biz_keys.add(identity.business_key_sha256)

                        atomic_write_text(id_path, identity.model_dump_json(indent=2))
                        created_paths.append(id_path)
                        staged_identities[identity.record_id] = identity
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO identities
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

                    for version in versions:
                        rec_id = version.identity.record_id
                        reg_id = staged_identities.get(rec_id)
                        if reg_id is None:
                            reg_id = self.get_identity(scope=scope, record_id=rec_id)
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
                            staged_versions[version.record_version_id] = existing_ver
                            continue

                        prior_rows = conn.execute(
                            """
                            SELECT version_json FROM versions
                            WHERE record_id = ?
                            ORDER BY version_number ASC
                            """,
                            (str(rec_id),),
                        ).fetchall()
                        prior_versions = [
                            RecordVersion.model_validate_json(r[0]) for r in prior_rows
                        ]
                        if version.version_number == 1:
                            if prior_versions:
                                latest = prior_versions[-1]
                                if (
                                    latest.content_sha256 == version.content_sha256
                                    and latest.content_fingerprint_version
                                    == version.content_fingerprint_version
                                ):
                                    staged_versions[latest.record_version_id] = latest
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
                                continue
                            if version.previous_version_id != latest.record_version_id:
                                raise RegistryConflictError(
                                    "Updated record version must extend the latest "
                                    "registered version."
                                )
                            try:
                                version.validate_previous(latest)
                            except ValueError as exc:
                                raise RegistryConflictError(str(exc)) from exc

                        atomic_write_text(ver_path, version.model_dump_json(indent=2))
                        created_paths.append(ver_path)
                        staged_versions[version.record_version_id] = version
                        staged_record_versions.setdefault(rec_id, []).append(version)
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO versions
                            (record_version_id, record_id, version_number,
                             content_sha256, version_json)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                str(version.record_version_id),
                                str(rec_id),
                                version.version_number,
                                version.content_sha256,
                                version.model_dump_json(),
                            ),
                        )

                    if manifest is not None:
                        for membership in manifest.memberships:
                            ver = staged_versions.get(membership.record_version_id)
                            if ver is None:
                                ver = self.get_version(
                                    scope=scope,
                                    record_version_id=membership.record_version_id,
                                )
                            try:
                                membership.validate_record_version(ver)
                            except ValueError as exc:
                                raise RegistryConflictError(str(exc)) from exc

                        mem_path = self._membership_path(scope, manifest.dataset_revision_id)
                        if mem_path.is_file():
                            existing_mem = load_json_model(mem_path, DatasetMembershipManifest)
                            if existing_mem != manifest:
                                raise RegistryConflictError(
                                    "Conflicting membership manifest for existing dataset revision."
                                )
                        else:
                            atomic_write_text(mem_path, manifest.model_dump_json(indent=2))
                            created_paths.append(mem_path)

                    conn.commit()
                except BaseException:
                    conn.rollback()
                    for created in reversed(created_paths):
                        created.unlink(missing_ok=True)
                    raise

    @staticmethod
    def _prediction_batches_equivalent(
        existing: PredictionObservationBatch,
        incoming: PredictionObservationBatch,
    ) -> bool:
        """Compare authoritative prediction observation provenance independent of tuple order.

        Preserves existing immutable historical resolution snapshots when exact retries occur
        after historical lineage has evolved, while rejecting any input, business key,
        observation identity, or fingerprint version discrepancy.
        """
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
        """Persist immutable PredictionObservationBatch idempotently, isolated from history.

        Requires an authoritative DatasetRegistry, valid V3 deterministic observation metadata,
        verified historical references, and a sealed VerifiedObservationRegistration proving
        artifact provenance. Legacy batches remain readable via get_prediction_observations()
        but cannot be silently reused as trusted V3 retry results.
        """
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

        with locked_path(self._scope_lock(scope)):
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
        """Load a previously persisted PredictionObservationBatch."""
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
