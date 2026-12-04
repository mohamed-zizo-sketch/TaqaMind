"""Host-approved actual measurements and bounded append-only revision handling."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from threading import Lock
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    field_validator,
    model_validator,
)

from taqamind.analytics.contracts import QuantityKind
from taqamind.analytics.numeric import admit_physical_to_decimal
from taqamind.analytics.units import AnalyticsUnitAuthority, UnitConversionProvenance
from taqamind.core.contracts import IndustrialTaskContract, PlatformModule
from taqamind.core.contracts.target import ContractVersion
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint

from .contracts import Label, fingerprint, utc

ZonedTime = Annotated[AwareDatetime, AfterValidator(utc)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class FrozenEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    def validated(self) -> Self:
        return type(self).model_validate(self.model_dump(warnings="error"))


class EvidenceMode(StrEnum):
    SYNTHETIC_REFERENCE = "synthetic_reference"
    OPERATIONAL = "operational"


class MonitoringTarget(FrozenEvidence):
    """Pinned scientific and owner-approved boundary for one scoped target."""

    scope: ModelScope
    task_version: ContractVersion
    contract_version: ContractVersion
    contract_sha256: Digest
    target_id: Label
    target_version: ContractVersion
    grain: Label
    boundary: Label
    unit: Label
    evidence_mode: EvidenceMode

    def validate_catalog(self, task: IndustrialTaskContract) -> None:
        c = task.dataset_contract
        target = c.target
        actual = (
            c.domain,
            c.process,
            task.task_id,
            task.version,
            c.version,
            calculate_contract_fingerprint(c),
            target.target_id,
            target.version,
            target.definition.granularity,
            target.feature.unit,
        )
        expected = (
            self.scope.domain,
            self.scope.process,
            self.scope.task_id,
            self.task_version,
            self.contract_version,
            self.contract_sha256,
            self.target_id,
            self.target_version,
            self.grain,
            self.unit,
        )
        if actual != expected:
            raise ValueError("SCIENTIFIC_TARGET_MISMATCH")
        if task.module == PlatformModule.ENERGY_EFFICIENCY and c.domain == "textile":
            raise ValueError("TEXTILE_ENERGY_COLLECTION_ONLY")


class MeasurementOrigin(StrEnum):
    MEASURED = "measured"
    ALLOCATED = "allocated"
    THEORETICAL = "theoretical"
    PREDICTED = "predicted"
    THERMAL = "thermal"


class MeasurementQuality(StrEnum):
    VALID = "valid"
    MISSING = "missing"
    INVALID = "invalid"


class ActualMeasurement(FrozenEvidence):
    """Submitted evidence. Fields do not confer scientific qualification."""

    target: MonitoringTarget
    event_id: UUID
    record_id: UUID | None = None
    measurement_id: UUID
    revision_id: UUID
    origin: MeasurementOrigin
    quality: MeasurementQuality
    quantity: Decimal | None
    unit: Label
    source_ref: Label
    instrument_ref: Label
    observed_at: ZonedTime
    available_at: ZonedTime
    supersedes_revision_id: UUID | None = None
    correction_ref: Label | None = None

    @field_validator("quantity", mode="before")
    @classmethod
    def _quantity(cls, value: object) -> Decimal | None:
        return None if value is None else admit_physical_to_decimal(value, allow_negative=False)

    @model_validator(mode="after")
    def _measurement_semantics(self) -> Self:
        if self.observed_at > self.available_at:
            raise ValueError("ACTUAL_AVAILABLE_BEFORE_OBSERVATION")
        if self.quality == MeasurementQuality.VALID and self.quantity is None:
            raise ValueError("VALID_MEASUREMENT_REQUIRES_QUANTITY")
        if self.quality == MeasurementQuality.MISSING and self.quantity is not None:
            raise ValueError("MISSING_MEASUREMENT_CANNOT_CARRY_QUANTITY")
        if (self.supersedes_revision_id is None) != (self.correction_ref is None):
            raise ValueError("CORRECTION_REQUIRES_PREDECESSOR_AND_REASON")
        if self.supersedes_revision_id == self.revision_id:
            raise ValueError("SELF_SUPERSESSION")
        return self

    @property
    def content_sha256(self) -> str:
        return fingerprint("actual_measurement", self.validated().model_dump())


class MeasurementApproval(FrozenEvidence):
    """A scientific host decision tied to the exact submitted revision content."""

    measurement_sha256: Digest
    evidence_mode: EvidenceMode
    authority_ref: Label
    conversion_ref: Label | None = None
    meter_approval_ref: Label | None = None


class AdmissionStatus(StrEnum):
    ADMITTED = "admitted"
    REPLAYED = "replayed"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    CONFLICT = "conflicting_revision"


@dataclass(frozen=True, slots=True)
class AdmittedMeasurement:
    actual: ActualMeasurement
    approval: MeasurementApproval
    admitted_at: datetime
    normalized_quantity: Decimal | None
    conversion: UnitConversionProvenance | None
    unit_rules_sha256: str
    receipt_sha256: str


@dataclass(frozen=True, slots=True)
class AdmissionResult:
    status: AdmissionStatus
    reason: str
    revision: AdmittedMeasurement | None = None


class ActualOutcomeAuthority:
    """Process-local admitted evidence. A trusted host supplies all three decision ports."""

    def __init__(
        self,
        *,
        authorize: Callable[[object, MonitoringTarget], bool],
        resolve_task: Callable[[ModelScope], IndustrialTaskContract],
        approve: Callable[[ActualMeasurement], MeasurementApproval | None],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        capacity: int = 4096,
    ) -> None:
        if type(capacity) is not int or capacity < 1:
            raise ValueError("INVALID_ACTUAL_CAPACITY")
        self._authorize = authorize
        self._resolve_task = resolve_task
        self._approve = approve
        self._clock = clock
        self._capacity = capacity
        self._lock = Lock()
        self._by_revision: dict[tuple[str, UUID], AdmittedMeasurement] = {}
        self._latest: dict[tuple[str, UUID], AdmittedMeasurement] = {}
        self._observed_through: dict[str, datetime] = {}
        self._latest_admission: datetime | None = None

    @staticmethod
    def _scope_key(target: MonitoringTarget) -> str:
        return fingerprint("actual_revision_scope", target.scope.model_dump())

    def admit(self, principal: object, actual: ActualMeasurement) -> AdmissionResult:
        if not isinstance(actual, ActualMeasurement):
            raise TypeError("ACTUAL_MEASUREMENT_REQUIRED")
        actual = actual.validated()
        if self._authorize(principal, actual.target) is not True:
            return AdmissionResult(AdmissionStatus.REJECTED, "OUTCOME_NOT_AUTHORIZED")
        task = self._resolve_task(actual.target.scope)
        try:
            actual.target.validate_catalog(task)
        except ValueError as exc:
            return AdmissionResult(AdmissionStatus.REJECTED, str(exc))
        if (
            actual.origin != MeasurementOrigin.MEASURED
            or actual.quality == MeasurementQuality.INVALID
        ):
            return AdmissionResult(
                AdmissionStatus.REJECTED, "UNSUPPORTED_MEASUREMENT_ORIGIN_OR_QUALITY"
            )
        approval = self._approve(actual)
        if approval is None:
            return AdmissionResult(AdmissionStatus.UNAVAILABLE, "MEASUREMENT_APPROVAL_UNAVAILABLE")
        approval = approval.validated()
        if (
            approval.measurement_sha256 != actual.content_sha256
            or approval.evidence_mode != actual.target.evidence_mode
        ):
            return AdmissionResult(AdmissionStatus.REJECTED, "MEASUREMENT_APPROVAL_MISMATCH")
        energy = task.module == PlatformModule.ENERGY_EFFICIENCY
        if (
            energy
            and actual.target.evidence_mode == EvidenceMode.OPERATIONAL
            and not approval.meter_approval_ref
        ):
            return AdmissionResult(AdmissionStatus.UNAVAILABLE, "METER_APPROVAL_REQUIRED")
        units = AnalyticsUnitAuthority()
        try:
            source, source_kind = units.classify_unit(actual.unit)
            target, target_kind = units.classify_unit(actual.target.unit)
            if source_kind != target_kind or (
                energy and target_kind != QuantityKind.ELECTRICAL_ENERGY
            ):
                raise ValueError("INCOMPATIBLE_TARGET_DIMENSION")
            if (
                source != target or actual.unit != actual.target.unit
            ) and not approval.conversion_ref:
                return AdmissionResult(
                    AdmissionStatus.UNAVAILABLE, "UNIT_CONVERSION_APPROVAL_REQUIRED"
                )
            conversion = (
                None
                if actual.quantity is None
                else units.convert(
                    actual.quantity,
                    source_unit=actual.unit,
                    target_unit=actual.target.unit,
                )
            )
            normalized = conversion.converted_value if conversion else None
            if normalized is not None:
                bounds = task.dataset_contract.target.feature.constraints
                if bounds.minimum is not None:
                    minimum = Decimal(str(bounds.minimum))
                    if normalized < minimum or (
                        normalized == minimum and not bounds.minimum_inclusive
                    ):
                        raise ValueError("ACTUAL_BELOW_TARGET_BOUNDS")
                if bounds.maximum is not None:
                    maximum = Decimal(str(bounds.maximum))
                    if normalized > maximum or (
                        normalized == maximum and not bounds.maximum_inclusive
                    ):
                        raise ValueError("ACTUAL_ABOVE_TARGET_BOUNDS")
        except ValueError:
            return AdmissionResult(
                AdmissionStatus.REJECTED, "INCOMPATIBLE_MEASUREMENT_UNIT_OR_VALUE"
            )
        return self._commit(actual, approval, conversion, units.rules_sha256)

    def _commit(
        self,
        actual: ActualMeasurement,
        approval: MeasurementApproval,
        conversion: UnitConversionProvenance | None,
        rules: str,
    ) -> AdmissionResult:
        scope = self._scope_key(actual.target)
        key = (scope, actual.revision_id)
        series = (scope, actual.measurement_id)
        with self._lock:
            prior = self._by_revision.get(key)
            if prior is not None:
                if (
                    prior.actual.content_sha256 == actual.content_sha256
                    and prior.approval == approval
                    and prior.conversion == conversion
                    and prior.unit_rules_sha256 == rules
                ):
                    return AdmissionResult(AdmissionStatus.REPLAYED, "EXACT_ACTUAL_REVISION", prior)
                return AdmissionResult(AdmissionStatus.CONFLICT, "CONFLICTING_ACTUAL_REVISION")
            previous = self._latest.get(series)
            if previous is None:
                valid_chain = actual.supersedes_revision_id is None
            else:
                last = previous.actual
                valid_chain = (
                    actual.supersedes_revision_id == last.revision_id
                    and actual.target == last.target
                    and actual.event_id == last.event_id
                    and actual.available_at > last.available_at
                )
            if not valid_chain:
                return AdmissionResult(AdmissionStatus.CONFLICT, "INVALID_CORRECTION_CHAIN")
            if len(self._by_revision) >= self._capacity:
                return AdmissionResult(AdmissionStatus.UNAVAILABLE, "LOCAL_ACTUAL_CAPACITY_REACHED")
            now = utc(self._clock())
            observed = self._observed_through.get(scope)
            if (
                actual.available_at > now
                or (self._latest_admission is not None and now < self._latest_admission)
                or (observed is not None and now <= observed)
            ):
                return AdmissionResult(
                    AdmissionStatus.UNAVAILABLE, "ACTUAL_ADMISSION_CLOCK_NOT_READY"
                )
            digest = fingerprint(
                "admitted_measurement",
                {
                    "actual_sha256": actual.content_sha256,
                    "approval": approval.model_dump(),
                    "admitted_at": now,
                    "conversion": conversion.model_dump() if conversion else None,
                    "unit_rules_sha256": rules,
                },
            )
            receipt = AdmittedMeasurement(
                actual,
                approval,
                now,
                conversion.converted_value if conversion else None,
                conversion,
                rules,
                digest,
            )
            self._by_revision[key] = receipt
            self._latest[series] = receipt
            self._latest_admission = now
            status = AdmissionStatus.ADMITTED if conversion else AdmissionStatus.UNAVAILABLE
            reason = "ACTUAL_REVISION_ADMITTED" if conversion else "MEASURED_QUANTITY_MISSING"
            return AdmissionResult(status, reason, receipt)

    def check_read(self, principal: object, target: MonitoringTarget) -> MonitoringTarget:
        """Check scoped read access without opening or advancing an as-of snapshot."""
        target = target.validated()
        if self._authorize(principal, target) is not True:
            raise PermissionError("OUTCOME_NOT_AUTHORIZED")
        return target

    def visible(
        self,
        principal: object,
        target: MonitoringTarget,
        *,
        as_of: datetime,
    ) -> tuple[AdmittedMeasurement, ...]:
        """Pick the latest visible revision of each series, retaining all prior evidence."""
        target = self.check_read(principal, target)
        instant = utc(as_of)
        scope = self._scope_key(target)
        with self._lock:
            if instant > utc(self._clock()):
                raise ValueError("MONITORING_AS_OF_IN_FUTURE")
            self._observed_through[scope] = max(self._observed_through.get(scope, instant), instant)
            visible = {
                r.actual.measurement_id: r
                for r in self._by_revision.values()
                if r.actual.target == target and r.admitted_at <= instant
            }
            return tuple(visible[k] for k in sorted(visible))
