"""Shared waste disposition ledger: atomic posting, conservation, and anti-double-counting.

In-memory / pure calculation posting authority only. Durable distributed idempotency
and PostgreSQL persistence are intentionally excluded from BA-WP02 scope.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from taqamind.core.interfaces.artifacts import calculate_bytes_sha256

from .contracts import FinancialAuthorityStatus, SectorId, ValueOrigin, ensure_valid_model
from .financial import CurrencyAmount
from .numeric import (
    canonical_decimal_str,
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    quantize_currency_amount,
    validate_currency_code,
)
from .units import AnalyticsUnitAuthority, DensitySpec, FabricConversionSpec

_RECOVERY_TYPES = frozenset(
    {
        "recovered_material",
        "recycled_material",
    }
)


class DispositionEventType(StrEnum):
    """Authoritative material and waste lifecycle event categories."""

    MATERIAL_PURCHASE = "material_purchase"
    MATERIAL_ISSUE = "material_issue"
    GENERATED_WASTE = "generated_waste"
    REJECTED_OUTPUT = "rejected_output"
    REWORK = "rework"
    RECOVERED_MATERIAL = "recovered_material"
    RECYCLED_MATERIAL = "recycled_material"
    DISPOSAL = "disposal"
    DOWNGRADED_OUTPUT = "downgraded_output"


class PostingAdmissionStatus(StrEnum):
    """Admission outcome for an incoming posting event."""

    FIRST_VALID = "FIRST_VALID"
    EXACT_REPLAY_IGNORED = "EXACT_REPLAY_IGNORED"
    DISTINCT_EVENT_ADMITTED = "DISTINCT_EVENT_ADMITTED"
    ADJUSTMENT_ADMITTED = "ADJUSTMENT_ADMITTED"


class WastePostingEvent(BaseModel):
    """Immutable accounting/disposition posting event rejecting non-actual origins."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    posting_id: str = Field(min_length=1)
    physical_event_id: str = Field(min_length=1)
    disposition_group_id: str = Field(min_length=1)
    factory_id: UUID
    sector: SectorId
    process: str = Field(min_length=1)
    accounting_policy_version: str = Field(min_length=1)
    event_type: DispositionEventType
    quantity: Decimal
    unit: str = Field(min_length=1)
    amount: Decimal
    currency: str
    effective_at: datetime
    source_provenance: str = Field(min_length=1)
    supersedes_posting_id: str | None = None
    value_origin: ValueOrigin = ValueOrigin.MEASURED
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.APPROVED

    @field_validator("quantity", mode="before")
    @classmethod
    def _validate_qty(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amt(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=True)

    @field_validator("currency")
    @classmethod
    def _validate_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @model_validator(mode="after")
    def _validate_event_rules(self) -> Self:
        if self.effective_at.utcoffset() is None:
            raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:effective_at")
        if self.financial_authority != FinancialAuthorityStatus.APPROVED:
            raise ValueError("POSTING_EVENT_REQUIRES_APPROVED_FINANCIAL_AUTHORITY")
        if self.value_origin not in {ValueOrigin.MEASURED, ValueOrigin.ALLOCATED}:
            raise ValueError(
                f"NON_ACTUAL_ORIGIN_FORBIDDEN_IN_POSTING_LEDGER:{self.value_origin.value}"
            )
        if self.supersedes_posting_id is not None and not self.supersedes_posting_id.strip():
            raise ValueError("EMPTY_SUPERSEDES_POSTING_ID")
        return self

    def payload_sha256(self) -> str:
        """Compute canonical SHA-256 over posting contents for replay/conflict detection."""

        body = {
            "posting_id": self.posting_id,
            "physical_event_id": self.physical_event_id,
            "disposition_group_id": self.disposition_group_id,
            "factory_id": str(self.factory_id),
            "sector": self.sector.value,
            "process": self.process,
            "accounting_policy_version": self.accounting_policy_version,
            "event_type": self.event_type.value,
            "quantity": canonical_decimal_str(self.quantity),
            "unit": self.unit,
            "amount": canonical_decimal_str(self.amount),
            "currency": self.currency,
            "effective_at": self.effective_at.isoformat(),
            "source_provenance": self.source_provenance,
            "supersedes_posting_id": self.supersedes_posting_id,
            "value_origin": self.value_origin.value,
            "financial_authority": self.financial_authority.value,
        }
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
            "utf-8"
        )
        return calculate_bytes_sha256(encoded)


