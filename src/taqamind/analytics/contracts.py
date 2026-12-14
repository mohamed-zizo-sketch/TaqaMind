"""Immutable portable analytics contracts, digest safeguards, and model_copy revalidation."""

from __future__ import annotations

import json
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from taqamind.core.contracts.feature import NonEmptyString
from taqamind.core.interfaces.artifacts import SHA256Digest, calculate_bytes_sha256

from .numeric import (
    canonical_decimal_str,
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    validate_currency_code,
)

# In-process provenance flag ONLY; does NOT grant external security isolation,
# scientific qualification, or accounting authorization (handled by future Backend/Owner gates).
_INTERNAL_ISSUER_LABEL = "taqamind.analytics.internal_engine"
_ISSUING_INTERNAL_RESULT: ContextVar[bool] = ContextVar("_issuing_internal_result", default=False)


def ensure_valid_model[TModel: BaseModel](obj: object, model_cls: type[TModel]) -> TModel:
    """Re-validate an input model cleanly so Pydantic model_copy bypasses fail closed."""

    if not isinstance(obj, model_cls):
        raise ValueError(f"INVALID_MODEL_TYPE:expected_{model_cls.__name__}")
    raw = {k: getattr(obj, k) for k in model_cls.model_fields}
    return model_cls.model_validate(raw)


class ValueOrigin(StrEnum):
    """Source origin classification preserved separately from availability and accounting status."""

    MEASURED = "MEASURED"
    PREDICTED = "PREDICTED"
    ALLOCATED = "ALLOCATED"
    SCENARIO = "SCENARIO"
    DESCRIPTIVE_PROXY = "DESCRIPTIVE_PROXY"


class ResultAvailability(StrEnum):
    """Analytical result availability state."""

    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    UNDEFINED = "UNDEFINED"
    COLLECTION_ONLY = "COLLECTION_ONLY"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    INVALID = "INVALID"


class ScientificQualification(StrEnum):
    """Industrial/scientific qualification status independent of value origin."""

    UNCONFIRMED = "UNCONFIRMED"
    QUALIFIED = "QUALIFIED"
    COLLECTION_ONLY = "COLLECTION_ONLY"
    SYNTHETIC_REFERENCE = "SYNTHETIC_REFERENCE"
    NON_DECISION_PROXY = "NON_DECISION_PROXY"
    BLOCKED = "BLOCKED"


class FinancialAuthorityStatus(StrEnum):
    """Controller/accounting authorization state."""

    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNAPPROVED = "UNAPPROVED"
    APPROVED = "APPROVED"
    SCENARIO_ONLY = "SCENARIO_ONLY"
    MISSING_AUTHORITY = "MISSING_AUTHORITY"


class QuantityKind(StrEnum):
    """Closed set of physical and monetary quantity kinds."""

    MASS = "mass"
    VOLUME = "volume"
    LENGTH = "length"
    AREA = "area"
    TIME = "time"
    ELECTRICAL_ENERGY = "electrical_energy"
    THERMAL_ENERGY = "thermal_energy"
    POWER = "power"
    COUNT = "count"
    DIMENSIONLESS_RATIO = "dimensionless_ratio"
    STANDARD_GAS_VOLUME = "standard_gas_volume"
    VELOCITY = "velocity"
    YARN_LINEAR_DENSITY = "yarn_linear_density"
    ENGLISH_COTTON_COUNT = "english_cotton_count"
    SPECIFIC_ELECTRICAL_ENERGY = "specific_electrical_energy"
    SPECIFIC_THERMAL_ENERGY = "specific_thermal_energy"
    THROUGHPUT_RATE = "throughput_rate"
    PHYSICAL_INTENSITY = "physical_intensity"
    CURRENCY = "currency"
    CURRENCY_PER_UNIT = "currency_per_unit"


