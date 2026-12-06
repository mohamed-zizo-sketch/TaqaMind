"""Portable canonical commitments for scoped scientific publication."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from taqamind.core.persistence.publication_manifest import Sha256

PublicationKind = Literal[
    "dataset_validation_readiness",
    "record_lineage_event",
    "verified_observed_measurement",
    "model_version",
    "prediction_execution",
    "prediction_row",
    "indicative_financial_outcome",
    "observed_financial_outcome",
    "monitoring_match",
    "optimization_result",
    "integrated_decision_evidence",
]

MAX_PUBLICATION_MEMBERS = 10_016
_SEMANTIC_KEYS: dict[PublicationKind, tuple[str, ...]] = {
    "record_lineage_event": ("row_position",),
    "prediction_row": ("row_position",),
    "verified_observed_measurement": ("event_id", "observation_id", "metric_code"),
    "monitoring_match": ("observation_id", "measurement_id"),
}


class ScientificManifestEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: PublicationKind
    member_key_sha256: Sha256
    content_sha256: Sha256


class ScientificPublicationHandle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    finalization_state: Literal["open", "replay_committed"]
    manifest_sha256: Sha256
    published_set_sha256: Sha256 | None


class ObservedMeasurementPublicationRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    event_id: str
    observation_id: str
    metric_code: str
    measured_value: Decimal
    unit_code: str
    receipt_sha256: Sha256
    is_synthetic_reference: bool
    measured_at: AwareDatetime


class MonitoringMatchPublicationRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    measurement_id: int
    observation_id: str
    predicted_value: Decimal
    observed_value: Decimal
    absolute_error: Decimal
    qualification_status: str
    monitoring_result_sha256: Sha256


def canonical_value_v2(value: object) -> str:
    """Encode a JSON-compatible scalar/tree with a deterministic, typed ASCII grammar."""
    if value is None:
        return "n;"
    if isinstance(value, bool):
        return "t;" if value else "f;"
    if isinstance(value, int):
        return f"d{value};"
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Publication decimals must be finite.")
        number = format(value, "f")
        if "." in number:
            number = number.rstrip("0").rstrip(".")
        return f"d{'0' if number == '-0' else number};"
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Publication timestamps require an offset.")
        utc = value.astimezone(UTC)
        timestamp = utc.isoformat(timespec="seconds")
        if utc.microsecond:
            timestamp = timestamp[:-6] + f".{utc.microsecond:06}".rstrip("0") + "+00:00"
        return canonical_value_v2(timestamp)
    if isinstance(value, UUID):
        return canonical_value_v2(str(value))
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("Publication strings cannot contain NUL.")
        return "s" + value.encode("utf-8").hex() + ";"
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("Publication object keys must be strings.")
        return (
            "{"
            + "".join(
                canonical_value_v2(key) + canonical_value_v2(value[key]) for key in sorted(value)
            )
            + "}"
        )
    if isinstance(value, (list, tuple)):
        return "[" + "".join(canonical_value_v2(item) for item in value) + "]"
    raise ValueError("Unsupported publication value. Use Decimal for exact decimal numbers.")


def _commitment(domain: str, value: object) -> str:
    return sha256((domain + "|" + canonical_value_v2(value)).encode("ascii")).hexdigest()


def scientific_manifest_entry(
    kind: PublicationKind, projection: Mapping[str, object]
) -> ScientificManifestEntry:
    """Commit the exact projection documented for a kind before opening finalization."""
    key = [projection[field] for field in _SEMANTIC_KEYS.get(kind, ())]
    return ScientificManifestEntry(
        kind=kind,
        member_key_sha256=_commitment("taqamind.publication.member-key.v2", [kind, key]),
        content_sha256=_commitment("taqamind.publication.member.v2", [kind, projection]),
    )


def ordered_scientific_manifest_entries(
    entries: Sequence[ScientificManifestEntry],
) -> tuple[ScientificManifestEntry, ...]:
    if not 1 <= len(entries) <= MAX_PUBLICATION_MEMBERS:
        raise ValueError("Scientific publication manifest exceeds its member limit.")
    ordered = tuple(sorted(entries, key=lambda entry: (entry.kind, entry.member_key_sha256)))
    if len({(entry.kind, entry.member_key_sha256) for entry in ordered}) != len(ordered):
        raise ValueError("Duplicate semantic publication member.")
    return ordered


def scientific_manifest_sha256(
    *,
    organization_id: UUID,
    factory_id: UUID,
    job_id: int,
    canonical_request_sha256: str,
    entries: Sequence[ScientificManifestEntry],
) -> str:
    ordered = ordered_scientific_manifest_entries(entries)
    return _commitment(
        "taqamind.publication.manifest.v2",
        [
            organization_id,
            factory_id,
            job_id,
            canonical_request_sha256,
            [[entry.kind, entry.member_key_sha256, entry.content_sha256] for entry in ordered],
        ],
    )
