"""Identity and outcomes for the scoped Waste composition workflow."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, field_validator

from taqamind.analytics.energy_tariff import TariffSchedule
from taqamind.analytics.financial import PriceBasisKind
from taqamind.analytics.numeric import canonical_decimal_str, parse_financial_decimal
from taqamind.analytics.prediction_consumer import Forecast, ForecastEstimate
from taqamind.core.contracts.target import ContractVersion
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.core.interfaces.prediction import PredictionModelIdentity, PredictionStatus

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return value.astimezone(UTC)


def _identity_value(value: object) -> str:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return canonical_decimal_str(value)
    if isinstance(value, datetime):
        return utc(value).isoformat()
    raise TypeError(f"Unsupported identity value type: {type(value).__name__}")


def fingerprint(purpose: str, payload: object) -> str:
    """Hash typed, versioned identity content independently of ambient Decimal settings."""
    raw = json.dumps(
        {"protocol": "taqamind.cei.v1", "purpose": purpose, "payload": payload},
        default=_identity_value,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class _ValuationReference(BaseModel):
    """A reference-only request. The host supplies all producer and financial authorities."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: UUID
    scope: ModelScope
    prediction_id: UUID
    contract_version: ContractVersion
    as_of: AwareDatetime

    @field_validator("as_of")
    @classmethod
    def _normalize_time(cls, value: datetime) -> datetime:
        return utc(value)

    def validated(self) -> Self:
        """Revalidate nested data even after an unchecked model_copy."""
        return type(self).model_validate(self.model_dump(warnings="error"))


class WasteValuationRequest(_ValuationReference):
    accounting_scope: Label
    material_code: Label
    price_kind: PriceBasisKind
    disposition_policy_ref: Label | None = None

    @property
    def request_sha256(self) -> str:
        return fingerprint("waste_valuation_request", self.validated().model_dump())


class EnergyValuationRequest(_ValuationReference):
    """Reference to an already issued synthetic active-electrical-energy forecast."""

    billing_scope: Label
    mode: Literal["synthetic_reference", "operational"]

    @property
    def request_sha256(self) -> str:
        return fingerprint("energy_valuation_request", self.validated().model_dump())


ValuationRequest = WasteValuationRequest | EnergyValuationRequest


class ApprovedDisposition(BaseModel):
    """Host-resolved approved fraction for a requested recovery/disposal policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    policy_ref: Label
    eligible_fraction: Decimal

    @field_validator("eligible_fraction", mode="before")
    @classmethod
    def _admit_fraction(cls, value: object) -> Decimal:
        fraction = parse_financial_decimal(value, allow_negative=False)
        if fraction > 1:
            raise ValueError("DISPOSITION_FRACTION_MUST_NOT_EXCEED_ONE")
        return fraction


class Outcome(StrEnum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"
    NOT_RUN = "not_run"


@dataclass(frozen=True, slots=True)
class StageOutcome:
    status: Outcome
    reason: str
    engine_status: str | None = None


@dataclass(frozen=True, slots=True)
class IssuedRowReference:
    row_position: int | None
    observation_id: UUID | None
    record_id: UUID | None
    status: PredictionStatus


@dataclass(frozen=True, slots=True)
class IssuanceEvidence:
    issuer_id: str
    issued_at: datetime
    producer_finished_at: datetime
    synthetic_reference: bool
    receipt_sha256: str
    payload_sha256: str
    prediction_id: UUID
    prediction_execution_id: UUID
    model: PredictionModelIdentity
    contract_sha256: str
    request_revision_id: UUID
    engineered_revision_id: UUID
    cutoff: str
    rows: tuple[IssuedRowReference, ...]


@dataclass(frozen=True, slots=True)
class DependencyBinding:
    """Actual admitted authorities. Missing valuation evidence is bound explicitly."""

    issuance: IssuanceEvidence
    effective_price_id: str | None
    price_policy_version: str | None
    price_content_sha256: str | None
    price_resolution_reason: str | None
    currency: str | None
    approved_disposition: ApprovedDisposition | None
    sha256: str
    tariff: TariffSchedule | None = None
    tariff_content_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class WasteValuationResult:
    request_id: UUID
    status: Outcome
    prediction: StageOutcome
    valuation: StageOutcome
    forecast: Forecast | None = None
    indicative_estimate: ForecastEstimate | None = None
    dependencies: DependencyBinding | None = None
    replayed: bool = False
    financial_limitations: tuple[str, ...] = ()
    verified_issuance: IssuanceEvidence | None = None

    @property
    def issuance_evidence(self) -> IssuanceEvidence | None:
        """Preserve verified physical provenance before financial authority is available."""
        return (
            self.dependencies.issuance if self.dependencies is not None else self.verified_issuance
        )
