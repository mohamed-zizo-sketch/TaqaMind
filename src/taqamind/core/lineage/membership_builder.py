"""Row-to-record fingerprinting, preflight validation, and lineage builders."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from uuid import UUID

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.domain import IndustrialTaskContract
from taqamind.core.contracts.enums import (
    DatasetPurpose,
    DataType,
    FeatureOrigin,
    MissingValuePolicy,
)
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.resource_policy import (
    CsvResourcePolicy,
    resolve_internal_csv_policy,
)
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset import DatasetArtifact, DatasetState
from taqamind.core.interfaces.dataset_registry import (
    DatasetMembershipManifest,
    DatasetRecordMembership,
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.fingerprint import (
    FINGERPRINT_VERSION_V1,
    FINGERPRINT_VERSION_V2,
    FINGERPRINT_VERSION_V3,
    SUPPORTED_FINGERPRINT_VERSIONS,
    FingerprintFormat,
    hash_canonical_v3_row,
)
from taqamind.core.interfaces.lineage import (
    FingerprintField,
    PredictionIdentityStatus,
    PredictionObservation,
    PredictionObservationBatch,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchResult,
    RecordMatchStatus,
    RecordScope,
    RecordVersion,
    calculate_prediction_observation_id,
    calculate_record_fingerprint,
)
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.lineage._observation_trust import (
    VerifiedPredictionFrame,
    create_verified_observation_registration,
    create_verified_prediction_frame,
    validate_known_historical_reference,
)
from taqamind.core.lineage.canonicalization import (
    CanonicalizedColumn,
    canonicalize_column,
)
from taqamind.core.lineage.record_lineage import ScopeLineageInventory
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter


@dataclass(frozen=True, slots=True)
class MembershipBuildSummary:
    """Audit summary produced while binding processed CSV rows to record lineage."""

    manifest: DatasetMembershipManifest
    new_records: int
    exact_matches: int
    content_changed: int
    ambiguous: int
    unverified: int


@dataclass(frozen=True, slots=True)
class _PreparedHistoricalRow:
    row_position: int
    biz_sha: str | None
    content_sha: str
    match: RecordMatchResult


class RecordMembershipBuilder:
    """Map processed CSV rows to RecordIdentity, RecordVersion, or PredictionObservationBatch."""

    def __init__(
        self,
        storage: DatasetArtifactStorage,
        lineage_registry: RecordLineageRegistry,
        *,
        dataset_registry: DatasetRegistry | None = None,
        delimiter: str = ",",
        identity_namespace: str = "production_record",
        identity_version: str = "1.0.0",
        resource_policy: CsvResourcePolicy | None = None,
    ) -> None:
        self._storage = storage
        self._lineage = lineage_registry
        self._dataset_registry = (
            dataset_registry
            if dataset_registry is not None
            else getattr(lineage_registry, "_dataset_registry", None)
        )
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._reader = SafeCsvReader(delimiter=delimiter, resource_policy=self._resource_policy)
        self._converter = ContractTypeConverter()
        self._identity_namespace = identity_namespace
        self._identity_version = identity_version
        match_params = inspect.signature(lineage_registry.match).parameters
        self._match_supports_bk_meta = (
            "business_key_fingerprint_version" in match_params
            and "business_key_fingerprint_format" in match_params
        )

    def _validate_registered_dataset_artifact(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        context: PipelineContext | None = None,
        contract: DatasetContract | None = None,
        task_contract: IndustrialTaskContract | None = None,
        require_registry: bool = True,
    ) -> DatasetArtifact | None:
        if self._dataset_registry is None:
            if require_registry:
                raise ValueError(
                    "DATASET_REGISTRY_REQUIRED: Authoritative dataset_registry is required "
                    "for persisted prediction observation resolution and verification."
                )
            return None

        registered = self._dataset_registry.get(
            factory_id=scope.factory_id,
            dataset_revision_id=artifact.metadata.revision_id,
        )
        if registered.reference != artifact.reference:
            raise ValueError(
                "ARTIFACT_REFERENCE_MISMATCH: Provided dataset artifact reference does not "
                "match registered dataset revision."
            )
        if registered != artifact:
            raise ValueError(
                "ARTIFACT_PROVENANCE_MISMATCH: Provided dataset artifact metadata does not "
                "match registered dataset revision."
            )
        if context is not None:
            registered.metadata.validate_scope(context)
        if contract is not None:
            if registered.metadata.contract_version != contract.version:
                raise ValueError(
                    "ARTIFACT_PROVENANCE_MISMATCH: Registered artifact contract_version does "
                    "not match DatasetContract."
                )
            if registered.metadata.target_version != contract.target.version:
                raise ValueError(
                    "ARTIFACT_PROVENANCE_MISMATCH: Registered artifact target_version does "
                    "not match DatasetContract target."
                )
        if task_contract is not None:
            if registered.metadata.task_id != task_contract.task_id:
                raise ValueError(
                    "ARTIFACT_PROVENANCE_MISMATCH: Registered artifact task_id does not match "
                    "IndustrialTaskContract."
                )
            if registered.metadata.task_version != task_contract.version:
                raise ValueError(
                    "ARTIFACT_PROVENANCE_MISMATCH: Registered artifact task_version does not "
                    "match IndustrialTaskContract."
                )

        # DatasetMetadata does not persist DatasetPurpose; fail closed if this revision
        # already belongs to historical record membership in the authoritative lineage registry.
        get_membership = getattr(self._lineage, "get_membership", None)
        if get_membership is not None:
            try:
                get_membership(
                    scope=scope,
                    dataset_revision_id=registered.metadata.revision_id,
                )
            except (RegistryNotFoundError, RegistryScopeError):
                pass
            else:
                raise ValueError(
                    "HISTORICAL_REVISION_CANNOT_BE_PREDICTION: Registered dataset revision "
                    f"'{registered.metadata.revision_id}' already has historical record "
                    "membership and cannot be used for prediction observations."
                )

        return registered

    def _match_record(
        self,
        *,
        scope: RecordScope,
        business_key_sha256: str | None,
        content_sha256: str,
        content_fingerprint_version: str,
        business_key_fingerprint_version: str | None = None,
        business_key_fingerprint_format: FingerprintFormat | None = None,
    ) -> RecordMatchResult:
        if self._match_supports_bk_meta:
            return self._lineage.match(  # type: ignore[call-arg]
                scope=scope,
                business_key_sha256=business_key_sha256,
                content_sha256=content_sha256,
                content_fingerprint_version=content_fingerprint_version,
                business_key_fingerprint_version=business_key_fingerprint_version,
                business_key_fingerprint_format=business_key_fingerprint_format,
            )
        return self._lineage.match(
            scope=scope,
            business_key_sha256=business_key_sha256,
            content_sha256=content_sha256,
            content_fingerprint_version=content_fingerprint_version,
        )

    def _inspect_inventory(self, *, scope: RecordScope) -> ScopeLineageInventory | None:
        inspector = getattr(self._lineage, "inspect_scope_inventory", None)
        if inspector is not None:
            return inspector(scope=scope)
        return None

    def _validate_scope_and_contract(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        context: PipelineContext | None,
        purpose: DatasetPurpose | None = None,
        task_contract: IndustrialTaskContract | None = None,
    ) -> None:
        if context is not None and purpose is not None and context.purpose != purpose:
            raise ValueError(
                "CONFLICTING_DATASET_PURPOSE: "
                f"context.purpose ('{context.purpose.value}') conflicts with "
                f"explicit purpose ('{purpose.value}')."
            )
        if artifact.metadata.state == DatasetState.RAW:
            raise ValueError("Membership requires a processed dataset artifact.")
        if artifact.reference.factory_id != scope.factory_id:
            raise ValueError("Artifact reference factory_id does not match RecordScope.")
        if artifact.metadata.factory_id != scope.factory_id:
            raise ValueError("Artifact factory_id does not match RecordScope.")
        if artifact.metadata.domain != scope.domain or contract.domain != scope.domain:
            raise ValueError("Domain mismatch across RecordScope, artifact, and contract.")
        if artifact.metadata.process != scope.process or contract.process != scope.process:
            raise ValueError("Process mismatch across RecordScope, artifact, and contract.")
        if (
            artifact.metadata.dataset_id != scope.dataset_id
            or contract.dataset_id != scope.dataset_id
        ):
            raise ValueError("Dataset ID mismatch across RecordScope, artifact, and contract.")
        if artifact.metadata.contract_version != contract.version:
            raise ValueError("Artifact contract_version does not match DatasetContract.")
        if artifact.metadata.target_version != contract.target.version:
            raise ValueError("Artifact target_version does not match DatasetContract target.")
        if scope.identity_namespace != self._identity_namespace:
            raise ValueError("RecordScope identity_namespace does not match builder policy.")
        if scope.identity_version != self._identity_version:
            raise ValueError("RecordScope identity_version does not match builder policy.")
        if not contract.business_keys:
            raise ValueError("Record membership requires DatasetContract.business_keys.")
        if task_contract is not None:
            if task_contract.dataset_contract != contract:
                raise ValueError(
                    "TASK_CONTRACT_MISMATCH: DatasetContract does not match authoritative "
                    "IndustrialTaskContract."
                )
            if artifact.metadata.task_id != task_contract.task_id:
                raise ValueError(
                    "TASK_ID_MISMATCH: Artifact task_id "
                    f"('{artifact.metadata.task_id}') does not match authoritative "
                    f"task_id ('{task_contract.task_id}')."
                )
            if artifact.metadata.task_version != task_contract.version:
                raise ValueError(
                    "TASK_VERSION_MISMATCH: Artifact task_version "
                    f"('{artifact.metadata.task_version}') does not match authoritative "
                    f"task_version ('{task_contract.version}')."
                )
        if context is not None:
            scope.validate_context(context)
            artifact.metadata.validate_scope(context)
            context.validate_dataset_contract(contract)
            if task_contract is not None:
                context.validate_task_contract(task_contract)

    def _validate_frame_against_contract(
        self,
        *,
        df: pd.DataFrame,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        purpose: DatasetPurpose,
    ) -> pd.DataFrame:
        if len(df) != artifact.metadata.row_count:
            raise ValueError("Actual CSV row count does not match artifact metadata row_count.")
        declared_cols = {c.name for c in artifact.metadata.columns}
        actual_cols = {str(c) for c in df.columns}
        if declared_cols != actual_cols:
            raise ValueError("CSV columns do not match artifact metadata column schema.")
        col_map = contract.column_map
        undeclared_cols = sorted(col for col in actual_cols if col not in col_map)
        if undeclared_cols:
            raise ValueError(
                "UNDECLARED_COLUMNS: Dataset contains columns not declared in contract: "
                f"{undeclared_cols}."
            )
        missing_keys = [k for k in contract.business_keys if k not in df.columns]
        if missing_keys:
            raise ValueError(f"Dataset is missing required business key columns: {missing_keys}.")
        for req_col in contract.required_columns(purpose):
            feat = col_map.get(req_col)
            if (
                feat is not None
                and feat.origin == FeatureOrigin.DERIVED
                and artifact.metadata.state != DatasetState.ENGINEERED
            ):
                continue
            if req_col not in df.columns:
                raise ValueError(f"Dataset is missing required contract column '{req_col}'.")
        return df

    def _read_and_validate_frame(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        purpose: DatasetPurpose,
    ) -> pd.DataFrame:
        df = read_verified_csv(
            storage=self._storage,
            factory_id=scope.factory_id,
            reference=artifact.reference,
            reader=self._reader,
            policy=self._resource_policy,
        )
        return self._validate_frame_against_contract(
            df=df,
            artifact=artifact,
            contract=contract,
            purpose=purpose,
        )

    def _validate_scope_migration_policy(
        self,
        *,
        scope: RecordScope,
        content_fingerprint_version: str,
        key_has_float: bool,
    ) -> ScopeLineageInventory:
        if content_fingerprint_version not in SUPPORTED_FINGERPRINT_VERSIONS:
            raise ValueError(f"UNSUPPORTED_FINGERPRINT_VERSION: '{content_fingerprint_version}'.")
        if content_fingerprint_version == FINGERPRINT_VERSION_V2:
            raise ValueError(
                "LEGACY_MIGRATION_REQUIRED: Fingerprint version '2.0.0' is deprecated due to "
                "incompatible historical formats; use '3.0.0' or explicit migration."
            )
        if content_fingerprint_version == FINGERPRINT_VERSION_V1 and key_has_float:
            raise ValueError(
                "LEGACY_MIGRATION_REQUIRED: Explicit v1 registration is prohibited for FLOAT "
                "business keys due to lossy precision."
            )

        inventory = self._inspect_inventory(scope=scope)
        if inventory is None or not self._match_supports_bk_meta:
            raise ValueError(
                "LEGACY_MIGRATION_REQUIRED: Lineage registry does not support scope inventory "
                "inspection and version-aware business key matching; refusing unverified "
                "historical registration."
            )

        if not inventory.is_consistent:
            detail = "; ".join(inventory.inventory_errors) or "JSON/SQLite index count mismatch."
            raise ValueError(
                f"REGISTRY_INVENTORY_INCONSISTENT: Scope lineage inventory failed verification: "
                f"{detail}"
            )
        if inventory.has_sibling_identity_versions:
            raise ValueError(
                "LEGACY_MIGRATION_REQUIRED: Existing historical lineage found in sibling "
                f"identity_version(s) {inventory.sibling_identity_versions} for namespace "
                f"'{scope.identity_namespace}'; explicit migration is required instead of "
                "changing identity_version."
            )
        if content_fingerprint_version == FINGERPRINT_VERSION_V3:
            if inventory.has_non_v3_state:
                raise ValueError(
                    "LEGACY_MIGRATION_REQUIRED: Scope contains legacy, mixed, or unversioned "
                    "historical lineage records; explicit migration is required before v3 "
                    "registration."
                )
        else:
            # Explicit FINGERPRINT_VERSION_V1 registration.
            if not inventory.is_empty:
                if (
                    inventory.has_unversioned_identities
                    or inventory.has_unknown_business_key_formats
                    or any(v != FINGERPRINT_VERSION_V1 for v in inventory.business_key_versions)
                    or any(f != FingerprintFormat.LEGACY_V1 for f in inventory.business_key_formats)
                    or any(
                        v != FINGERPRINT_VERSION_V1 for v in inventory.content_fingerprint_versions
                    )
                ):
                    raise ValueError(
                        "LEGACY_MIGRATION_REQUIRED: Scope contains unversioned or non-v1 "
                        "historical records; explicit migration is required."
                    )
        return inventory

    def _require_authoritative_batch_lineage_registry(self) -> None:
        if not (
            hasattr(self._lineage, "register_batch")
            and hasattr(self._lineage, "scope_registration_lock")
        ):
            raise ValueError(
                "UNSUPPORTED_LINEAGE_REGISTRY: Historical registration requires an authoritative "
                "batch-capable RecordLineageRegistry with scope_registration_lock and "
                "register_batch."
            )

    def _require_verified_observation_registry(self) -> None:
        register_fn = getattr(self._lineage, "register_prediction_observations", None)
        get_fn = getattr(self._lineage, "get_prediction_observations", None)
        if register_fn is None or get_fn is None:
            raise ValueError(
                "UNSUPPORTED_OBSERVATION_REGISTRY: Persisted prediction observation resolution "
                "requires a registry implementing register_prediction_observations and "
                "get_prediction_observations."
            )
        params = inspect.signature(register_fn).parameters
        if "verified_registration" not in params:
            raise ValueError(
                "UNSUPPORTED_OBSERVATION_REGISTRY: Registry register_prediction_observations "
                "must require verified_registration (VerifiedObservationRegistration)."
            )

    def build_and_register(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        context: PipelineContext | None = None,
        purpose: DatasetPurpose | None = None,
        task_contract: IndustrialTaskContract | None = None,
        confirm_updates_by: str | None = None,
        update_reason: str | None = None,
        content_fingerprint_version: str = FINGERPRINT_VERSION_V3,
    ) -> MembershipBuildSummary:
        """Preflight-validate, fingerprint, and register historical record lineage atomically."""
        self._validate_scope_and_contract(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            purpose=purpose,
            task_contract=task_contract,
        )
        effective_purpose = context.purpose if context is not None else purpose
        if effective_purpose == DatasetPurpose.PREDICTION:
            raise ValueError(
                "HISTORICAL_REGISTRATION_WITH_PREDICTION_PURPOSE: "
                "Prediction datasets must use resolve_prediction_observations."
            )

        col_map = contract.column_map
        key_has_float = any(col_map[k].data_type == DataType.FLOAT for k in contract.business_keys)

        if (
            not hasattr(self._lineage, "inspect_scope_inventory")
            or not self._match_supports_bk_meta
        ):
            raise ValueError(
                "LEGACY_MIGRATION_REQUIRED: Historical registration requires a lineage registry "
                "supporting scope inventory inspection and version/format-aware business key "
                "matching."
            )
        self._require_authoritative_batch_lineage_registry()

        # Pure read + canonicalization + row hashing before acquiring scope locks.
        df = self._read_and_validate_frame(
            scope=scope,
            artifact=artifact,
            contract=contract,
            purpose=effective_purpose or DatasetPurpose.TRAINING,
        )

        sorted_keys = tuple(sorted(contract.business_keys))

        # Authoritative historical content excludes recomputable DERIVED features.
        content_cols = sorted(
            [
                str(col)
                for col in df.columns
                if str(col) in col_map and col_map[str(col)].origin != FeatureOrigin.DERIVED
            ]
        )
        if not content_cols:
            content_cols = list(sorted_keys)
        schema_prov = [[c, col_map[c].data_type.value] for c in content_cols]

        cols_to_canon = sorted(set(contract.business_keys) | set(content_cols))
        canon: dict[str, CanonicalizedColumn] = {
            c: canonicalize_column(df[c], col_map[c], converter=self._converter)
            for c in cols_to_canon
        }

        bk_version = (
            FINGERPRINT_VERSION_V3
            if content_fingerprint_version == FINGERPRINT_VERSION_V3
            else FINGERPRINT_VERSION_V1
        )
        bk_format = (
            FingerprintFormat.CANONICAL_V3
            if content_fingerprint_version == FINGERPRINT_VERSION_V3
            else FingerprintFormat.LEGACY_V1
        )

        computed_rows: list[tuple[int, str | None, str]] = []
        seen_batch_keys: set[str] = set()

        for row_idx in range(len(df)):
            missing_req_keys = [
                k
                for k in contract.business_keys
                if canon[k].values[row_idx] is None
                and (
                    col_map[k].missing_policy == MissingValuePolicy.REJECT
                    or not col_map[k].nullable
                )
            ]
            if missing_req_keys:
                raise ValueError(
                    f"Row {row_idx} has missing required business key(s): {missing_req_keys}."
                )

            has_missing_key = any(canon[k].values[row_idx] is None for k in contract.business_keys)
            if has_missing_key:
                biz_sha: str | None = None
            elif content_fingerprint_version == FINGERPRINT_VERSION_V3:
                biz_sha = hash_canonical_v3_row(
                    namespace="business_key",
                    fields=[(k, canon[k].v3_encoded[row_idx]) for k in sorted_keys],
                    version=FINGERPRINT_VERSION_V3,
                )
                if biz_sha in seen_batch_keys:
                    raise ValueError(
                        "DUPLICATE_BUSINESS_KEY: "
                        f"Duplicate canonical business key at row {row_idx}."
                    )
                seen_batch_keys.add(biz_sha)
            else:
                biz_sha = calculate_record_fingerprint(
                    tuple(
                        FingerprintField(name=k, value=canon[k].legacy_values[row_idx])
                        for k in contract.business_keys
                    ),
                    namespace="business_key",
                    version=FINGERPRINT_VERSION_V1,
                )
                if biz_sha in seen_batch_keys:
                    raise ValueError(
                        "DUPLICATE_BUSINESS_KEY: "
                        f"Duplicate canonical business key at row {row_idx}."
                    )
                seen_batch_keys.add(biz_sha)

            if content_fingerprint_version == FINGERPRINT_VERSION_V3:
                content_sha = hash_canonical_v3_row(
                    namespace="record_content",
                    fields=[(c, canon[c].v3_encoded[row_idx]) for c in content_cols],
                    schema_provenance=schema_prov,
                    version=FINGERPRINT_VERSION_V3,
                )
            else:
                content_sha = calculate_record_fingerprint(
                    tuple(
                        FingerprintField(name=c, value=canon[c].legacy_values[row_idx])
                        for c in content_cols
                    ),
                    namespace="record_content",
                    version=FINGERPRINT_VERSION_V1,
                )
            computed_rows.append((row_idx, biz_sha, content_sha))

        # Acquire outer scope-family lock and inner scope lock for the entire state-dependent
        # inspection -> matching -> planning -> batch commit critical section (zero TOCTOU).
        with self._lineage.scope_registration_lock(scope):  # type: ignore[attr-defined]
            self._validate_scope_migration_policy(
                scope=scope,
                content_fingerprint_version=content_fingerprint_version,
                key_has_float=key_has_float,
            )
            if self._dataset_registry is not None:
                registered = self._dataset_registry.get(
                    factory_id=scope.factory_id,
                    dataset_revision_id=artifact.metadata.revision_id,
                )
                if registered != artifact:
                    raise ValueError(
                        "ARTIFACT_PROVENANCE_MISMATCH: Provided historical dataset artifact "
                        "does not match registered dataset revision."
                    )

            prepared: list[_PreparedHistoricalRow] = []
            for row_idx, biz_sha, content_sha in computed_rows:
                match = self._match_record(
                    scope=scope,
                    business_key_sha256=biz_sha,
                    content_sha256=content_sha,
                    content_fingerprint_version=content_fingerprint_version,
                    business_key_fingerprint_version=bk_version if biz_sha is not None else None,
                    business_key_fingerprint_format=bk_format if biz_sha is not None else None,
                )

                if match.matched_version is not None:
                    matched_id = match.matched_version.identity
                    if (
                        matched_id.business_key_fingerprint_version != bk_version
                        or matched_id.resolved_business_key_fingerprint_format != bk_format
                        or match.matched_version.content_fingerprint_version
                        != content_fingerprint_version
                    ):
                        raise ValueError(
                            f"LEGACY_MIGRATION_REQUIRED: Row {row_idx} matched historical version "
                            "with incompatible fingerprint version or format metadata."
                        )

                if match.status == RecordMatchStatus.MIGRATION_REQUIRED:
                    raise ValueError(
                        f"LEGACY_MIGRATION_REQUIRED: Row {row_idx} requires explicit "
                        "fingerprint migration."
                    )
                if match.status == RecordMatchStatus.AMBIGUOUS:
                    raise ValueError(
                        f"AMBIGUOUS_IDENTITY: Row {row_idx} matched ambiguous business key: "
                        f"{match.reason}"
                    )
                if match.status == RecordMatchStatus.UNVERIFIED and biz_sha is not None:
                    raise ValueError(
                        "UNVERIFIED_IDENTITY_REVIEW_REQUIRED: "
                        f"Row {row_idx} matched an existing unverified identity "
                        f"({match.reason}); review is required instead of creating duplicate "
                        "unverified identities."
                    )
                if match.status == RecordMatchStatus.CONTENT_CHANGED:
                    if match.reason and "older historical version" in match.reason:
                        raise ValueError(
                            f"HISTORICAL_REPLAY_REVIEW_REQUIRED: Row {row_idx} matches an older "
                            "historical version rather than the latest version."
                        )
                    if confirm_updates_by is None:
                        assert match.matched_version is not None
                        raise ValueError(
                            f"Row {row_idx} modified existing record "
                            f"'{match.matched_version.identity.record_id}' "
                            "without explicit confirmation."
                        )

                prepared.append(
                    _PreparedHistoricalRow(
                        row_position=row_idx,
                        biz_sha=biz_sha,
                        content_sha=content_sha,
                        match=match,
                    )
                )

            memberships: list[DatasetRecordMembership] = []
            new_identities: list[RecordIdentity] = []
            new_versions: list[RecordVersion] = []
            counts = {
                "new": 0,
                "exact": 0,
                "changed": 0,
                "ambiguous": 0,
                "unverified": 0,
            }

            for item in prepared:
                match = item.match
                if match.status == RecordMatchStatus.NEW_RECORD:
                    counts["new"] += 1
                    identity = RecordIdentity(
                        scope=scope,
                        business_key_sha256=item.biz_sha,
                        business_key_fingerprint_version=bk_version,
                        business_key_fingerprint_format=bk_format,
                        status=RecordIdentityStatus.CONFIRMED,
                    )
                    version = RecordVersion(
                        identity=identity,
                        content_sha256=item.content_sha,
                        content_fingerprint_version=content_fingerprint_version,
                        source_dataset_revision_id=artifact.metadata.revision_id,
                    )
                    new_identities.append(identity)
                    new_versions.append(version)
                elif match.status == RecordMatchStatus.EXACT_MATCH:
                    counts["exact"] += 1
                    assert match.matched_version is not None
                    version = match.matched_version
                    identity = version.identity
                elif match.status == RecordMatchStatus.CONTENT_CHANGED:
                    counts["changed"] += 1
                    assert match.matched_version is not None
                    prev = match.matched_version
                    identity = prev.identity
                    version = RecordVersion(
                        identity=identity,
                        content_sha256=item.content_sha,
                        content_fingerprint_version=content_fingerprint_version,
                        source_dataset_revision_id=artifact.metadata.revision_id,
                        version_number=prev.version_number + 1,
                        previous_version_id=prev.record_version_id,
                        revision_reason=update_reason or "Confirmed industrial record correction.",
                        confirmed_by=confirm_updates_by,
                    )
                    new_versions.append(version)
                else:
                    counts["unverified"] += 1
                    identity = RecordIdentity(
                        scope=scope,
                        business_key_sha256=None,
                        business_key_fingerprint_version=None,
                        business_key_fingerprint_format=None,
                        status=RecordIdentityStatus.UNVERIFIED,
                    )
                    version = RecordVersion(
                        identity=identity,
                        content_sha256=item.content_sha,
                        content_fingerprint_version=content_fingerprint_version,
                        source_dataset_revision_id=artifact.metadata.revision_id,
                    )
                    new_identities.append(identity)
                    new_versions.append(version)

                memberships.append(
                    DatasetRecordMembership(
                        dataset_revision_id=artifact.metadata.revision_id,
                        scope=scope,
                        row_position=item.row_position,
                        record_id=identity.record_id,
                        record_version_id=version.record_version_id,
                    )
                )

            manifest = DatasetMembershipManifest(
                dataset_revision_id=artifact.metadata.revision_id,
                scope=scope,
                memberships=tuple(memberships),
            )
            canonical_manifest = self._lineage.register_batch(  # type: ignore[attr-defined]
                scope=scope,
                identities=tuple(new_identities),
                versions=tuple(new_versions),
                manifest=manifest,
            )
            return MembershipBuildSummary(
                manifest=canonical_manifest or manifest,
                new_records=counts["new"],
                exact_matches=counts["exact"],
                content_changed=counts["changed"],
                ambiguous=counts["ambiguous"],
                unverified=counts["unverified"],
            )

    def _compute_prediction_row_fingerprints(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        df: pd.DataFrame,
    ) -> list[tuple[str | None, str, UUID]]:
        """Validate prediction columns and compute (biz_sha_v3, pred_input_sha_v3, obs_id)."""
        if df.empty:
            raise ValueError("EMPTY_PREDICTION_DATASET: Prediction dataset cannot be empty.")

        target_name = contract.target.feature.name
        if target_name in df.columns:
            raise ValueError("TARGET_PRESENT_IN_PREDICTION: Prediction input must exclude target.")

        col_map = contract.column_map
        for col in df.columns:
            col_s = str(col)
            feat = col_map.get(col_s)
            if feat is not None and not contract.is_available_at_prediction(feat):
                raise ValueError(
                    f"UNAVAILABLE_FEATURE_IN_PREDICTION: Column '{col_s}' is unavailable."
                )

        pred_cols = sorted(
            [
                str(col)
                for col in df.columns
                if str(col) in col_map
                and str(col) != target_name
                and contract.is_available_at_prediction(col_map[str(col)])
            ]
        )
        schema_prov = [[c, col_map[c].data_type.value] for c in pred_cols]
        cols_to_canon = sorted(set(contract.business_keys) | set(pred_cols))
        canon: dict[str, CanonicalizedColumn] = {
            c: canonicalize_column(df[c], col_map[c], converter=self._converter)
            for c in cols_to_canon
        }

        sorted_keys = tuple(sorted(contract.business_keys))
        seen_keys: set[str] = set()
        rows: list[tuple[str | None, str, UUID]] = []

        for row_idx in range(len(df)):
            pred_input_sha = hash_canonical_v3_row(
                namespace="prediction_input",
                fields=[(c, canon[c].v3_encoded[row_idx]) for c in pred_cols],
                schema_provenance=schema_prov,
                version=FINGERPRINT_VERSION_V3,
            )
            obs_id = calculate_prediction_observation_id(
                scope=scope,
                prediction_dataset_revision_id=artifact.metadata.revision_id,
                row_position=row_idx,
                prediction_input_sha256=pred_input_sha,
                prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
            )
            has_missing_key = any(canon[k].values[row_idx] is None for k in contract.business_keys)
            if has_missing_key:
                rows.append((None, pred_input_sha, obs_id))
                continue

            biz_sha_v3 = hash_canonical_v3_row(
                namespace="business_key",
                fields=[(k, canon[k].v3_encoded[row_idx]) for k in sorted_keys],
                version=FINGERPRINT_VERSION_V3,
            )
            if biz_sha_v3 in seen_keys:
                raise ValueError(
                    f"DUPLICATE_BUSINESS_KEY: Duplicate canonical business key at row {row_idx}."
                )
            seen_keys.add(biz_sha_v3)
            rows.append((biz_sha_v3, pred_input_sha, obs_id))
        return rows

    def load_verified_prediction_frame(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        context: PipelineContext,
        task_contract: IndustrialTaskContract | None = None,
        reader: SafeCsvReader | None = None,
    ) -> VerifiedPredictionFrame:
        """Read and verify one registered prediction artifact into a sealed immutable snapshot."""
        if context.purpose != DatasetPurpose.PREDICTION:
            raise ValueError("Prediction frame loading requires DatasetPurpose.PREDICTION.")
        self._validate_scope_and_contract(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            task_contract=task_contract,
        )
        registered = self._validate_registered_dataset_artifact(
            scope=scope,
            artifact=artifact,
            context=context,
            contract=contract,
            task_contract=task_contract,
            require_registry=True,
        )
        assert registered is not None

        bounded_reader = (
            reader.bounded_by(self._resource_policy) if reader is not None else self._reader
        )
        raw_df = read_verified_csv(
            storage=self._storage,
            factory_id=scope.factory_id,
            reference=registered.reference,
            reader=bounded_reader,
            policy=self._resource_policy,
        )
        validated_df = self._validate_frame_against_contract(
            df=raw_df,
            artifact=registered,
            contract=contract,
            purpose=DatasetPurpose.PREDICTION,
        )
        return create_verified_prediction_frame(
            scope=scope,
            artifact=registered,
            contract=contract,
            storage=self._storage,
            df=validated_df,
        )

    def _verify_prediction_observations_from_frame(
        self,
        *,
        verified_frame: VerifiedPredictionFrame,
        context: PipelineContext,
        batch: PredictionObservationBatch,
        expected_artifact: DatasetArtifact | None = None,
        task_contract: IndustrialTaskContract | None = None,
    ) -> PredictionObservationBatch:
        """Verify cached/persisted observations against a sealed verified prediction frame."""
        if not isinstance(verified_frame, VerifiedPredictionFrame) or (
            not verified_frame.is_bound_to(storage=self._storage)
        ):
            raise ValueError(
                "UNVERIFIED_PREDICTION_FRAME: Expected a sealed VerifiedPredictionFrame bound "
                "to this builder's artifact storage."
            )
        if expected_artifact is not None and verified_frame.artifact != expected_artifact:
            raise ValueError(
                "ARTIFACT_FRAME_MISMATCH: Verified prediction frame was loaded from a different "
                "dataset artifact."
            )

        scope = verified_frame.scope
        artifact = verified_frame.artifact
        contract = verified_frame.contract

        if context.purpose != DatasetPurpose.PREDICTION:
            raise ValueError(
                "Prediction observation verification requires DatasetPurpose.PREDICTION."
            )
        self._validate_scope_and_contract(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            task_contract=task_contract,
        )
        self._validate_registered_dataset_artifact(
            scope=scope,
            artifact=artifact,
            context=context,
            contract=contract,
            task_contract=task_contract,
            require_registry=True,
        )

        if batch.scope != scope:
            raise ValueError(
                "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Cached observation batch scope mismatch."
            )
        try:
            batch.validate_artifact(artifact)
        except ValueError as exc:
            raise ValueError(f"CACHED_OBSERVATION_PROVENANCE_MISMATCH: {exc}") from exc

        expected_rows = self._compute_prediction_row_fingerprints(
            scope=scope,
            artifact=artifact,
            contract=contract,
            df=verified_frame.to_dataframe(),
        )
        obs_by_pos = batch.observations_by_row_position
        if len(obs_by_pos) != len(expected_rows):
            raise ValueError(
                "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Cached observation count does not "
                "match verified artifact row count."
            )

        for row_idx, (expected_biz_sha, expected_pred_input_sha, expected_obs_id) in enumerate(
            expected_rows
        ):
            obs = obs_by_pos.get(row_idx)
            if obs is None:
                raise ValueError(
                    "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Missing cached observation for "
                    f"row_position {row_idx}."
                )
            if obs.prediction_fingerprint_version != FINGERPRINT_VERSION_V3:
                raise ValueError(
                    "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Cached observation at row "
                    f"{row_idx} has unsupported or legacy fingerprint version "
                    f"'{obs.prediction_fingerprint_version}' (expected '{FINGERPRINT_VERSION_V3}')."
                )
            if obs.prediction_input_sha256 != expected_pred_input_sha:
                raise ValueError(
                    "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Cached prediction_input_sha256 "
                    f"does not match verified artifact at row {row_idx}."
                )
            if obs.business_key_sha256 != expected_biz_sha:
                raise ValueError(
                    "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Cached business_key_sha256 "
                    f"does not match verified artifact at row {row_idx}."
                )
            if obs.observation_id != expected_obs_id:
                raise ValueError(
                    "CACHED_OBSERVATION_PROVENANCE_MISMATCH: Cached observation_id at row "
                    f"{row_idx} does not match deterministic UUIDv5 identity."
                )

            # Verify referential integrity of KNOWN_HISTORICAL observations without
            # re-resolving non-historical snapshots (preserves immutable resolution history).
            if obs.resolution_status == PredictionIdentityStatus.KNOWN_HISTORICAL:
                try:
                    validate_known_historical_reference(
                        lineage_registry=self._lineage,
                        scope=scope,
                        observation=obs,
                    )
                except ValueError as exc:
                    raise ValueError(
                        f"CACHED_OBSERVATION_HISTORICAL_REFERENCE_INVALID: Row {row_idx}: {exc}"
                    ) from exc
            elif obs.known_record_id is not None:
                raise ValueError(
                    "CACHED_OBSERVATION_HISTORICAL_REFERENCE_INVALID: Row "
                    f"{row_idx} exposes known_record_id without KNOWN_HISTORICAL status."
                )

        return batch

    def verify_prediction_observations(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        context: PipelineContext,
        batch: PredictionObservationBatch,
        task_contract: IndustrialTaskContract | None = None,
    ) -> PredictionObservationBatch:
        """Verify cached/persisted observations against the authoritative registered artifact."""
        verified_frame = self.load_verified_prediction_frame(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            task_contract=task_contract,
        )
        return self._verify_prediction_observations_from_frame(
            verified_frame=verified_frame,
            context=context,
            batch=batch,
            expected_artifact=artifact,
            task_contract=task_contract,
        )

    def _build_prediction_observations_from_df(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        df: pd.DataFrame,
    ) -> PredictionObservationBatch:
        """Compute V3 prediction observations read-only against historical lineage."""
        inventory = self._inspect_inventory(scope=scope)
        if inventory is not None and not inventory.is_consistent:
            detail = "; ".join(inventory.inventory_errors) or "JSON/SQLite index count mismatch."
            raise ValueError(
                f"REGISTRY_INVENTORY_INCONSISTENT: Scope lineage inventory failed verification: "
                f"{detail}"
            )

        computed_rows = self._compute_prediction_row_fingerprints(
            scope=scope,
            artifact=artifact,
            contract=contract,
            df=df,
        )

        scope_requires_migration = (
            inventory is None
            or not self._match_supports_bk_meta
            or inventory.has_sibling_identity_versions
            or inventory.has_non_v3_state
        )
        has_ref_lookups = hasattr(self._lineage, "get_identity") and hasattr(
            self._lineage, "get_versions"
        )
        observations: list[PredictionObservation] = []
        dummy_sha = "0" * 64

        for row_idx, (biz_sha_v3, pred_input_sha, obs_id) in enumerate(computed_rows):
            if biz_sha_v3 is None:
                observations.append(
                    PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=None,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.UNVERIFIED,
                        known_record_id=None,
                        reason="Business key missing; prediction identity unverified.",
                    )
                )
                continue

            if scope_requires_migration:
                observations.append(
                    PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.MIGRATION_REQUIRED,
                        known_record_id=None,
                        reason=(
                            "Historical lineage scope contains legacy, unversioned, sibling "
                            "identity_version records, or an unverified registry requiring "
                            "explicit migration before v3 prediction identity matching."
                        ),
                    )
                )
                continue

            match = self._match_record(
                scope=scope,
                business_key_sha256=biz_sha_v3,
                content_sha256=dummy_sha,
                content_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_version=FINGERPRINT_VERSION_V3,
                business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            )

            if match.status in {
                RecordMatchStatus.EXACT_MATCH,
                RecordMatchStatus.CONTENT_CHANGED,
            }:
                matched_ver = match.matched_version
                if (
                    matched_ver is None
                    or matched_ver.identity.scope != scope
                    or matched_ver.identity.scope.factory_id != scope.factory_id
                    or matched_ver.identity.status != RecordIdentityStatus.CONFIRMED
                    or not matched_ver.identity.eligible_for_automatic_matching
                    or matched_ver.identity.business_key_sha256 != biz_sha_v3
                ):
                    raise ValueError(
                        "MALFORMED_REGISTRY_MATCH: Lineage registry returned an inconsistent "
                        f"or mismatched historical identity at row {row_idx}."
                    )

                if (
                    matched_ver.identity.business_key_fingerprint_version == FINGERPRINT_VERSION_V3
                    and matched_ver.identity.resolved_business_key_fingerprint_format
                    == FingerprintFormat.CANONICAL_V3
                    and matched_ver.content_fingerprint_version == FINGERPRINT_VERSION_V3
                ):
                    known_obs = PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.KNOWN_HISTORICAL,
                        known_record_id=matched_ver.identity.record_id,
                    )
                    if has_ref_lookups:
                        validate_known_historical_reference(
                            lineage_registry=self._lineage,
                            scope=scope,
                            observation=known_obs,
                        )
                    observations.append(known_obs)
                else:
                    observations.append(
                        PredictionObservation(
                            observation_id=obs_id,
                            scope=scope,
                            prediction_dataset_revision_id=artifact.metadata.revision_id,
                            row_position=row_idx,
                            business_key_sha256=biz_sha_v3,
                            prediction_input_sha256=pred_input_sha,
                            prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                            resolution_status=PredictionIdentityStatus.MIGRATION_REQUIRED,
                            known_record_id=None,
                            reason=(
                                "Matched historical identity lacks verified v3 scope or "
                                "fingerprint metadata; explicit migration required."
                            ),
                        )
                    )
            elif match.status == RecordMatchStatus.MIGRATION_REQUIRED:
                observations.append(
                    PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.MIGRATION_REQUIRED,
                        known_record_id=None,
                        reason=match.reason or "Historical record requires fingerprint migration.",
                    )
                )
            elif match.status == RecordMatchStatus.AMBIGUOUS:
                observations.append(
                    PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.AMBIGUOUS,
                        known_record_id=None,
                        reason=match.reason or "Ambiguous historical business key.",
                    )
                )
            elif match.status == RecordMatchStatus.UNVERIFIED:
                observations.append(
                    PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.UNVERIFIED,
                        known_record_id=None,
                        reason=match.reason or "Historical business key is unverified.",
                    )
                )
            else:
                observations.append(
                    PredictionObservation(
                        observation_id=obs_id,
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE,
                        known_record_id=None,
                    )
                )

        batch = PredictionObservationBatch(
            scope=scope,
            prediction_dataset_revision_id=artifact.metadata.revision_id,
            observations=tuple(observations),
        )
        batch.validate_artifact(artifact)
        return batch

    def _resolve_prediction_observations_from_frame(
        self,
        *,
        verified_frame: VerifiedPredictionFrame,
        context: PipelineContext,
        expected_artifact: DatasetArtifact | None = None,
        task_contract: IndustrialTaskContract | None = None,
    ) -> PredictionObservationBatch:
        """Resolve and idempotently persist prediction observations from a sealed frame."""
        if not isinstance(verified_frame, VerifiedPredictionFrame) or (
            not verified_frame.is_bound_to(storage=self._storage)
        ):
            raise ValueError(
                "UNVERIFIED_PREDICTION_FRAME: Expected a sealed VerifiedPredictionFrame bound "
                "to this builder's artifact storage."
            )
        if expected_artifact is not None and verified_frame.artifact != expected_artifact:
            raise ValueError(
                "ARTIFACT_FRAME_MISMATCH: Verified prediction frame was loaded from a different "
                "dataset artifact."
            )

        scope = verified_frame.scope
        artifact = verified_frame.artifact
        contract = verified_frame.contract

        if context.purpose != DatasetPurpose.PREDICTION:
            raise ValueError(
                "Prediction observation resolution requires DatasetPurpose.PREDICTION."
            )
        self._validate_scope_and_contract(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            task_contract=task_contract,
        )
        registered = self._validate_registered_dataset_artifact(
            scope=scope,
            artifact=artifact,
            context=context,
            contract=contract,
            task_contract=task_contract,
            require_registry=True,
        )
        assert registered is not None

        self._require_verified_observation_registry()
        batch = self._build_prediction_observations_from_df(
            scope=scope,
            artifact=registered,
            contract=contract,
            df=verified_frame.to_dataframe(),
        )
        verified_reg = create_verified_observation_registration(
            scope=scope,
            artifact=registered,
            batch=batch,
        )
        return self._lineage.register_prediction_observations(  # type: ignore[attr-defined]
            scope=scope,
            batch=batch,
            verified_registration=verified_reg,
        )

    def resolve_prediction_observations(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        context: PipelineContext,
        task_contract: IndustrialTaskContract | None = None,
    ) -> PredictionObservationBatch:
        """Resolve and idempotently persist prediction observations without mutating history."""
        verified_frame = self.load_verified_prediction_frame(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            task_contract=task_contract,
        )
        return self._resolve_prediction_observations_from_frame(
            verified_frame=verified_frame,
            context=context,
            expected_artifact=artifact,
            task_contract=task_contract,
        )

    def resolve_prediction_observations_standalone(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        context: PipelineContext,
        task_contract: IndustrialTaskContract | None = None,
    ) -> PredictionObservationBatch:
        """Explicit non-persistent standalone observation computation without DatasetRegistry.

        Reads verified artifact bytes from storage and computes read-only V3 observations
        without persisting to the lineage registry, without reusing cached observations, and
        without establishing trusted persisted prediction provenance.
        """
        if context.purpose != DatasetPurpose.PREDICTION:
            raise ValueError(
                "Prediction observation resolution requires DatasetPurpose.PREDICTION."
            )
        self._validate_scope_and_contract(
            scope=scope,
            artifact=artifact,
            contract=contract,
            context=context,
            task_contract=task_contract,
        )
        validated_df = self._read_and_validate_frame(
            scope=scope,
            artifact=artifact,
            contract=contract,
            purpose=DatasetPurpose.PREDICTION,
        )
        return self._build_prediction_observations_from_df(
            scope=scope,
            artifact=artifact,
            contract=contract,
            df=validated_df,
        )
