"""Industrial record identity and version lineage contracts."""

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Self
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from taqamind.core.contracts.enums import DataType
from taqamind.core.contracts.feature import (
    FeatureName,
    NonEmptyString,
)
from taqamind.core.contracts.target import ContractVersion
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.fingerprint import (
    FINGERPRINT_VERSION_V1,
    FINGERPRINT_VERSION_V2,
    FINGERPRINT_VERSION_V3,
    SUPPORTED_FINGERPRINT_VERSIONS,
    FingerprintFormat,
    FingerprintScalar,
    encode_canonical_v3_value,
    hash_canonical_v3_row,
    hash_legacy_v1_payload,
    hash_legacy_v2_typed_dict_payload,
)

if TYPE_CHECKING:
    from taqamind.core.interfaces.dataset import DatasetArtifact

FingerprintValue = FingerprintScalar

PREDICTION_OBSERVATION_ID_VERSION = "1.0.0"
PREDICTION_OBSERVATION_NAMESPACE_UUID = uuid5(
    NAMESPACE_URL,
    "https://taqamind.ai/namespaces/prediction-observation/v1",
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


class FingerprintField(BaseModel):
    """One canonical field used to calculate a fingerprint."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        allow_inf_nan=False,
    )

    name: FeatureName

    value: FingerprintValue

    data_type: DataType | None = None

    @model_validator(mode="after")
    def validate_typed_value(self) -> Self:
        if self.data_type is not None:
            encode_canonical_v3_value(self.value, data_type=self.data_type)
        return self


def calculate_record_fingerprint(
    fields: tuple[FingerprintField, ...],
    *,
    namespace: str,
    version: str = FINGERPRINT_VERSION_V1,
    schema_provenance: Sequence[Sequence[str]] | None = None,
) -> str:
    """Hash deterministic, already-normalized record fields.

    Dispatches explicitly by version:
    - ``"1.0.0"``: historical untyped v1 JSON format.
    - ``"2.0.0"``: historical v2 typed-dict JSON format (preserved for legacy compatibility).
    - ``"3.0.0"``: authoritative unified canonical v3 format shared with row hashing.
    Any other version raises ``ValueError("UNSUPPORTED_FINGERPRINT_VERSION: ...")``.
    """

    if not fields:
        raise ValueError("Fingerprint requires at least one field.")

    if not namespace.strip():
        raise ValueError("Fingerprint namespace cannot be empty.")

    names = [field.name for field in fields]
    if len(names) != len(set(names)):
        raise ValueError("Fingerprint field names must be unique.")

    if version == FINGERPRINT_VERSION_V1:
        if schema_provenance is not None:
            raise ValueError("Legacy v1 fingerprints do not support schema_provenance.")
        return hash_legacy_v1_payload(
            namespace=namespace,
            fields=[(field.name, field.value) for field in fields],
        )

    if version == FINGERPRINT_VERSION_V2:
        if schema_provenance is not None:
            raise ValueError("Legacy v2 typed-dict fingerprints do not support schema_provenance.")
        return hash_legacy_v2_typed_dict_payload(
            namespace=namespace,
            fields=[(field.name, field.value) for field in fields],
        )

    if version == FINGERPRINT_VERSION_V3:
        encoded = [
            (field.name, encode_canonical_v3_value(field.value, data_type=field.data_type))
            for field in fields
        ]
        return hash_canonical_v3_row(
            namespace=namespace,
            fields=encoded,
            schema_provenance=schema_provenance,
            version=FINGERPRINT_VERSION_V3,
        )

    raise ValueError(f"UNSUPPORTED_FINGERPRINT_VERSION: '{version}'.")


class RecordScope(BaseModel):
    """Identity namespace for registered industrial records."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    factory_id: UUID

    domain: FeatureName

    process: FeatureName

    dataset_id: FeatureName

    identity_namespace: FeatureName

    identity_version: ContractVersion = "1.0.0"

    def validate_context(
        self,
        context: PipelineContext,
    ) -> None:
        fields = (
            "factory_id",
            "domain",
            "process",
            "dataset_id",
        )

        for field in fields:
            if getattr(self, field) != getattr(context, field):
                raise ValueError(f"Record scope mismatch for '{field}'.")


class RecordIdentityStatus(StrEnum):
    """Reliability of an industrial record identity."""

    CONFIRMED = "confirmed"

    UNVERIFIED = "unverified"

    AMBIGUOUS = "ambiguous"


class RecordIdentity(BaseModel):
    """Stable identity of one industrial business record."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    record_id: UUID = Field(default_factory=uuid4)

    scope: RecordScope

    business_key_sha256: SHA256Digest | None = None

    business_key_fingerprint_version: ContractVersion | None = None

    business_key_fingerprint_format: FingerprintFormat | None = None

    status: RecordIdentityStatus

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )

    @property
    def eligible_for_automatic_matching(self) -> bool:
        return (
            self.status == RecordIdentityStatus.CONFIRMED and self.business_key_sha256 is not None
        )

    @property
    def resolved_business_key_fingerprint_format(self) -> FingerprintFormat:
        """Return explicit business key format or UNKNOWN for unversioned historical records."""
        if self.business_key_fingerprint_format is not None:
            return self.business_key_fingerprint_format
        return FingerprintFormat.UNKNOWN

    @model_validator(mode="after")
    def validate_identity(self) -> Self:
        if self.created_at.utcoffset() is None:
            raise ValueError("Record timestamp must be timezone-aware.")

        if self.status == RecordIdentityStatus.CONFIRMED and self.business_key_sha256 is None:
            raise ValueError("Confirmed record requires a business key fingerprint.")

        bk_ver = self.business_key_fingerprint_version
        bk_fmt = self.business_key_fingerprint_format

        if self.business_key_sha256 is None:
            if bk_ver is not None or (bk_fmt is not None and bk_fmt != FingerprintFormat.UNKNOWN):
                raise ValueError(
                    "Business key fingerprint metadata requires a business key digest."
                )
            return self

        if bk_ver is not None and bk_ver not in SUPPORTED_FINGERPRINT_VERSIONS:
            raise ValueError(f"UNSUPPORTED_FINGERPRINT_VERSION: '{bk_ver}'.")

        if bk_ver == FINGERPRINT_VERSION_V3:
            if bk_fmt != FingerprintFormat.CANONICAL_V3:
                raise ValueError(
                    "v3 business key fingerprint requires FingerprintFormat.CANONICAL_V3."
                )
        elif bk_ver == FINGERPRINT_VERSION_V1:
            if bk_fmt is not None and bk_fmt != FingerprintFormat.LEGACY_V1:
                raise ValueError("v1 business key fingerprint format must be LEGACY_V1.")
        elif bk_ver == FINGERPRINT_VERSION_V2:
            if bk_fmt is not None and bk_fmt not in {
                FingerprintFormat.LEGACY_V2_TYPED_DICT,
                FingerprintFormat.LEGACY_V2_TOKEN_PAIR,
            }:
                raise ValueError("v2 business key fingerprint format must be a legacy v2 variant.")

        if bk_fmt == FingerprintFormat.CANONICAL_V3 and bk_ver != FINGERPRINT_VERSION_V3:
            raise ValueError(
                "FingerprintFormat.CANONICAL_V3 requires business_key_fingerprint_version='3.0.0'."
            )
        if bk_fmt == FingerprintFormat.LEGACY_V1 and bk_ver not in {
            None,
            FINGERPRINT_VERSION_V1,
        }:
            raise ValueError("FingerprintFormat.LEGACY_V1 requires version '1.0.0' or None.")
        if bk_fmt in {
            FingerprintFormat.LEGACY_V2_TYPED_DICT,
            FingerprintFormat.LEGACY_V2_TOKEN_PAIR,
        } and bk_ver not in {None, FINGERPRINT_VERSION_V2}:
            raise ValueError("Legacy v2 business key format requires version '2.0.0' or None.")
        if bk_fmt == FingerprintFormat.UNKNOWN and bk_ver is not None:
            raise ValueError(
                "FingerprintFormat.UNKNOWN cannot be combined with a business key version."
            )

        return self


class RecordVersion(BaseModel):
    """Immutable content version of a registered record."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    record_version_id: UUID = Field(
        default_factory=uuid4,
    )

    identity: RecordIdentity

    content_sha256: SHA256Digest

    content_fingerprint_version: ContractVersion = "1.0.0"

    source_dataset_revision_id: UUID

    version_number: int = Field(
        default=1,
        ge=1,
    )

    previous_version_id: UUID | None = None

    revision_reason: NonEmptyString | None = None

    confirmed_by: NonEmptyString | None = None

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )

    @model_validator(mode="after")
    def validate_version(self) -> Self:
        if self.created_at.utcoffset() is None:
            raise ValueError("Record version timestamp must be timezone-aware.")

        if self.created_at < self.identity.created_at:
            raise ValueError("Record version cannot precede record identity.")

        if self.version_number == 1:
            if self.previous_version_id is not None:
                raise ValueError("First record version cannot have a parent.")

        else:
            if self.previous_version_id is None:
                raise ValueError("Updated record version requires a parent.")

            if not self.identity.eligible_for_automatic_matching:
                raise ValueError("Record updates require a confirmed identity.")

            if self.revision_reason is None or self.confirmed_by is None:
                raise ValueError("Record updates require a reason and confirmation.")

        if self.previous_version_id == self.record_version_id:
            raise ValueError("Record version cannot reference itself.")

        return self

    def validate_previous(
        self,
        previous: "RecordVersion",
    ) -> None:
        """Validate a proposed update against its previous version."""

        if self.previous_version_id != previous.record_version_id:
            raise ValueError("Previous record version mismatch.")

        if self.identity != previous.identity:
            raise ValueError("Record identity cannot change between versions.")

        if self.version_number != previous.version_number + 1:
            raise ValueError("Record versions must advance sequentially.")

        if self.created_at < previous.created_at:
            raise ValueError("Record version cannot precede its parent.")

        if self.content_fingerprint_version != previous.content_fingerprint_version:
            raise ValueError("Fingerprint version changes require explicit migration.")

        if self.content_sha256 == previous.content_sha256:
            raise ValueError("Unchanged content must reuse the existing version.")


