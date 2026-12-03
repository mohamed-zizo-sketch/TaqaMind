"""Create verified raw CSV requests for trusted Core workflows."""

from __future__ import annotations

import csv
from io import BytesIO, TextIOWrapper
from pathlib import Path
from uuid import UUID, uuid4

from taqamind.core.contracts import DatasetContract, DatasetPurpose, IndustrialTaskContract
from taqamind.core.interfaces import (
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetMetadata,
    PipelineContext,
)
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.storage import ArtifactSizeLimitError
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.workflow import MappingApproval


def build_csv_request(
    services: CorePlatformServices,
    *,
    csv_path: Path,
    factory_id: UUID,
    task: IndustrialTaskContract,
    contract: DatasetContract,
    purpose: DatasetPurpose,
    approved_by: str,
    explicit_source_units: dict[str, str] | None,
    model_version_id: UUID | None = None,
    reject_post_cutoff: bool = False,
    forbidden_input_columns: tuple[str, ...] = (),
) -> tuple[PipelineContext, DatasetArtifact, MappingApproval]:
    """Bind exact bytes and source declarations without inferring units from aliases."""
    context = PipelineContext.from_task(
        factory_id=factory_id,
        dataset_revision_id=uuid4(),
        task=task,
        purpose=purpose,
        model_version_id=model_version_id,
    )
    limit = services.raw_csv_policy.max_bytes
    with csv_path.open("rb") as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ArtifactSizeLimitError("CSV exceeds the raw byte limit.")
    with TextIOWrapper(BytesIO(payload), encoding="utf-8-sig", newline="") as csv_stream:
        headers = tuple(name.strip() for name in next(csv.reader(csv_stream, strict=True), ()))
    target = contract.target.feature
    target_tokens = {name.strip().casefold() for name in (target.name, *target.aliases)}
    if purpose == DatasetPurpose.PREDICTION and any(
        name.strip().casefold() in target_tokens for name in headers
    ):
        raise ValueError("Prediction dataset must not include the target column.")
    blocked = {name.strip().casefold() for name in forbidden_input_columns}
    if purpose == DatasetPurpose.PREDICTION and reject_post_cutoff:
        blocked.update(
            name.strip().casefold()
            for feature in contract.all_columns
            if not contract.is_available_at_prediction(feature)
            for name in (feature.name, *feature.aliases)
        )
    if any(name.casefold() in blocked for name in headers):
        raise ValueError("CSV contains a forbidden post-production field.")
    fields = {
        name.strip().casefold(): feature
        for feature in contract.all_columns
        for name in (feature.name, *feature.aliases)
        if purpose != DatasetPurpose.PREDICTION or feature != target
    }
    canonical_fields = {
        feature.name.casefold(): feature
        for feature in contract.all_columns
        if purpose != DatasetPurpose.PREDICTION or feature != target
    }
    units = {
        name: feature.unit
        for name in headers
        if (feature := canonical_fields.get(name.casefold())) is not None
        and feature.unit is not None
    }
    raw_units = explicit_source_units or {}
    supplied = {name.strip(): unit for name, unit in raw_units.items()}
    if len(supplied) != len(raw_units):
        raise ValueError("Duplicate source unit approvals refer to one CSV column.")
    if not supplied.keys() <= set(headers):
        raise ValueError("Source unit approval refers to a column absent from the CSV.")
    approval = MappingApproval(
        approved_by=approved_by,
        confirmed_source_columns=tuple(
            name for name in headers if name.strip().casefold() in fields
        ),
        source_units=units | supplied,
    )
    reference = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(payload),
        size_bytes=len(payload),
    )
    services.dataset_storage.put(
        factory_id=factory_id, reference=reference, stream=BytesIO(payload)
    )
    return (
        context,
        DatasetArtifact(
            metadata=DatasetMetadata.create_raw(context, reference.content_sha256),
            reference=reference,
        ),
        approval,
    )
