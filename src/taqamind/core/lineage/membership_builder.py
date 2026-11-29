"""Row-to-record fingerprinting, preflight validation, and lineage builders."""

from __future__ import annotations

import inspect
from dataclasses import dataclass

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
    RecordLineageRegistry,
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
    calculate_record_fingerprint,
)
from taqamind.core.interfaces.storage import DatasetArtifactStorage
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
        delimiter: str = ",",
        identity_namespace: str = "production_record",
        identity_version: str = "1.0.0",
        resource_policy: CsvResourcePolicy | None = None,
    ) -> None:
        self._storage = storage
        self._lineage = lineage_registry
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

    def _read_and_validate_frame(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        purpose: DatasetPurpose,
    ):
        df = read_verified_csv(
            storage=self._storage,
            factory_id=scope.factory_id,
            reference=artifact.reference,
            reader=self._reader,
            policy=self._resource_policy,
        )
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
        """Preflight-validate, fingerprint, and register historical record lineage."""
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

        self._validate_scope_migration_policy(
            scope=scope,
            content_fingerprint_version=content_fingerprint_version,
            key_has_float=key_has_float,
        )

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

        # Preflight all rows and perform read-only matching BEFORE any registry writes.
        prepared: list[_PreparedHistoricalRow] = []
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

        # Registration pass: all rows validated and preflight-checked.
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
        if hasattr(self._lineage, "register_batch"):
            self._lineage.register_batch(
                scope=scope,
                identities=tuple(new_identities),
                versions=tuple(new_versions),
                manifest=manifest,
            )
        else:
            for identity in new_identities:
                self._lineage.register_identity(scope=scope, identity=identity)
            for version in new_versions:
                self._lineage.register_version(scope=scope, version=version)
            self._lineage.register_membership(scope=scope, manifest=manifest)
        return MembershipBuildSummary(
            manifest=manifest,
            new_records=counts["new"],
            exact_matches=counts["exact"],
            content_changed=counts["changed"],
            ambiguous=counts["ambiguous"],
            unverified=counts["unverified"],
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
        """Read-only prediction observation resolution without mutating historical lineage."""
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
        inventory = self._inspect_inventory(scope=scope)
        if inventory is not None and not inventory.is_consistent:
            detail = "; ".join(inventory.inventory_errors) or "JSON/SQLite index count mismatch."
            raise ValueError(
                f"REGISTRY_INVENTORY_INCONSISTENT: Scope lineage inventory failed verification: "
                f"{detail}"
            )

        df = self._read_and_validate_frame(
            scope=scope,
            artifact=artifact,
            contract=contract,
            purpose=DatasetPurpose.PREDICTION,
        )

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
        scope_requires_migration = (
            inventory is None
            or not self._match_supports_bk_meta
            or inventory.has_sibling_identity_versions
            or inventory.has_non_v3_state
        )
        seen_keys: set[str] = set()
        observations: list[PredictionObservation] = []
        dummy_sha = "0" * 64

        for row_idx in range(len(df)):
            pred_input_sha = hash_canonical_v3_row(
                namespace="prediction_input",
                fields=[(c, canon[c].v3_encoded[row_idx]) for c in pred_cols],
                schema_provenance=schema_prov,
                version=FINGERPRINT_VERSION_V3,
            )

            has_missing_key = any(canon[k].values[row_idx] is None for k in contract.business_keys)
            if has_missing_key:
                observations.append(
                    PredictionObservation(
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

            if scope_requires_migration:
                observations.append(
                    PredictionObservation(
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.MIGRATION_REQUIRED,
                        known_record_id=None,
                        reason=(
                            "Historical lineage scope contains legacy, unversioned, or sibling "
                            "identity_version records requiring explicit migration before v3 "
                            "prediction identity matching."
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
                assert match.matched_version is not None
                observations.append(
                    PredictionObservation(
                        scope=scope,
                        prediction_dataset_revision_id=artifact.metadata.revision_id,
                        row_position=row_idx,
                        business_key_sha256=biz_sha_v3,
                        prediction_input_sha256=pred_input_sha,
                        prediction_fingerprint_version=FINGERPRINT_VERSION_V3,
                        resolution_status=PredictionIdentityStatus.KNOWN_HISTORICAL,
                        known_record_id=match.matched_version.identity.record_id,
                    )
                )
            elif match.status == RecordMatchStatus.MIGRATION_REQUIRED:
                observations.append(
                    PredictionObservation(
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
        if hasattr(self._lineage, "register_prediction_observations"):
            return self._lineage.register_prediction_observations(scope=scope, batch=batch)
        return batch