class SectorId(StrEnum):
    """Supported industrial sectors plus cross-sector core scope."""

    IRON_MANUFACTURING = "iron_manufacturing"
    FOOD_BEVERAGE = "food_beverage"
    TEXTILE = "textile"
    CROSS_SECTOR = "cross_sector"


def _require_aware_utc_isoformat(dt: datetime, *, label: str) -> str:
    if dt.utcoffset() is None:
        raise ValueError(f"TIMESTAMP_MUST_BE_TIMEZONE_AWARE:{label}")
    return dt.isoformat()


class CoverageSupport(BaseModel):
    """Explicit expected vs observed support coverage metadata.

    Semantics preserved explicitly:
    - ``missing_count``: submitted records lacking usable numeric values (missing/incomplete).
    - ``absent_expected_count``: expected members never submitted (``expected - submitted``).
    - ``total_missing_support_count``: total shortfall (``expected - observed``).
    - ``measured_zero_count``: qualified observations whose genuine measured value is ``0``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_count: int | None = Field(default=None, ge=0)
    observed_count: int = Field(ge=0)
    missing_count: int = Field(default=0, ge=0)
    submitted_count: int | None = Field(default=None, ge=0)
    absent_expected_count: int = Field(default=0, ge=0)
    rejected_count: int = Field(default=0, ge=0)
    duplicate_ignored_count: int = Field(default=0, ge=0)
    measured_zero_count: int = Field(default=0, ge=0)
    is_provisional_open_period: bool = False
    expected_quantity: Decimal | None = None
    observed_quantity: Decimal | None = None

    @field_validator("expected_quantity", "observed_quantity", mode="before")
    @classmethod
    def _validate_quantities(cls, v: Any) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_support_consistency(self) -> Self:
        if self.expected_count is not None and self.observed_count > self.expected_count:
            raise ValueError("SUPPORT_EXCEEDS_EXPECTED_COUNT")
        if (
            self.expected_count is not None
            and self.submitted_count is not None
            and self.submitted_count > self.expected_count
        ):
            raise ValueError("SUBMITTED_EXCEEDS_EXPECTED_COUNT")
        if self.submitted_count is not None and (
            self.observed_count + self.missing_count > self.submitted_count
        ):
            raise ValueError("OBSERVED_PLUS_MISSING_EXCEEDS_SUBMITTED")
        if (
            self.expected_quantity is not None
            and self.observed_quantity is not None
            and exact_decimal_compare(self.observed_quantity, self.expected_quantity) > 0
        ):
            raise ValueError("OBSERVED_QUANTITY_EXCEEDS_EXPECTED_QUANTITY")
        return self

    @property
    def total_missing_support_count(self) -> int:
        """Total missing population support (submitted missing values + absent expected records)."""

        if self.expected_count is not None:
            return max(0, self.expected_count - self.observed_count)
        return self.missing_count

    @property
    def row_coverage_pct(self) -> Decimal | None:
        """Compute count-based coverage percentage inside isolated Decimal context."""

        if self.expected_count is None or self.expected_count == 0:
            return None
        with isolated_financial_context():
            return (Decimal(self.observed_count) / Decimal(self.expected_count)) * Decimal(100)

    @property
    def quantity_coverage_pct(self) -> Decimal | None:
        """Compute quantity-weighted coverage percentage inside isolated Decimal context."""

        if (
            self.expected_quantity is None
            or self.observed_quantity is None
            or self.expected_quantity.is_zero()
        ):
            return None
        with isolated_financial_context():
            return (self.observed_quantity / self.expected_quantity) * Decimal(100)


class AnalyticsResultEnvelope(BaseModel):
    """Immutable canonical result contract for Shared Business Analytics metrics.

    Note: ``content_sha256`` guarantees payload integrity after construction, while
    ``authoritative_receipt`` indicates in-process construction provenance only. Neither
    substitutes for external Backend authentication or scientific/accounting owner approval.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    factory_id: UUID
    sector: SectorId
    process: NonEmptyString
    measurement_grain: NonEmptyString
    population_id: NonEmptyString
    period_start: datetime
    period_end: datetime
    as_of: datetime
    metric_id: NonEmptyString
    metric_version: NonEmptyString
    quantity_kind: QuantityKind
    unit: NonEmptyString
    currency: str | None = None
    value_origin: ValueOrigin
    availability: ResultAvailability
    scientific_qualification: ScientificQualification
    financial_authority: FinancialAuthorityStatus
    value: Decimal | None = None
    numerator: Decimal | None = None
    denominator: Decimal | None = None
    coverage: CoverageSupport
    source_provenance: tuple[NonEmptyString, ...]
    calculation_policy: NonEmptyString
    warnings: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    authoritative_receipt: bool = False
    receipt_issuer: str | None = None
    content_sha256: SHA256Digest | None = None

    @field_validator("value", "numerator", "denominator", mode="before")
    @classmethod
    def _validate_decimal_fields(cls, v: Any) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=True)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_currency_code(v)

    @field_validator("source_provenance", mode="after")
    @classmethod
    def _validate_provenance_non_empty(
        cls, v: tuple[NonEmptyString, ...]
    ) -> tuple[NonEmptyString, ...]:
        if not v:
            raise ValueError("SOURCE_PROVENANCE_REQUIRED")
        return v

    def canonical_payload_dict(self) -> dict[str, Any]:
        """Return context-independent canonical dictionary excluding mutable receipt/digest."""

        cov = ensure_valid_model(self.coverage, CoverageSupport)
        return {
            "factory_id": str(self.factory_id),
            "sector": self.sector.value,
            "process": self.process,
            "measurement_grain": self.measurement_grain,
            "population_id": self.population_id,
            "period_start": _require_aware_utc_isoformat(self.period_start, label="period_start"),
            "period_end": _require_aware_utc_isoformat(self.period_end, label="period_end"),
            "as_of": _require_aware_utc_isoformat(self.as_of, label="as_of"),
            "metric_id": self.metric_id,
            "metric_version": self.metric_version,
            "quantity_kind": self.quantity_kind.value,
            "unit": self.unit,
            "currency": self.currency,
            "value_origin": self.value_origin.value,
            "availability": self.availability.value,
            "scientific_qualification": self.scientific_qualification.value,
            "financial_authority": self.financial_authority.value,
            "value": None if self.value is None else canonical_decimal_str(self.value),
            "numerator": None if self.numerator is None else canonical_decimal_str(self.numerator),
            "denominator": (
                None if self.denominator is None else canonical_decimal_str(self.denominator)
            ),
            "coverage": {
                "expected_count": cov.expected_count,
                "observed_count": cov.observed_count,
                "missing_count": cov.missing_count,
                "submitted_count": cov.submitted_count,
                "absent_expected_count": cov.absent_expected_count,
                "rejected_count": cov.rejected_count,
                "duplicate_ignored_count": cov.duplicate_ignored_count,
                "measured_zero_count": cov.measured_zero_count,
                "is_provisional_open_period": cov.is_provisional_open_period,
                "expected_quantity": (
                    None
                    if cov.expected_quantity is None
                    else canonical_decimal_str(cov.expected_quantity)
                ),
                "observed_quantity": (
                    None
                    if cov.observed_quantity is None
                    else canonical_decimal_str(cov.observed_quantity)
                ),
            },
            "source_provenance": list(self.source_provenance),
            "calculation_policy": self.calculation_policy,
            "warnings": list(self.warnings),
            "reason_codes": list(self.reason_codes),
        }

    def compute_content_sha256(self) -> str:
        """Compute canonical SHA-256 content digest using Core artifact hashing utility."""

        raw = json.dumps(
            self.canonical_payload_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return calculate_bytes_sha256(raw)

    @model_validator(mode="after")
    def _validate_invariants_and_digest(self) -> Self:
        _require_aware_utc_isoformat(self.period_start, label="period_start")
        _require_aware_utc_isoformat(self.period_end, label="period_end")
        _require_aware_utc_isoformat(self.as_of, label="as_of")
        if self.period_start > self.period_end:
            raise ValueError("INVALID_PERIOD_RANGE:period_start_after_period_end")

        # Validate nested CoverageSupport against model_copy bypasses.
        ensure_valid_model(self.coverage, CoverageSupport)

        is_monetary = self.quantity_kind in {QuantityKind.CURRENCY, QuantityKind.CURRENCY_PER_UNIT}
        if is_monetary and self.currency is None:
            raise ValueError("CURRENCY_REQUIRED_FOR_MONETARY_QUANTITY")
        if not is_monetary and self.currency is not None:
            raise ValueError("CURRENCY_FORBIDDEN_FOR_NON_MONETARY_QUANTITY")
        if self.quantity_kind == QuantityKind.CURRENCY and self.unit != self.currency:
            raise ValueError(f"CURRENCY_UNIT_MISMATCH:{self.unit}:{self.currency}")
        if self.quantity_kind == QuantityKind.CURRENCY_PER_UNIT and (
            not self.currency or not self.unit.startswith(f"{self.currency}/")
        ):
            raise ValueError(f"CURRENCY_PER_UNIT_FORMAT_INVALID:{self.unit}:{self.currency}")

        if self.availability in {ResultAvailability.AVAILABLE, ResultAvailability.PARTIAL}:
            if self.value is None:
                raise ValueError(
                    f"NUMERIC_VALUE_REQUIRED_FOR_AVAILABILITY:{self.availability.value}"
                )
            if self.availability == ResultAvailability.PARTIAL:
                has_gap = (
                    (
                        self.coverage.expected_count is not None
                        and self.coverage.observed_count < self.coverage.expected_count
                    )
                    or self.coverage.missing_count > 0
                    or self.coverage.absent_expected_count > 0
                    or self.coverage.is_provisional_open_period
                )
                if not has_gap:
                    raise ValueError("PARTIAL_AVAILABILITY_REQUIRES_COVERAGE_GAP")
        else:
            if self.value is not None:
                raise ValueError(
                    f"NUMERIC_VALUE_MUST_BE_NONE_FOR_AVAILABILITY:{self.availability.value}"
                )

        if self.value_origin == ValueOrigin.DESCRIPTIVE_PROXY and (
            self.scientific_qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("DESCRIPTIVE_PROXY_CANNOT_BE_SCIENTIFICALLY_QUALIFIED")
        if self.value_origin == ValueOrigin.SCENARIO and (
            self.financial_authority == FinancialAuthorityStatus.APPROVED
            or self.scientific_qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("SCENARIO_CANNOT_CLAIM_QUALIFIED_OR_APPROVED_ACTUAL")
        if self.value_origin == ValueOrigin.PREDICTED and (
            self.scientific_qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("PREDICTED_CANNOT_CLAIM_MEASURED_QUALIFICATION")
        if self.availability == ResultAvailability.COLLECTION_ONLY and (
            self.scientific_qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("COLLECTION_ONLY_CANNOT_BE_QUALIFIED")
        if (
            self.scientific_qualification == ScientificQualification.SYNTHETIC_REFERENCE
            and self.financial_authority == FinancialAuthorityStatus.APPROVED
        ):
            raise ValueError("SYNTHETIC_REFERENCE_CANNOT_BE_ACCOUNTING_APPROVED")

        if self.authoritative_receipt:
            if not _ISSUING_INTERNAL_RESULT.get() or (
                self.receipt_issuer != _INTERNAL_ISSUER_LABEL
            ):
                raise ValueError("CALLER_CANNOT_SELF_ASSERT_AUTHORITATIVE_RECEIPT")

        computed = self.compute_content_sha256()
        if self.content_sha256 is not None and self.content_sha256 != computed:
            raise ValueError("CONTENT_DIGEST_MISMATCH")
        if self.content_sha256 is None:
            object.__setattr__(self, "content_sha256", computed)
        return self


def issue_authoritative_result(
    *,
    factory_id: UUID,
    sector: SectorId,
    process: str,
    measurement_grain: str,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    metric_id: str,
    metric_version: str,
    quantity_kind: QuantityKind,
    unit: str,
    currency: str | None,
    value_origin: ValueOrigin,
    availability: ResultAvailability,
    scientific_qualification: ScientificQualification,
    financial_authority: FinancialAuthorityStatus,
    value: Decimal | None,
    coverage: CoverageSupport,
    source_provenance: tuple[str, ...],
    calculation_policy: str,
    numerator: Decimal | None = None,
    denominator: Decimal | None = None,
    warnings: tuple[str, ...] = (),
    reason_codes: tuple[str, ...] = (),
) -> AnalyticsResultEnvelope:
    """Internal calculation-engine builder stamping content digest and provenance metadata.

    Security boundary note: this helper is only an in-process calculation builder. Callers must
    not treat ``authoritative_receipt=True`` from untrusted boundaries as proof of remote auth,
    correct external inputs, or accounting/scientific sign-off.
    """

    cov_valid = ensure_valid_model(coverage, CoverageSupport)
    token = _ISSUING_INTERNAL_RESULT.set(True)
    try:
        return AnalyticsResultEnvelope(
            factory_id=factory_id,
            sector=sector,
            process=process,
            measurement_grain=measurement_grain,
            population_id=population_id,
            period_start=period_start,
            period_end=period_end,
            as_of=as_of,
            metric_id=metric_id,
            metric_version=metric_version,
            quantity_kind=quantity_kind,
            unit=unit,
            currency=currency,
            value_origin=value_origin,
            availability=availability,
            scientific_qualification=scientific_qualification,
            financial_authority=financial_authority,
            value=value,
            numerator=numerator,
            denominator=denominator,
            coverage=cov_valid,
            source_provenance=source_provenance,
            calculation_policy=calculation_policy,
            warnings=warnings,
            reason_codes=reason_codes,
            authoritative_receipt=True,
            receipt_issuer=_INTERNAL_ISSUER_LABEL,
        )
    finally:
        _ISSUING_INTERNAL_RESULT.reset(token)


def revalidate_result_envelope(
    envelope: AnalyticsResultEnvelope,
    *,
    require_internal_engine_provenance: bool = False,
) -> AnalyticsResultEnvelope:
    """Revalidate all invariants, nested contracts, and digest integrity (blocks model_copy)."""

    if not isinstance(envelope, AnalyticsResultEnvelope):
        raise ValueError("INVALID_RESULT_ENVELOPE_TYPE")
    if require_internal_engine_provenance and not envelope.authoritative_receipt:
        raise ValueError("CALLER_CONSTRUCTED_RESULT_MISSING_INTERNAL_PROVENANCE")

    # Reconstruct completely from current field values (catching model_copy mutations first).
    computed = envelope.compute_content_sha256()
    if envelope.content_sha256 != computed:
        raise ValueError("CONTENT_DIGEST_MISMATCH_AFTER_REVALIDATION")

    raw = {k: getattr(envelope, k) for k in AnalyticsResultEnvelope.model_fields}
    if raw.get("authoritative_receipt"):
        if require_internal_engine_provenance:
            tok = _ISSUING_INTERNAL_RESULT.set(True)
            try:
                return AnalyticsResultEnvelope.model_validate(raw)
            finally:
                _ISSUING_INTERNAL_RESULT.reset(tok)
        raw["authoritative_receipt"] = False
        raw["receipt_issuer"] = None
    return AnalyticsResultEnvelope.model_validate(raw)


def escaped_payload_digest(payload: dict[str, object]) -> str:
    """Hash tariff and scenario payloads with their original ASCII escape policy."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    return calculate_bytes_sha256(raw)
