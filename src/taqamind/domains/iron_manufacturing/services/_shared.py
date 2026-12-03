"""Shared Core composition and raw request staging helpers for iron_manufacturing."""

from __future__ import annotations

import io
from dataclasses import replace
from uuid import UUID

from taqamind.core.contracts import DatasetContract, DatasetPurpose, FeatureOrigin
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.interfaces.artifacts import (
    ArtifactFormat,
    ArtifactReference,
    calculate_bytes_sha256,
)
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset import DatasetArtifact, DatasetMetadata
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.validation import ContractSemanticValidator
from taqamind.core.workflow import MappingApproval
from taqamind.domains.iron_manufacturing.adapters import UnitAwareColumnMapperAdapter
from taqamind.domains.iron_manufacturing.common.normalization import (
    inspect_raw_csv_headers,
    normalize_header,
)
from taqamind.domains.iron_manufacturing.config import AMBIGUOUS_RAW_HEADERS
from taqamind.domains.iron_manufacturing.domain import (
    PROCESS_DERIVED_FEATURE_SPECS,
    PROCESS_FORBIDDEN_PREDICTORS,
    PROCESS_PHYSICAL_RULES,
)


def compose_iron_core(base: CorePlatformServices, process_id: str) -> CorePlatformServices:
    """Compose a strictly Core-trusted stack configured for the requested Iron Waste process."""
    if process_id not in PROCESS_DERIVED_FEATURE_SPECS:
        raise KeyError(f"Unsupported iron_manufacturing process '{process_id}'.")
    return replace(
        base,
        mapper=UnitAwareColumnMapperAdapter(
            base.dataset_storage,
            resource_policy=base.internal_csv_policy,
        ),
        validator=ContractSemanticValidator(
            base.dataset_storage,
            resource_policy=base.internal_csv_policy,
            rules=PROCESS_PHYSICAL_RULES[process_id],
        ),
        feature_engineer=DeterministicFeatureEngineer(
            base.dataset_storage,
            derived_specs=PROCESS_DERIVED_FEATURE_SPECS[process_id],
            allow_missing_optional_dependencies=True,
            resource_policy=base.internal_csv_policy,
        ),
    )


def stage_raw_csv_artifact(
    dataset_storage: DatasetArtifactStorage,
    *,
    factory_id: UUID,
    context: PipelineContext,
    raw_bytes: bytes,
) -> tuple[DatasetArtifact, str]:
    """Store raw CSV bytes once and build the corresponding RAW DatasetArtifact."""
    source_sha = calculate_bytes_sha256(raw_bytes)
    raw_ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=source_sha,
        size_bytes=len(raw_bytes),
    )
    dataset_storage.put(
        factory_id=factory_id,
        reference=raw_ref,
        stream=io.BytesIO(raw_bytes),
    )
    raw_artifact = DatasetArtifact(
        metadata=DatasetMetadata.create_raw(context=context, source_file_sha256=source_sha),
        reference=raw_ref,
    )
    return raw_artifact, source_sha


