"""Inventory and consistency checks for a locked lineage scope."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from taqamind.core.interfaces.dataset_registry import (
    DatasetMembershipManifest,
)
from taqamind.core.interfaces.fingerprint import (
    SUPPORTED_FINGERPRINT_VERSIONS,
    FingerprintFormat,
)
from taqamind.core.interfaces.lineage import (
    RecordIdentity,
    RecordScope,
    RecordVersion,
)
from taqamind.core.registry._json_store import (
    load_json_model,
    safe_resolve,
)

if TYPE_CHECKING:
    from .record_lineage import LocalRecordLineageRegistry, ScopeLineageInventory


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


def inspect_locked_inventory(
    registry: LocalRecordLineageRegistry,
    *,
    scope: RecordScope,
    ignore_pending_marker: bool = False,
) -> ScopeLineageInventory:
    from .record_lineage import ScopeLineageInventory

    namespace_dir = registry._namespace_dir(scope)
    sibling_versions: list[str] = []
    if namespace_dir.is_dir():
        for child in sorted(namespace_dir.iterdir(), key=lambda p: p.name):
            if child.is_dir() and child.name != scope.identity_version:
                if registry._sibling_dir_has_lineage_data(child):
                    sibling_versions.append(child.name)

    scope_dir = registry._scope_dir(scope)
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

    if not ignore_pending_marker and registry._pending_mutation_path(scope).is_file():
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

    db_path = registry._index_db_path(scope)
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
        and scope_dir in registry._active_locked_scopes()
    ):
        registry._mark_scope_verified(scope, is_empty=inventory.is_empty)
    return inventory
