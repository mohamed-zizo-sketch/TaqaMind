"""Internal trust boundaries and referential validators for prediction observations.

This module has no dependency on ``membership_builder`` or ``record_lineage`` so both
layers can share sealed provenance carriers and authoritative historical reference
validation without introducing circular imports.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.interfaces.dataset import DatasetArtifact
from taqamind.core.interfaces.dataset_registry import (
    RecordLineageRegistry,
    RegistryError,
)
from taqamind.core.interfaces.fingerprint import (
    FINGERPRINT_VERSION_V3,
    FingerprintFormat,
)
from taqamind.core.interfaces.lineage import (
    PredictionIdentityStatus,
    PredictionObservation,
    PredictionObservationBatch,
    RecordIdentity,
    RecordIdentityStatus,
    RecordScope,
)
from taqamind.core.interfaces.storage import DatasetArtifactStorage

_VERIFIED_FRAME_TOKEN = object()
_VERIFIED_REGISTRATION_TOKEN = object()


@dataclass(frozen=True, slots=True)
class VerifiedPredictionFrame:
    """Sealed immutable snapshot bound to one verified prediction artifact read.

    Cannot be instantiated directly by callers; only ``create_verified_prediction_frame``
    (called after authoritative DatasetRegistry verification and bounded ``open_verified``
    CSV reading) can issue an authentic instance.
    """

    _token: object
    scope: RecordScope
    artifact: DatasetArtifact
    contract: DatasetContract
    _storage: DatasetArtifactStorage
    _df: pd.DataFrame
    row_count: int
    columns: tuple[str, ...]

    def __post_init__(self) -> None:
        if self._token is not _VERIFIED_FRAME_TOKEN:
            raise TypeError(
                "VerifiedPredictionFrame cannot be instantiated directly; "
                "use RecordMembershipBuilder.load_verified_prediction_frame()."
            )

    def is_bound_to(
        self,
        *,
        storage: DatasetArtifactStorage,
        scope: RecordScope | None = None,
        artifact: DatasetArtifact | None = None,
        contract: DatasetContract | None = None,
    ) -> bool:
        """Return True iff this snapshot is authentic and matches the expected bindings."""
        if self._token is not _VERIFIED_FRAME_TOKEN:
            return False
        if self._storage is not storage:
            return False
        if scope is not None and self.scope != scope:
            return False
        if artifact is not None and self.artifact != artifact:
            return False
        if contract is not None and self.contract != contract:
            return False
        return True

    def to_dataframe(self) -> pd.DataFrame:
        """Return an isolated deep copy of the verified DataFrame."""
        return self._df.copy(deep=True)


def create_verified_prediction_frame(
    *,
    scope: RecordScope,
    artifact: DatasetArtifact,
    contract: DatasetContract,
    storage: DatasetArtifactStorage,
    df: pd.DataFrame,
) -> VerifiedPredictionFrame:
    """Capture an isolated deep copy of a freshly verified prediction DataFrame."""
    snapshot_df = df.copy(deep=True)
    return VerifiedPredictionFrame(
        _token=_VERIFIED_FRAME_TOKEN,
        scope=scope,
        artifact=artifact,
        contract=contract,
        _storage=storage,
        _df=snapshot_df,
        row_count=len(snapshot_df),
        columns=tuple(str(col) for col in snapshot_df.columns),
    )


@dataclass(frozen=True, slots=True)
class VerifiedObservationRegistration:
    """Sealed proof that an observation batch was derived from a verified registered artifact.

    Prevents direct registry callers from persisting fabricated or unverified batches
    even when those batches carry syntactically valid deterministic UUIDv5 identifiers.
    """

    _token: object
    scope: RecordScope
    artifact: DatasetArtifact
    batch: PredictionObservationBatch
    artifact_content_sha256: str

    def __post_init__(self) -> None:
        if self._token is not _VERIFIED_REGISTRATION_TOKEN:
            raise TypeError(
                "VerifiedObservationRegistration cannot be instantiated directly; "
                "resolve observations through RecordMembershipBuilder."
            )

    def matches(
        self,
        *,
        scope: RecordScope,
        artifact: DatasetArtifact,
        batch: PredictionObservationBatch,
    ) -> bool:
        """Return True iff this sealed registration matches the exact scope, artifact, and batch."""
        return (
            self._token is _VERIFIED_REGISTRATION_TOKEN
            and self.scope == scope
            and self.artifact == artifact
            and self.batch == batch
            and self.artifact_content_sha256 == artifact.reference.content_sha256
        )


def create_verified_observation_registration(
    *,
    scope: RecordScope,
    artifact: DatasetArtifact,
    batch: PredictionObservationBatch,
) -> VerifiedObservationRegistration:
    """Issue a sealed registration proof bound to one verified artifact and observation batch."""
    return VerifiedObservationRegistration(
        _token=_VERIFIED_REGISTRATION_TOKEN,
        scope=scope,
        artifact=artifact,
        batch=batch,
        artifact_content_sha256=artifact.reference.content_sha256,
    )


def validate_known_historical_reference(
    *,
    lineage_registry: RecordLineageRegistry,
    scope: RecordScope,
    observation: PredictionObservation,
) -> RecordIdentity:
    """Verify referential integrity of one KNOWN_HISTORICAL prediction observation.

    Performs O(1) identity lookup plus indexed per-record version inspection without
    scanning the full scope inventory.
    """
    if observation.resolution_status != PredictionIdentityStatus.KNOWN_HISTORICAL:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Expected KNOWN_HISTORICAL observation status."
        )
    if observation.known_record_id is None:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: KNOWN_HISTORICAL observation is missing known_record_id."
        )
    if observation.business_key_sha256 is None:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: KNOWN_HISTORICAL observation is missing "
            "business_key_sha256."
        )

    try:
        identity = lineage_registry.get_identity(
            scope=scope,
            record_id=observation.known_record_id,
        )
    except RegistryError as exc:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced historical record identity "
            f"'{observation.known_record_id}' could not be resolved in scope: {exc}"
        ) from exc

    if identity.record_id != observation.known_record_id:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Registry returned mismatched record_id "
            f"'{identity.record_id}' for expected '{observation.known_record_id}'."
        )
    if identity.scope != scope or identity.scope.factory_id != scope.factory_id:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced historical identity does not belong "
            "to the exact RecordScope and factory."
        )
    if identity.status != RecordIdentityStatus.CONFIRMED or (
        not identity.eligible_for_automatic_matching
    ):
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced historical identity "
            f"'{identity.record_id}' has status '{identity.status.value}' and is not "
            "confirmed/eligible for automatic matching."
        )
    if identity.business_key_sha256 != observation.business_key_sha256:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced historical identity business key "
            "digest does not match verified observation business key digest."
        )
    if identity.business_key_fingerprint_version != FINGERPRINT_VERSION_V3:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced historical identity has non-V3 "
            f"business_key_fingerprint_version '{identity.business_key_fingerprint_version}'."
        )
    if identity.resolved_business_key_fingerprint_format != FingerprintFormat.CANONICAL_V3:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced historical identity has non-V3 "
            f"business_key_fingerprint_format "
            f"'{identity.resolved_business_key_fingerprint_format.value}'."
        )

    try:
        versions = lineage_registry.get_versions(
            scope=scope,
            record_id=identity.record_id,
        )
    except RegistryError as exc:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Failed to load historical versions for "
            f"'{identity.record_id}': {exc}"
        ) from exc

    if not versions:
        raise ValueError(
            "HISTORICAL_REFERENCE_INVALID: Referenced confirmed historical identity "
            f"'{identity.record_id}' has no registered historical content versions."
        )

    for version in versions:
        if version.identity.record_id != identity.record_id or version.identity.scope != scope:
            raise ValueError(
                "HISTORICAL_REFERENCE_INVALID: Historical version identity/scope mismatch "
                f"for '{identity.record_id}'."
            )
        if version.content_fingerprint_version != FINGERPRINT_VERSION_V3:
            raise ValueError(
                "HISTORICAL_REFERENCE_INVALID: Referenced historical record "
                f"'{identity.record_id}' has non-V3 content_fingerprint_version "
                f"'{version.content_fingerprint_version}'."
            )

    return identity


def validate_authoritative_v3_observation_batch(
    *,
    lineage_registry: RecordLineageRegistry,
    scope: RecordScope,
    batch: PredictionObservationBatch,
) -> None:
    """Validate an observation batch for authoritative V3 registration or trusted retry reuse."""
    if batch.scope != scope:
        raise ValueError("Observation batch scope does not match requested scope.")
    if batch.row_count == 0:
        raise ValueError("Cannot register an empty prediction observation batch.")

    for obs in batch.observations:
        if obs.prediction_fingerprint_version != FINGERPRINT_VERSION_V3:
            raise ValueError(
                "UNSUPPORTED_OBSERVATION_FINGERPRINT_VERSION: Observation at row "
                f"{obs.row_position} has prediction_fingerprint_version "
                f"'{obs.prediction_fingerprint_version}' (expected '{FINGERPRINT_VERSION_V3}')."
            )
        if not obs.has_verified_deterministic_observation_id:
            raise ValueError(
                "NON_DETERMINISTIC_OBSERVATION_ID: Observation at row "
                f"{obs.row_position} has observation_id '{obs.observation_id}' which does not "
                "match its deterministic UUIDv5 specification."
            )
        if obs.resolution_status == PredictionIdentityStatus.KNOWN_HISTORICAL:
            validate_known_historical_reference(
                lineage_registry=lineage_registry,
                scope=scope,
                observation=obs,
            )
        elif obs.known_record_id is not None:
            raise ValueError(
                "HISTORICAL_REFERENCE_INVALID: Non-KNOWN_HISTORICAL observation at row "
                f"{obs.row_position} must not expose known_record_id."
            )


__all__ = [
    "VerifiedObservationRegistration",
    "VerifiedPredictionFrame",
    "create_verified_observation_registration",
    "create_verified_prediction_frame",
    "validate_authoritative_v3_observation_batch",
    "validate_known_historical_reference",
]