class RecordMatchStatus(StrEnum):
    """Outcome of matching an incoming industrial record."""

    NEW_RECORD = "new_record"

    EXACT_MATCH = "exact_match"

    CONTENT_CHANGED = "content_changed"

    AMBIGUOUS = "ambiguous"

    UNVERIFIED = "unverified"

    MIGRATION_REQUIRED = "migration_required"


class RecordMatchResult(BaseModel):
    """Decision metadata for an incoming record."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    status: RecordMatchStatus

    matched_version: RecordVersion | None = None

    reason: NonEmptyString | None = None

    @property
    def requires_review(self) -> bool:
        return self.status in {
            RecordMatchStatus.CONTENT_CHANGED,
            RecordMatchStatus.AMBIGUOUS,
            RecordMatchStatus.UNVERIFIED,
            RecordMatchStatus.MIGRATION_REQUIRED,
        }

    @model_validator(mode="after")
    def validate_match(self) -> Self:
        matched_statuses = {
            RecordMatchStatus.EXACT_MATCH,
            RecordMatchStatus.CONTENT_CHANGED,
        }

        if self.status in matched_statuses:
            if self.matched_version is None:
                raise ValueError("Matched record requires an existing version.")

            if not (self.matched_version.identity.eligible_for_automatic_matching):
                raise ValueError("Matched record requires a confirmed identity.")

        elif (
            self.status != RecordMatchStatus.MIGRATION_REQUIRED and self.matched_version is not None
        ):
            raise ValueError("Unmatched record cannot expose a matched version.")

        if self.requires_review and self.reason is None:
            raise ValueError("Record review requires a reason.")

        return self


class DatasetRecordMembership(BaseModel):
    """Link a physical dataset row to a registered record version."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    dataset_revision_id: UUID

    scope: RecordScope

    row_position: int = Field(ge=0)

    record_id: UUID

    record_version_id: UUID

    def validate_record_version(
        self,
        version: RecordVersion,
    ) -> None:
        if self.scope != version.identity.scope:
            raise ValueError("Membership record scope mismatch.")

        if self.record_id != version.identity.record_id:
            raise ValueError("Membership record identity mismatch.")

        if self.record_version_id != version.record_version_id:
            raise ValueError("Membership record version mismatch.")