def build_mapping_approval(
    *,
    raw_bytes: bytes,
    contract: DatasetContract,
    purpose: DatasetPurpose,
    approved_by: str,
    confirm_all_proposed_mappings: bool,
    confirmed_source_columns: tuple[str, ...] = (),
    column_overrides: dict[str, str] | None = None,
    unit_overrides: dict[str, str] | None = None,
) -> MappingApproval:
    """Build Core MappingApproval respecting Iron aliases, overrides, and prediction boundaries."""
    headers, _, _ = inspect_raw_csv_headers(raw_bytes)
    col_ovr = dict(column_overrides or {})
    unit_ovr = dict(unit_overrides or {})
    target_name = contract.target.feature.name
    forbidden = (
        PROCESS_FORBIDDEN_PREDICTORS.get(contract.process, frozenset())
        if purpose == DatasetPurpose.PREDICTION
        else frozenset()
    )

    candidate_features = [
        feature
        for feature in contract.all_columns
        if not (purpose == DatasetPurpose.PREDICTION and feature.name == target_name)
    ]
    exact_lookup = {feature.name: feature for feature in candidate_features}
    casefold_lookup = {feature.name.casefold(): feature for feature in candidate_features}
    norm_alias_lookup = {
        normalize_header(alias): feature
        for feature in candidate_features
        for alias in feature.aliases
    }
    alias_lookup = {
        alias.strip().casefold(): feature
        for feature in candidate_features
        for alias in feature.aliases
    }

    if len(set(col_ovr.values())) != len(col_ovr):
        raise ValueError("Explicit mapping overrides must target distinct canonical columns.")
    for source, canonical in col_ovr.items():
        if source not in headers:
            raise ValueError(f"Column override source '{source}' is not in artifact.")
        feature = exact_lookup.get(canonical)
        if (
            feature is None
            or canonical in forbidden
            or (
                purpose == DatasetPurpose.PREDICTION
                and not contract.is_available_at_prediction(feature)
            )
        ):
            raise ValueError(f"Column override target '{canonical}' is not permitted in contract.")

    matched_sources: dict[str, tuple[str, str | None, bool]] = {}
    claimed_canonicals: set[str] = set()

    # Pass 0: explicit caller overrides (canonical columns filtered for prediction boundary).
    for src in headers:
        if src in col_ovr:
            canon = col_ovr[src]
            feat = exact_lookup.get(canon)
            if feat is not None and canon not in claimed_canonicals and canon not in forbidden:
                claimed_canonicals.add(canon)
                matched_sources[src] = (canon, feat.unit, True)

    # Pass 1: exact canonical matches.
    for src in headers:
        if src in matched_sources:
            continue
        feat = exact_lookup.get(src)
        if feat is not None and feat.name not in claimed_canonicals and feat.name not in forbidden:
            claimed_canonicals.add(feat.name)
            matched_sources[src] = (feat.name, feat.unit, feat.unit is not None)

    # Pass 2: EN/AR alias matches (blocking bare ambiguous raw headers).
    for src in headers:
        if src in matched_sources:
            continue
        norm_src = normalize_header(src)
        if norm_src in AMBIGUOUS_RAW_HEADERS:
            continue
        feat = alias_lookup.get(src.strip().casefold()) or norm_alias_lookup.get(norm_src)
        if feat is not None and feat.name not in claimed_canonicals and feat.name not in forbidden:
            claimed_canonicals.add(feat.name)
            matched_sources[src] = (feat.name, feat.unit, True)

    # Pass 3: case-insensitive canonical matches (blocking ambiguous headers).
    for src in headers:
        if src in matched_sources:
            continue
        if normalize_header(src) in AMBIGUOUS_RAW_HEADERS:
            continue
        feat = casefold_lookup.get(src.strip().casefold())
        if feat is not None and feat.name not in claimed_canonicals and feat.name not in forbidden:
            claimed_canonicals.add(feat.name)
            matched_sources[src] = (feat.name, feat.unit, True)

    confirmed_list: list[str] = []
    source_units: dict[str, str] = {}
    for src in headers:
        if src not in matched_sources:
            continue
        canon, canonical_unit, req_conf = matched_sources[src]
        override_unit = unit_ovr.get(src, unit_ovr.get(canon))
        if override_unit is not None:
            source_units[src] = override_unit
        elif confirm_all_proposed_mappings and canonical_unit is not None:
            source_units[src] = canonical_unit
        if confirm_all_proposed_mappings and req_conf:
            confirmed_list.append(src)

    # Keep unconfirmed prediction checks aligned with contract raw/derived expectations.
    _ = FeatureOrigin
    final_confirmed = (
        tuple(confirmed_list) if confirm_all_proposed_mappings else tuple(confirmed_source_columns)
    )
    return MappingApproval(
        approved_by=approved_by,
        confirmed_source_columns=final_confirmed,
        source_units=source_units,
        column_overrides=col_ovr,
    )
