"""Canonical V1 protocol for bounded, complete record-lineage publication."""

from __future__ import annotations

from collections.abc import Sequence
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
Position = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]
MAX_LINEAGE_ROWS = 256


class LineagePublicationRow(BaseModel):
    """A worker-verified scientific lineage record projected to persistent fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    row_position: Position
    record_canonical_id: Annotated[str, StringConstraints(min_length=1, max_length=512)]
    observation_id: Annotated[str, StringConstraints(min_length=1, max_length=512)]
    record_sha256: Sha256
    trust_status: Literal["verified", "quarantined", "synthetic_reference"]

    def content_sha256(self) -> str:
        if any(
            len(value.encode("utf-8")) > 512 or "\0" in value
            for value in (self.record_canonical_id, self.observation_id)
        ):
            raise ValueError("Invalid UTF-8 lineage key.")
        fields = (
            "taqamind.publication.lineage.row.v1",
            str(self.row_position),
            self.record_canonical_id.encode("utf-8").hex(),
            self.observation_id.encode("utf-8").hex(),
            self.record_sha256,
            self.trust_status,
        )
        return sha256("|".join(fields).encode("ascii")).hexdigest()


class LineageManifestEntry(BaseModel):
    """The stable position and authoritative row-content digest expected by the worker."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    row_position: Position
    content_sha256: Sha256


class LineagePublicationReceipt(BaseModel):
    """The three identities are intentionally distinct from one another."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    finalization_state: Literal["committed", "replay_committed"]
    manifest_sha256: Sha256
    published_set_sha256: Sha256
    row_count: int


def lineage_manifest_entries(
    rows: Sequence[LineagePublicationRow],
) -> tuple[LineageManifestEntry, ...]:
    """Create the ordered manifest entries before issuing the publication command."""
    entries = tuple(
        LineageManifestEntry(row_position=row.row_position, content_sha256=row.content_sha256())
        for row in sorted(rows, key=lambda item: item.row_position)
    )
    _ordered_entries(entries)
    return entries


def _ordered_entries(
    entries: Sequence[LineageManifestEntry],
) -> list[LineageManifestEntry]:
    ordered = sorted(entries, key=lambda item: item.row_position)
    if not 1 <= len(ordered) <= MAX_LINEAGE_ROWS:
        raise ValueError("Unsupported V1 lineage batch size.")
    if [entry.row_position for entry in ordered] != list(range(len(ordered))):
        raise ValueError("V1 must enumerate each physical row position once, starting at zero.")
    return ordered


def lineage_manifest_sha256(
    *,
    organization_id: UUID,
    factory_id: UUID,
    job_id: int,
    canonical_request_sha256: str,
    revision_id: UUID,
    upload_id: UUID,
    storage_generation: int,
    expected: Sequence[LineageManifestEntry],
) -> str:
    """Compute the portable V1 identity from the admitted scope and expected entries."""
    entries = _ordered_entries(expected)
    fields = (
        "taqamind.publication.lineage.manifest.v1",
        str(organization_id),
        str(factory_id),
        str(job_id),
        canonical_request_sha256,
        str(revision_id),
        str(upload_id),
        str(storage_generation),
        str(len(entries)),
        ",".join(f"{entry.row_position}:{entry.content_sha256}" for entry in entries),
    )
    return sha256("|".join(fields).encode("ascii")).hexdigest()