class WasteLedgerSummary(BaseModel):
    """Segregated material purchase, issue, cash waste, and downgrade opportunity summary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    factory_id: UUID
    currency: str
    admitted_posting_count: int
    replayed_ignored_count: int
    purchased_material_cost: CurrencyAmount
    issued_material_cost: CurrencyAmount
    gross_waste_cost: CurrencyAmount
    recovery_credit: CurrencyAmount
    disposal_cost: CurrencyAmount
    incremental_rework_cost: CurrencyAmount
    net_accounting_cash_waste_cost: CurrencyAmount
    downgrade_opportunity_loss: CurrencyAmount
    management_combined_waste_and_downgrade_figure: CurrencyAmount
    conservation_verified_groups: tuple[str, ...]
    management_combined_flag: str = (
        "MANAGEMENT_DECISION_SUPPORT_ONLY_EXCLUDES_ACCOUNTING_EQUIVALENCE"
    )


class WasteDispositionLedger:
    """Atomic in-memory waste disposition ledger enforcing material conservation."""

    def __init__(
        self,
        *,
        factory_id: UUID,
        currency: str,
        unit_authority: AnalyticsUnitAuthority | None = None,
    ) -> None:
        self._factory_id = factory_id
        self._currency = validate_currency_code(currency)
        self._unit_authority = unit_authority or AnalyticsUnitAuthority()
        self._postings: dict[str, tuple[WastePostingEvent, str]] = {}
        self._superseded_ids: set[str] = set()
        self._replayed_count: int = 0

    def _active_entries(self) -> list[WastePostingEvent]:
        return [ev for pid, (ev, _) in self._postings.items() if pid not in self._superseded_ids]

    def _assert_group_conservation_on(
        self,
        *,
        events: list[WastePostingEvent],
        disposition_group_id: str,
        target_unit: str,
        density: DensitySpec | None = None,
        fabric_spec: FabricConversionSpec | None = None,
    ) -> Decimal:
        group_events = [ev for ev in events if ev.disposition_group_id == disposition_group_id]
        gen_events = [
            ev for ev in group_events if ev.event_type == DispositionEventType.GENERATED_WASTE
        ]
        term_events = [
            ev
            for ev in group_events
            if ev.event_type
            in {
                DispositionEventType.RECOVERED_MATERIAL,
                DispositionEventType.RECYCLED_MATERIAL,
                DispositionEventType.DISPOSAL,
            }
        ]

        if not term_events:
            with isolated_financial_context():
                return sum(
                    (
                        self._unit_authority.convert(
                            ev.quantity,
                            source_unit=ev.unit,
                            target_unit=target_unit,
                            density=density,
                            fabric_spec=fabric_spec,
                        ).converted_value
                        for ev in gen_events
                    ),
                    Decimal(0),
                )

        if not gen_events:
            raise ValueError(f"MISSING_GENERATED_WASTE_BASELINE:{disposition_group_id}")

        with isolated_financial_context():
            gen_total = sum(
                (
                    self._unit_authority.convert(
                        ev.quantity,
                        source_unit=ev.unit,
                        target_unit=target_unit,
                        density=density,
                        fabric_spec=fabric_spec,
                    ).converted_value
                    for ev in gen_events
                ),
                Decimal(0),
            )
            term_total = sum(
                (
                    self._unit_authority.convert(
                        ev.quantity,
                        source_unit=ev.unit,
                        target_unit=target_unit,
                        density=density,
                        fabric_spec=fabric_spec,
                    ).converted_value
                    for ev in term_events
                ),
                Decimal(0),
            )
        if exact_decimal_compare(term_total, gen_total) > 0:
            raise ValueError(
                f"MATERIAL_CONSERVATION_VIOLATED:{disposition_group_id}:"
                f"terminal={canonical_decimal_str(term_total)}>generated={canonical_decimal_str(gen_total)}"
            )
        with isolated_financial_context():
            return gen_total - term_total

    def admit(self, raw_event: WastePostingEvent) -> PostingAdmissionStatus:
        """Atomically validate, deduplicate, and admit or replay-ignore a disposition posting.

        All invariants (including conflict, double-counting, adjustment scope, and material
        conservation) are checked against a read-only projection BEFORE mutating ledger state.
        """

        event = ensure_valid_model(raw_event, WastePostingEvent)
        if event.factory_id != self._factory_id:
            raise ValueError("CROSS_FACTORY_POSTING_FORBIDDEN")
        if event.currency != self._currency:
            raise ValueError("MIXED_CURRENCY_POSTING_FORBIDDEN")

        digest = event.payload_sha256()
        existing = self._postings.get(event.posting_id)
        if existing is not None:
            if existing[1] == digest:
                self._replayed_count += 1
                return PostingAdmissionStatus.EXACT_REPLAY_IGNORED
            raise ValueError(f"CONFLICTING_POSTING_IDENTITY:{event.posting_id}")

        current_active = self._active_entries()
        candidate_active = list(current_active)

        if event.supersedes_posting_id is not None:
            prior_entry = self._postings.get(event.supersedes_posting_id)
            if prior_entry is None:
                raise ValueError(f"UNKNOWN_SUPERSEDED_POSTING_ID:{event.supersedes_posting_id}")
            if event.supersedes_posting_id in self._superseded_ids:
                raise ValueError(f"ALREADY_SUPERSEDED_POSTING:{event.supersedes_posting_id}")
            prior_ev = prior_entry[0]
            if prior_ev.disposition_group_id != event.disposition_group_id:
                raise ValueError("ADJUSTMENT_CROSS_GROUP_FORBIDDEN")
            if prior_ev.physical_event_id != event.physical_event_id:
                raise ValueError("ADJUSTMENT_CROSS_PHYSICAL_EVENT_FORBIDDEN")
            if prior_ev.sector != event.sector or prior_ev.process != event.process:
                raise ValueError("ADJUSTMENT_CROSS_PROCESS_FORBIDDEN")
            if prior_ev.accounting_policy_version != event.accounting_policy_version:
                raise ValueError("ADJUSTMENT_POLICY_CHANGE_REQUIRES_AUTHORIZATION")
            if prior_ev.event_type != event.event_type:
                raise ValueError("ADJUSTMENT_CANNOT_CHANGE_DISPOSITION_EVENT_TYPE")
            # Validate compatible unit on adjustment.
            self._unit_authority.convert(
                event.quantity, source_unit=event.unit, target_unit=prior_ev.unit
            )
            candidate_active = [ev for ev in current_active if ev.posting_id != prior_ev.posting_id]
            candidate_active.append(event)
            status = PostingAdmissionStatus.ADJUSTMENT_ADMITTED
        else:
            # Anti-double-counting guards evaluated read-only on active events:
            if event.event_type in {
                DispositionEventType.GENERATED_WASTE,
                DispositionEventType.REJECTED_OUTPUT,
            }:
                if any(
                    ev.physical_event_id == event.physical_event_id
                    and ev.event_type == event.event_type
                    for ev in current_active
                ):
                    raise ValueError(
                        f"DUPLICATE_PHYSICAL_WASTE_OR_REJECT_POSTING:{event.physical_event_id}"
                    )

            if event.event_type == DispositionEventType.REWORK and any(
                ev.disposition_group_id == event.disposition_group_id
                and ev.event_type == DispositionEventType.GENERATED_WASTE
                for ev in current_active
            ):
                raise ValueError(
                    f"DOUBLE_COUNT_FULL_SCRAP_AND_REWORK_FOR_GROUP:{event.disposition_group_id}"
                )

            if event.event_type == DispositionEventType.GENERATED_WASTE and any(
                ev.disposition_group_id == event.disposition_group_id
                and ev.event_type == DispositionEventType.REWORK
                for ev in current_active
            ):
                raise ValueError(
                    f"DOUBLE_COUNT_REWORK_AND_FULL_SCRAP_FOR_GROUP:{event.disposition_group_id}"
                )

            # A physical item cannot simultaneously generate two recovery/recycling credits.
            if event.event_type.value in _RECOVERY_TYPES:
                if any(
                    ev.physical_event_id == event.physical_event_id
                    and ev.event_type.value in _RECOVERY_TYPES
                    for ev in current_active
                ):
                    raise ValueError(
                        f"DUPLICATE_PHYSICAL_RECOVERY_OR_RECYCLE_CLAIM:{event.physical_event_id}"
                    )
                if any(
                    ev.disposition_group_id == event.disposition_group_id
                    and ev.event_type == event.event_type
                    and ev.physical_event_id == event.physical_event_id
                    for ev in current_active
                ):
                    raise ValueError(
                        f"DOUBLE_COUNTED_RECOVERY_CREDIT_FOR_GROUP:{event.disposition_group_id}"
                    )

            same_group_distinct = any(
                ev.disposition_group_id == event.disposition_group_id
                and ev.event_type != event.event_type
                for ev in current_active
            )
            candidate_active.append(event)
            status = (
                PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED
                if same_group_distinct
                else PostingAdmissionStatus.FIRST_VALID
            )

        # Enforce immediate physical conservation if group has recovery/recycling/disposal events.
        group_events = [
            ev for ev in candidate_active if ev.disposition_group_id == event.disposition_group_id
        ]
        has_terminal = any(
            ev.event_type
            in {
                DispositionEventType.RECOVERED_MATERIAL,
                DispositionEventType.RECYCLED_MATERIAL,
                DispositionEventType.DISPOSAL,
            }
            for ev in group_events
        )
        if has_terminal:
            self._assert_group_conservation_on(
                events=candidate_active,
                disposition_group_id=event.disposition_group_id,
                target_unit=group_events[0].unit,
            )

        # Validation succeeded completely — commit atomically.
        if event.supersedes_posting_id is not None:
            self._superseded_ids.add(event.supersedes_posting_id)
        self._postings[event.posting_id] = (event, digest)
        return status

    def physical_balance_check(
        self,
        *,
        disposition_group_id: str,
        total_material_unit: str,
        density: DensitySpec | None = None,
        fabric_spec: FabricConversionSpec | None = None,
    ) -> Decimal:
        """Verify recovered + recycled + disposed mass <= generated waste in compatible units."""

        return self._assert_group_conservation_on(
            events=self._active_entries(),
            disposition_group_id=disposition_group_id,
            target_unit=total_material_unit,
            density=density,
            fabric_spec=fabric_spec,
        )

    def summarize(
        self,
        *,
        density_by_group: dict[str, DensitySpec] | None = None,
        fabric_by_group: dict[str, FabricConversionSpec] | None = None,
    ) -> WasteLedgerSummary:
        """Enforce material conservation across all groups and return segregated valuation."""

        active_events = self._active_entries()
        verified_groups: list[str] = []
        group_ids = sorted({ev.disposition_group_id for ev in active_events})
        d_map = density_by_group or {}
        f_map = fabric_by_group or {}

        for gid in group_ids:
            grp_evs = [ev for ev in active_events if ev.disposition_group_id == gid]
            has_waste_or_term = any(
                ev.event_type
                in {
                    DispositionEventType.GENERATED_WASTE,
                    DispositionEventType.RECOVERED_MATERIAL,
                    DispositionEventType.RECYCLED_MATERIAL,
                    DispositionEventType.DISPOSAL,
                }
                for ev in grp_evs
            )
            if has_waste_or_term:
                self._assert_group_conservation_on(
                    events=active_events,
                    disposition_group_id=gid,
                    target_unit=grp_evs[0].unit,
                    density=d_map.get(gid),
                    fabric_spec=f_map.get(gid),
                )
                verified_groups.append(gid)

        totals: dict[DispositionEventType, Decimal] = {t: Decimal(0) for t in DispositionEventType}
        with isolated_financial_context():
            for ev in active_events:
                totals[ev.event_type] += ev.amount

            purchased = totals[DispositionEventType.MATERIAL_PURCHASE]
            issued = totals[DispositionEventType.MATERIAL_ISSUE]
            gross_waste = totals[DispositionEventType.GENERATED_WASTE]
            recovery = (
                totals[DispositionEventType.RECOVERED_MATERIAL]
                + totals[DispositionEventType.RECYCLED_MATERIAL]
            )
            disposal = totals[DispositionEventType.DISPOSAL]
            rework = totals[DispositionEventType.REWORK]
            net_cash = gross_waste - recovery + disposal + rework
            downgrade = totals[DispositionEventType.DOWNGRADED_OUTPUT]
            combined_mgmt = net_cash + downgrade

        c = self._currency
        return WasteLedgerSummary(
            factory_id=self._factory_id,
            currency=c,
            admitted_posting_count=len(active_events),
            replayed_ignored_count=self._replayed_count,
            purchased_material_cost=CurrencyAmount(
                amount=quantize_currency_amount(purchased, c), currency=c
            ),
            issued_material_cost=CurrencyAmount(
                amount=quantize_currency_amount(issued, c), currency=c
            ),
            gross_waste_cost=CurrencyAmount(
                amount=quantize_currency_amount(gross_waste, c), currency=c
            ),
            recovery_credit=CurrencyAmount(
                amount=quantize_currency_amount(recovery, c), currency=c
            ),
            disposal_cost=CurrencyAmount(amount=quantize_currency_amount(disposal, c), currency=c),
            incremental_rework_cost=CurrencyAmount(
                amount=quantize_currency_amount(rework, c), currency=c
            ),
            net_accounting_cash_waste_cost=CurrencyAmount(
                amount=quantize_currency_amount(net_cash, c), currency=c
            ),
            downgrade_opportunity_loss=CurrencyAmount(
                amount=quantize_currency_amount(downgrade, c), currency=c
            ),
            management_combined_waste_and_downgrade_figure=CurrencyAmount(
                amount=quantize_currency_amount(combined_mgmt, c), currency=c
            ),
            conservation_verified_groups=tuple(verified_groups),
        )
