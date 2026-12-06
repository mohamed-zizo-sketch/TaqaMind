"""Analytics pricing/tariffs, indicative vs. observed financial outcomes, and monitoring."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import (
    ApprovedEnergyTariffRecord,
    ApprovedMaterialPriceRecord,
    IndicativeFinancialOutcomeRecord,
    MetricDefinitionRecord,
    MonitoringMatchRecord,
    ObservedFinancialOutcomeRecord,
)
from taqamind.core.persistence.security import raise_mapped_db_error


class AnalyticsRepository:
    """Role-separated analytics persistence enforcing indicative/observed separation."""

    @staticmethod
    def create_metric_definition(
        conn: Connection,
        *,
        organization_id: UUID,
        metric_code: str,
        sector_code: str,
        platform_module: str,
        formula_version: str,
        unit_code: str,
        assumptions: dict[str, Any],
        definition_sha256: str,
    ) -> MetricDefinitionRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO analytics.metric_definitions (
                            organization_id, metric_code, sector_code, platform_module,
                            formula_version, unit_code, assumptions_jsonb, definition_sha256
                        ) VALUES (
                            :oid, :mcode, :sec, :pmod, :fver, :unit,
                            CAST(:assump AS jsonb), :sha
                        )
                        RETURNING metric_def_id, organization_id, metric_code, sector_code,
                                  platform_module, formula_version, unit_code,
                                  assumptions_jsonb, definition_sha256, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "mcode": metric_code,
                        "sec": sector_code,
                        "pmod": platform_module,
                        "fver": formula_version,
                        "unit": unit_code,
                        "assump": json.dumps(assumptions, sort_keys=True),
                        "sha": definition_sha256,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_metric_definition")
        return MetricDefinitionRecord.model_validate(dict(row))

    @staticmethod
    def approve_material_price(
        conn: Connection,
        *,
        factory_id: UUID,
        material_code: str,
        price_kind: str,
        currency_code: str,
        unit_price: Decimal,
        unit_code: str,
        effective_from: datetime,
        effective_to: datetime | None,
        policy_version: str,
        content_sha256: str,
    ) -> UUID:
        if not isinstance(unit_price, Decimal) or not unit_price.is_finite():
            raise ValueError("unit_price must be a finite Decimal.")
        try:
            price_id = conn.execute(
                text(
                    """
                    SELECT analytics.approve_material_price(
                        CAST(:fid AS uuid),
                        CAST(:mcode AS text),
                        CAST(:pkind AS text),
                        CAST(:curr AS text),
                        CAST(:uprice AS numeric),
                        CAST(:ucode AS text),
                        pg_catalog.tstzrange(
                            CAST(:efrom AS timestamptz),
                            CAST(:eto AS timestamptz),
                            '[)'
                        ),
                        CAST(:pver AS text),
                        CAST(:csha AS text)
                    )
                    """
                ),
                {
                    "fid": factory_id,
                    "mcode": material_code,
                    "pkind": price_kind,
                    "curr": currency_code,
                    "uprice": unit_price,
                    "ucode": unit_code,
                    "efrom": effective_from,
                    "eto": effective_to,
                    "pver": policy_version,
                    "csha": content_sha256,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "approve_material_price")
        return price_id

    @staticmethod
    def list_approved_material_prices(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, limit: int = 100
    ) -> list[ApprovedMaterialPriceRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT price_id, organization_id, factory_id, material_code,
                               price_kind, currency_code, unit_price, unit_code,
                               lower(effective_range) AS effective_from,
                               upper(effective_range) AS effective_to,
                               policy_version, content_sha256, approved_by_user_id, approved_at
                        FROM analytics.approved_material_prices
                        WHERE organization_id = :oid AND factory_id = :fid
                        ORDER BY approved_at DESC, price_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_approved_material_prices")
        return [ApprovedMaterialPriceRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def approve_energy_tariff(
        conn: Connection,
        *,
        factory_id: UUID,
        billing_scope: str,
        tariff_mode: str,
        currency_code: str,
        rate_per_kwh: Decimal,
        demand_charge: Decimal,
        effective_from: datetime,
        effective_to: datetime | None,
        tariff_schedule: dict[str, Any],
        content_sha256: str,
    ) -> UUID:
        if not isinstance(rate_per_kwh, Decimal) or not rate_per_kwh.is_finite():
            raise ValueError("rate_per_kwh must be a finite Decimal.")
        if not isinstance(demand_charge, Decimal) or not demand_charge.is_finite():
            raise ValueError("demand_charge must be a finite Decimal.")
        try:
            tariff_id = conn.execute(
                text(
                    """
                    SELECT analytics.approve_energy_tariff(
                        CAST(:fid AS uuid),
                        CAST(:bscope AS text),
                        CAST(:tmode AS text),
                        CAST(:curr AS text),
                        CAST(:rate AS numeric),
                        CAST(:dchg AS numeric),
                        pg_catalog.tstzrange(
                            CAST(:efrom AS timestamptz),
                            CAST(:eto AS timestamptz),
                            '[)'
                        ),
                        CAST(:sched AS jsonb),
                        CAST(:csha AS text)
                    )
                    """
                ),
                {
                    "fid": factory_id,
                    "bscope": billing_scope,
                    "tmode": tariff_mode,
                    "curr": currency_code,
                    "rate": rate_per_kwh,
                    "dchg": demand_charge,
                    "efrom": effective_from,
                    "eto": effective_to,
                    "sched": json.dumps(tariff_schedule, sort_keys=True),
                    "csha": content_sha256,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "approve_energy_tariff")
        return tariff_id

    @staticmethod
    def list_approved_energy_tariffs(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, limit: int = 100
    ) -> list[ApprovedEnergyTariffRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT tariff_id, organization_id, factory_id, billing_scope,
                               tariff_mode, currency_code, rate_per_kwh, demand_charge,
                               lower(effective_range) AS effective_from,
                               upper(effective_range) AS effective_to,
                               tariff_schedule_jsonb, content_sha256,
                               approved_by_user_id, approved_at
                        FROM analytics.approved_energy_tariffs
                        WHERE organization_id = :oid AND factory_id = :fid
                        ORDER BY approved_at DESC, tariff_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_approved_energy_tariffs")
        return [ApprovedEnergyTariffRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def publish_indicative_financial_outcome(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        prediction_id: UUID,
        platform_module: str,
        accounting_scope: str,
        price_id: UUID | None,
        tariff_id: UUID | None,
        currency_code: str,
        indicative_amount: Decimal,
        is_synthetic_reference: bool,
        canonical_evidence_artifact_id: UUID,
        evidence_sha256: str,
        as_of: datetime,
    ) -> UUID:
        if not isinstance(indicative_amount, Decimal) or not indicative_amount.is_finite():
            raise ValueError("indicative_amount must be a finite Decimal.")
        try:
            outcome_id = conn.execute(
                text(
                    """
                    SELECT analytics.publish_indicative_financial_outcome(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:pid AS uuid),
                        CAST(:pmod AS text),
                        CAST(:ascope AS text),
                        CAST(:price_id AS uuid),
                        CAST(:tariff_id AS uuid),
                        CAST(:curr AS text),
                        CAST(:amt AS numeric),
                        CAST(:synth AS boolean),
                        CAST(:evid_aid AS uuid),
                        CAST(:esha AS text),
                        CAST(:as_of AS timestamptz)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "pid": prediction_id,
                    "pmod": platform_module,
                    "ascope": accounting_scope,
                    "price_id": price_id,
                    "tariff_id": tariff_id,
                    "curr": currency_code,
                    "amt": indicative_amount,
                    "synth": is_synthetic_reference,
                    "evid_aid": canonical_evidence_artifact_id,
                    "esha": evidence_sha256,
                    "as_of": as_of,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_indicative_financial_outcome")
        return outcome_id

    @staticmethod
    def list_indicative_outcomes(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, limit: int = 50
    ) -> list[IndicativeFinancialOutcomeRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT outcome_id, organization_id, factory_id, prediction_id,
                               platform_module, accounting_scope, price_id, tariff_id,
                               currency_code, indicative_amount, is_realized_savings,
                               is_synthetic_reference, canonical_evidence_artifact_id,
                               evidence_sha256, source_job_id, published_by_worker_id,
                               published_fencing_token, as_of, created_at
                        FROM analytics.indicative_financial_outcomes
                        WHERE organization_id = :oid AND factory_id = :fid
                        ORDER BY as_of DESC, outcome_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_indicative_outcomes")
        return [IndicativeFinancialOutcomeRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def publish_observed_financial_outcome(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        platform_module: str,
        accounting_scope: str,
        measurement_revision_id: UUID,
        price_id: UUID | None,
        tariff_id: UUID | None,
        currency_code: str,
        approved_accounting_cost: Decimal,
        period_from: datetime,
        period_to: datetime,
        supersedes_outcome_id: UUID | None,
        canonical_evidence_artifact_id: UUID,
        evidence_sha256: str,
    ) -> UUID:
        if (
            not isinstance(approved_accounting_cost, Decimal)
            or not approved_accounting_cost.is_finite()
        ):
            raise ValueError("approved_accounting_cost must be a finite Decimal.")
        try:
            obs_id = conn.execute(
                text(
                    """
                    SELECT analytics.publish_observed_financial_outcome(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:pmod AS text),
                        CAST(:ascope AS text),
                        CAST(:mrid AS uuid),
                        CAST(:price_id AS uuid),
                        CAST(:tariff_id AS uuid),
                        CAST(:curr AS text),
                        CAST(:cost AS numeric),
                        pg_catalog.tstzrange(
                            CAST(:pfrom AS timestamptz),
                            CAST(:pto AS timestamptz),
                            '[)'
                        ),
                        CAST(:sup_id AS uuid),
                        CAST(:evid_aid AS uuid),
                        CAST(:esha AS text)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "pmod": platform_module,
                    "ascope": accounting_scope,
                    "mrid": measurement_revision_id,
                    "price_id": price_id,
                    "tariff_id": tariff_id,
                    "curr": currency_code,
                    "cost": approved_accounting_cost,
                    "pfrom": period_from,
                    "pto": period_to,
                    "sup_id": supersedes_outcome_id,
                    "evid_aid": canonical_evidence_artifact_id,
                    "esha": evidence_sha256,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_observed_financial_outcome")
        return obs_id

    @staticmethod
    def list_observed_outcomes(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, limit: int = 50
    ) -> list[ObservedFinancialOutcomeRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT observed_outcome_id, organization_id, factory_id,
                               platform_module, accounting_scope, measurement_revision_id,
                               price_id, tariff_id, currency_code,
                               approved_accounting_cost,
                               lower(period_range) AS period_from,
                               upper(period_range) AS period_to,
                               supersedes_outcome_id, canonical_evidence_artifact_id,
                               evidence_sha256, source_job_id, published_by_worker_id,
                               published_fencing_token, created_at
                        FROM analytics.observed_financial_outcomes
                        WHERE organization_id = :oid AND factory_id = :fid
                        ORDER BY created_at DESC, observed_outcome_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_observed_outcomes")
        return [ObservedFinancialOutcomeRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def publish_monitoring_match(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        prediction_id: UUID,
        measurement_id: int,
        observation_id: str,
        predicted_value: Decimal,
        observed_value: Decimal,
        absolute_error: Decimal,
        qualification_status: str,
        monitoring_result_sha256: str,
    ) -> int:
        for val in (predicted_value, observed_value, absolute_error):
            if not isinstance(val, Decimal) or not val.is_finite():
                raise ValueError("Monitoring numeric values must be finite Decimals.")
        try:
            match_id = conn.execute(
                text(
                    """
                    SELECT analytics.publish_monitoring_match(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:pid AS uuid),
                        CAST(:mid AS bigint),
                        CAST(:obs AS text),
                        CAST(:pval AS numeric),
                        CAST(:oval AS numeric),
                        CAST(:aerr AS numeric),
                        CAST(:qstat AS text),
                        CAST(:msha AS text)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "pid": prediction_id,
                    "mid": measurement_id,
                    "obs": observation_id,
                    "pval": predicted_value,
                    "oval": observed_value,
                    "aerr": absolute_error,
                    "qstat": qualification_status,
                    "msha": monitoring_result_sha256,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_monitoring_match")
        return int(match_id)

    @staticmethod
    def list_monitoring_matches(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        prediction_id: UUID,
        limit: int = 100,
    ) -> list[MonitoringMatchRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT match_id, organization_id, factory_id, prediction_id,
                               measurement_id, observation_id, predicted_value,
                               observed_value, absolute_error, qualification_status,
                               monitoring_result_sha256, source_job_id,
                               published_by_worker_id, published_fencing_token, matched_at
                        FROM analytics.monitoring_matches_and_corrections
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND prediction_id = :pid
                        ORDER BY matched_at DESC, match_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "pid": prediction_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_monitoring_matches")
        return [MonitoringMatchRecord.model_validate(dict(r)) for r in rows]