class PredictionIdentityStatus(StrEnum):
    """Read-only identity resolution status for a prediction observation."""

    KNOWN_HISTORICAL = "known_historical"
    NEW_OBSERVATION_CANDIDATE = "new_observation_candidate"
    UNVERIFIED = "unverified"
    AMBIGUOUS = "ambiguous"
    MIGRATION_REQUIRED = "migration_required"


def calculate_prediction_observation_id(
    *,
    scope: RecordScope,
    prediction_dataset_revision_id: UUID,
    row_position: int,
    prediction_input_sha256: str,
    prediction_fingerprint_version: str,
) -> UUID:
    """Derive a deterministic UUIDv5 observation identity from an unambiguous canonical payload.

    Binds factory, domain, process, dataset_id, identity_namespace, identity_version,
    prediction_dataset_revision_id, physical row_position, prediction_input_sha256, and
    prediction_fingerprint_version. Excludes model version, model output, runtime timestamps,
    execution IDs, and mutable resolution status or review reasons.
    """
    if isinstance(row_position, bool) or not isinstance(row_position, int) or row_position < 0:
        raise ValueError("Observation row_position must be a non-negative integer.")
    if not isinstance(prediction_input_sha256, str) or not _SHA256_HEX_RE.fullmatch(
        prediction_input_sha256
    ):
        raise ValueError("prediction_input_sha256 must be a valid 64-character SHA-256 hex digest.")
    if prediction_fingerprint_version not in SUPPORTED_FINGERPRINT_VERSIONS:
        raise ValueError(f"UNSUPPORTED_FINGERPRINT_VERSION: '{prediction_fingerprint_version}'.")

    payload = {
        "dataset_id": scope.dataset_id,
        "domain": scope.domain,
        "factory_id": str(scope.factory_id),
        "identity_namespace": scope.identity_namespace,
        "identity_version": scope.identity_version,
        "observation_id_version": PREDICTION_OBSERVATION_ID_VERSION,
        "prediction_dataset_revision_id": str(prediction_dataset_revision_id),
        "prediction_fingerprint_version": prediction_fingerprint_version,
        "prediction_input_sha256": prediction_input_sha256,
        "process": scope.process,
        "row_position": row_position,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return uuid5(PREDICTION_OBSERVATION_NAMESPACE_UUID, canonical)


class PredictionObservation(BaseModel):
    """Immutable prediction observation separate from historical RecordVersion."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    observation_id: UUID = Field(default_factory=uuid4)
    scope: RecordScope
    prediction_dataset_revision_id: UUID
    row_position: int = Field(ge=0)
    business_key_sha256: SHA256Digest | None = None
    prediction_input_sha256: SHA256Digest
    prediction_fingerprint_version: ContractVersion | None = None
    resolution_status: PredictionIdentityStatus
    known_record_id: UUID | None = None
    reason: NonEmptyString | None = None

    @property
    def resolved_prediction_fingerprint_format(self) -> FingerprintFormat:
        """Return explicit format when unambiguous; legacy v2 or omitted version is UNKNOWN."""
        if self.prediction_fingerprint_version == FINGERPRINT_VERSION_V3:
            return FingerprintFormat.CANONICAL_V3
        if self.prediction_fingerprint_version == FINGERPRINT_VERSION_V1:
            return FingerprintFormat.LEGACY_V1
        return FingerprintFormat.UNKNOWN

    @property
    def expected_deterministic_observation_id(self) -> UUID | None:
        """Return expected deterministic UUIDv5 observation ID when version metadata is present."""
        if self.prediction_fingerprint_version is None:
            return None
        return calculate_prediction_observation_id(
            scope=self.scope,
            prediction_dataset_revision_id=self.prediction_dataset_revision_id,
            row_position=self.row_position,
            prediction_input_sha256=self.prediction_input_sha256,
            prediction_fingerprint_version=self.prediction_fingerprint_version,
        )

    @property
    def has_verified_deterministic_observation_id(self) -> bool:
        """Return True iff observation_id matches the deterministic UUIDv5 specification."""
        expected = self.expected_deterministic_observation_id
        return expected is not None and self.observation_id == expected

    @model_validator(mode="after")
    def validate_observation(self) -> Self:
        if (
            self.prediction_fingerprint_version is not None
            and self.prediction_fingerprint_version not in SUPPORTED_FINGERPRINT_VERSIONS
        ):
            raise ValueError(
                f"UNSUPPORTED_FINGERPRINT_VERSION: '{self.prediction_fingerprint_version}'."
            )
        if self.resolution_status == PredictionIdentityStatus.KNOWN_HISTORICAL:
            if self.known_record_id is None:
                raise ValueError(
                    "Known historical prediction observation requires known_record_id."
                )
            if self.business_key_sha256 is None:
                raise ValueError(
                    "Known historical prediction observation requires business_key_sha256."
                )
        elif self.known_record_id is not None:
            raise ValueError("Only KNOWN_HISTORICAL observations may expose known_record_id.")
        if (
            self.resolution_status
            in {
                PredictionIdentityStatus.UNVERIFIED,
                PredictionIdentityStatus.AMBIGUOUS,
                PredictionIdentityStatus.MIGRATION_REQUIRED,
            }
            and self.reason is None
        ):
            raise ValueError("Reviewable prediction observation requires a reason.")
        if (
            "observation_id" not in self.model_fields_set
            and self.prediction_fingerprint_version is not None
        ):
            deterministic_id = calculate_prediction_observation_id(
                scope=self.scope,
                prediction_dataset_revision_id=self.prediction_dataset_revision_id,
                row_position=self.row_position,
                prediction_input_sha256=self.prediction_input_sha256,
                prediction_fingerprint_version=self.prediction_fingerprint_version,
            )
            object.__setattr__(self, "observation_id", deterministic_id)
        return self


class PredictionObservationBatch(BaseModel):
    """Batch of resolved prediction observations (never historical DatasetRecordMembership)."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    scope: RecordScope
    prediction_dataset_revision_id: UUID
    observations: tuple[PredictionObservation, ...]

    @property
    def row_count(self) -> int:
        return len(self.observations)

    @property
    def observations_by_row_position(self) -> dict[int, PredictionObservation]:
        return {obs.row_position: obs for obs in self.observations}

    @property
    def ordered_observations(self) -> tuple[PredictionObservation, ...]:
        return tuple(sorted(self.observations, key=lambda obs: obs.row_position))

    def validate_artifact(self, artifact: "DatasetArtifact") -> None:
        """Verify batch scope, revision, non-emptiness, and row coverage against artifact."""
        from taqamind.core.interfaces.dataset import DatasetState

        metadata = artifact.metadata
        if metadata.state == DatasetState.RAW:
            raise ValueError("Raw dataset cannot have resolved prediction observations.")
        if artifact.reference.factory_id != self.scope.factory_id:
            raise ValueError("Observation batch factory_id does not match artifact reference.")
        if self.prediction_dataset_revision_id != metadata.revision_id:
            raise ValueError("Observation batch dataset revision mismatch.")
        for field in ("factory_id", "domain", "process", "dataset_id"):
            if getattr(self.scope, field) != getattr(metadata, field):
                raise ValueError(f"Observation batch scope mismatch for '{field}'.")
        if metadata.row_count is None or metadata.row_count <= 0:
            raise ValueError("Prediction artifact must contain at least one row.")
        if self.row_count == 0:
            raise ValueError(
                "Empty prediction observation batch cannot cover a non-empty prediction artifact."
            )
        if self.row_count != metadata.row_count:
            raise ValueError("Observation count does not match prediction artifact row count.")
        positions = {obs.row_position for obs in self.observations}
        if positions != set(range(metadata.row_count)):
            raise ValueError(
                "Observation row positions must cover every physical row from 0 to row_count - 1."
            )

    @model_validator(mode="after")
    def validate_batch(self) -> Self:
        seen_ids: set[UUID] = set()
        seen_positions: set[int] = set()
        for obs in self.observations:
            if obs.scope != self.scope:
                raise ValueError("Observation scope does not match batch scope.")
            if obs.prediction_dataset_revision_id != self.prediction_dataset_revision_id:
                raise ValueError("Observation dataset revision does not match batch revision.")
            if obs.observation_id in seen_ids:
                raise ValueError("Observation IDs must be unique within batch.")
            seen_ids.add(obs.observation_id)
            if obs.row_position in seen_positions:
                raise ValueError("Observation row positions must be unique within batch.")
            seen_positions.add(obs.row_position)

        if seen_positions != set(range(len(self.observations))):
            raise ValueError(
                "Observation row positions must form a contiguous sequence from 0 to row_count - 1."
            )
        return self
