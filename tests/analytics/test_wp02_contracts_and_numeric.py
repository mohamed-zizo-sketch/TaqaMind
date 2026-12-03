"""Adversarial and contract integrity tests for analytics contracts & Decimal authority."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import (
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_UP,
    Context,
    Decimal,
    Inexact,
    Overflow,
    Rounded,
    localcontext,
)
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics import (
    AnalyticsResultEnvelope,
    CoverageSupport,
    FinancialAuthorityStatus,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
    admit_physical_to_decimal,
    canonical_decimal_str,
    format_noncurrency_display,
    get_currency_scale,
    issue_authoritative_result,
    normalize_decimal_zero,
    parse_financial_decimal,
    quantize_currency_amount,
    revalidate_result_envelope,
    validate_currency_code,
    validate_physical_float,
)


def _sample_window() -> tuple[datetime, datetime, datetime]:
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    as_of = datetime(2026, 11, 2, 1, 0, tzinfo=UTC)
    return start, end, as_of


def test_canonical_envelope_digest_and_tamper_guards() -> None:
    start, end, as_of = _sample_window()
    fid = uuid4()
    env = issue_authoritative_result(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        measurement_grain="shift_run",
        population_id="POP-KW-01",
        period_start=start,
        period_end=end,
        as_of=as_of,
        metric_id="KPI-W11",
        metric_version="1.0.0",
        quantity_kind=QuantityKind.CURRENCY,
        unit="CUR",
        currency="CUR",
        value_origin=ValueOrigin.MEASURED,
        availability=ResultAvailability.AVAILABLE,
        scientific_qualification=ScientificQualification.QUALIFIED,
        financial_authority=FinancialAuthorityStatus.APPROVED,
        value=Decimal("1840.00"),
        coverage=CoverageSupport(expected_count=10, observed_count=10, missing_count=0),
        source_provenance=("ledger:posting-01",),
        calculation_policy="net_cash_waste_v1",
    )
    assert env.content_sha256 is not None
    assert len(env.content_sha256) == 64
    assert revalidate_result_envelope(env, require_internal_engine_provenance=True) == env

    # model_copy mutation bypass must fail closed on revalidation
    tampered = env.model_copy(update={"value": Decimal("9999.00")})
    with pytest.raises(ValueError, match="CONTENT_DIGEST_MISMATCH"):
        revalidate_result_envelope(tampered, require_internal_engine_provenance=True)

    # Nested CoverageSupport model_copy tamper fails closed (invalid count or digest mismatch)
    tampered_cov_invalid = env.model_copy(
        update={"coverage": env.coverage.model_copy(update={"observed_count": 999})}
    )
    with pytest.raises(ValidationError, match="SUPPORT_EXCEEDS_EXPECTED_COUNT"):
        revalidate_result_envelope(tampered_cov_invalid, require_internal_engine_provenance=True)

    tampered_cov_valid = env.model_copy(
        update={"coverage": env.coverage.model_copy(update={"observed_count": 9})}
    )
    with pytest.raises(ValueError, match="CONTENT_DIGEST_MISMATCH"):
        revalidate_result_envelope(tampered_cov_valid, require_internal_engine_provenance=True)

    # Caller-constructed receipt forgery must be rejected
    with pytest.raises(ValidationError, match="CALLER_CANNOT_SELF_ASSERT_AUTHORITATIVE_RECEIPT"):
        AnalyticsResultEnvelope(
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-KW-01",
            period_start=start,
            period_end=end,
            as_of=as_of,
            metric_id="KPI-W11",
            metric_version="1.0.0",
            quantity_kind=QuantityKind.CURRENCY,
            unit="CUR",
            currency="CUR",
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.AVAILABLE,
            scientific_qualification=ScientificQualification.QUALIFIED,
            financial_authority=FinancialAuthorityStatus.APPROVED,
            value=Decimal("1840.00"),
            coverage=CoverageSupport(expected_count=10, observed_count=10, missing_count=0),
            source_provenance=("caller:forged",),
            calculation_policy="net_cash_waste_v1",
            authoritative_receipt=True,
            receipt_issuer="taqamind.analytics.internal_engine",
        )

    # Mismatched supplied content_sha256 rejected on construction
    with pytest.raises(ValidationError, match="CONTENT_DIGEST_MISMATCH"):
        AnalyticsResultEnvelope(
            factory_id=fid,
            sector=SectorId.IRON_MANUFACTURING,
            process="eaf_meltshop",
            measurement_grain="heat",
            population_id="POP-EAF-01",
            period_start=start,
            period_end=end,
            as_of=as_of,
            metric_id="W01",
            metric_version="1.0.0",
            quantity_kind=QuantityKind.MASS,
            unit="kg",
            currency=None,
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.AVAILABLE,
            scientific_qualification=ScientificQualification.QUALIFIED,
            financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
            value=Decimal("250.5"),
            coverage=CoverageSupport(expected_count=5, observed_count=5, missing_count=0),
            source_provenance=("scale:01",),
            calculation_policy="sum_v1",
            content_sha256="0" * 64,
        )


@pytest.mark.parametrize(
    ("origin", "qual", "fin_auth", "avail", "val", "err_match"),
    [
        (
            ValueOrigin.PREDICTED,
            ScientificQualification.QUALIFIED,
            FinancialAuthorityStatus.NOT_APPLICABLE,
            ResultAvailability.AVAILABLE,
            Decimal("10"),
            "PREDICTED_CANNOT_CLAIM_MEASURED_QUALIFICATION",
        ),
        (
            ValueOrigin.DESCRIPTIVE_PROXY,
            ScientificQualification.QUALIFIED,
            FinancialAuthorityStatus.NOT_APPLICABLE,
            ResultAvailability.AVAILABLE,
            Decimal("10"),
            "DESCRIPTIVE_PROXY_CANNOT_BE_SCIENTIFICALLY_QUALIFIED",
        ),
        (
            ValueOrigin.SCENARIO,
            ScientificQualification.SYNTHETIC_REFERENCE,
            FinancialAuthorityStatus.APPROVED,
            ResultAvailability.AVAILABLE,
            Decimal("10"),
            "SCENARIO_CANNOT_CLAIM_QUALIFIED_OR_APPROVED_ACTUAL",
        ),
        (
            ValueOrigin.MEASURED,
            ScientificQualification.COLLECTION_ONLY,
            FinancialAuthorityStatus.NOT_APPLICABLE,
            ResultAvailability.COLLECTION_ONLY,
            Decimal("0"),
            "NUMERIC_VALUE_MUST_BE_NONE_FOR_AVAILABILITY",
        ),
        (
            ValueOrigin.MEASURED,
            ScientificQualification.QUALIFIED,
            FinancialAuthorityStatus.NOT_APPLICABLE,
            ResultAvailability.UNDEFINED,
            Decimal("0"),
            "NUMERIC_VALUE_MUST_BE_NONE_FOR_AVAILABILITY",
        ),
        (
            ValueOrigin.MEASURED,
            ScientificQualification.QUALIFIED,
            FinancialAuthorityStatus.NOT_APPLICABLE,
            ResultAvailability.UNAVAILABLE,
            Decimal("0"),
            "NUMERIC_VALUE_MUST_BE_NONE_FOR_AVAILABILITY",
        ),
    ],
)
def test_origin_qualification_and_missing_never_zero_invariants(
    origin: ValueOrigin,
    qual: ScientificQualification,
    fin_auth: FinancialAuthorityStatus,
    avail: ResultAvailability,
    val: Decimal,
    err_match: str,
) -> None:
    start, end, as_of = _sample_window()
    with pytest.raises(ValidationError, match=err_match):
        AnalyticsResultEnvelope(
            factory_id=uuid4(),
            sector=SectorId.TEXTILE,
            process="weaving",
            measurement_grain="beam_batch",
            population_id="POP-01",
            period_start=start,
            period_end=end,
            as_of=as_of,
            metric_id="KPI-W01",
            metric_version="1.0.0",
            quantity_kind=QuantityKind.MASS,
            unit="kg",
            currency=None,
            value_origin=origin,
            availability=avail,
            scientific_qualification=qual,
            financial_authority=fin_auth,
            value=val,
            coverage=CoverageSupport(expected_count=5, observed_count=5, missing_count=0),
            source_provenance=("obs:01",),
            calculation_policy="test_policy",
        )


def test_decimal_authority_ambient_context_immunity_and_currency_scales() -> None:
    # Deliberately sabotage caller Decimal context (2-digit precision + ROUND_FLOOR)
    with localcontext() as caller_ctx:
        caller_ctx.prec = 2
        caller_ctx.rounding = ROUND_FLOOR
        # 1.235 must still quantize to 1.24 under ROUND_HALF_UP for CUR (2dp),
        # 1.2345 must quantize to 1.235 for KWD (3dp), and 123.6 -> 124 for JPY (0dp).
        cur_q = quantize_currency_amount(Decimal("1.235"), "CUR")
        kwd_q = quantize_currency_amount(Decimal("1.2345"), "KWD")
        jpy_q = quantize_currency_amount(Decimal("123.5"), "JPY")
        neg_zero = quantize_currency_amount(Decimal("-0.000"), "CUR")

    assert cur_q == Decimal("1.24")
    assert kwd_q == Decimal("1.235")
    assert jpy_q == Decimal("124")
    assert neg_zero == Decimal("0.00")
    assert not neg_zero.is_signed()
    assert get_currency_scale("KWD") == 3
    assert get_currency_scale("JPY") == 0
    assert canonical_decimal_str(Decimal("-0.00")) == "0"
    assert canonical_decimal_str(Decimal("1840.00")) == "1840"
    assert format_noncurrency_display(Decimal("0.0000123")) == "1.2300e-5"


@pytest.mark.parametrize(
    "bad_val",
    [
        True,
        False,
        1.25,  # raw binary float rejected for financial parse
        float("nan"),
        float("inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        "",
        "not_a_number",
        Decimal("1e25"),  # magnitude limit exceeded
        Decimal("1e-37"),  # exponent limit exceeded
    ],
)
def test_parse_financial_decimal_rejects_invalid_inputs(bad_val: object) -> None:
    with pytest.raises(ValueError):
        parse_financial_decimal(bad_val)


@pytest.mark.parametrize("bad_phys", [True, False, "12", float("nan"), float("-inf")])
def test_physical_float_rejects_nonfinite_and_bool(bad_phys: object) -> None:
    with pytest.raises(ValueError):
        validate_physical_float(bad_phys)
    assert normalize_decimal_zero(Decimal("-0.0")) == Decimal(0)
    assert admit_physical_to_decimal(12.5) == Decimal("12.5")


@pytest.mark.parametrize("bad_curr", ["", "US", "usd", "123", "ZZZ"])
def test_currency_validation_rejects_invalid_or_unsupported(bad_curr: str) -> None:
    with pytest.raises(ValueError):
        validate_currency_code(bad_curr)


def test_naive_timestamp_and_inverted_period_rejected() -> None:
    naive = datetime(2026, 11, 1, 0, 0)
    start, end, as_of = _sample_window()
    with pytest.raises(ValidationError, match="TIMESTAMP_MUST_BE_TIMEZONE_AWARE"):
        AnalyticsResultEnvelope(
            factory_id=uuid4(),
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            measurement_grain="batch",
            population_id="POP-1",
            period_start=naive,
            period_end=end,
            as_of=as_of,
            metric_id="MET-BAK-01",
            metric_version="1.0",
            quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            unit="ratio",
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.UNAVAILABLE,
            scientific_qualification=ScientificQualification.UNCONFIRMED,
            financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
            value=None,
            coverage=CoverageSupport(expected_count=1, observed_count=0, missing_count=1),
            source_provenance=("batch:1",),
            calculation_policy="dry_solids_v1",
        )
    with pytest.raises(ValidationError, match="INVALID_PERIOD_RANGE"):
        AnalyticsResultEnvelope(
            factory_id=uuid4(),
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            measurement_grain="batch",
            population_id="POP-1",
            period_start=end + timedelta(hours=1),
            period_end=end,
            as_of=as_of,
            metric_id="MET-BAK-01",
            metric_version="1.0",
            quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            unit="ratio",
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.UNAVAILABLE,
            scientific_qualification=ScientificQualification.UNCONFIRMED,
            financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
            value=None,
            coverage=CoverageSupport(expected_count=1, observed_count=0, missing_count=1),
            source_provenance=("batch:1",),
            calculation_policy="dry_solids_v1",
        )


@pytest.mark.parametrize(
    "ctx_kwargs",
    [
        {"prec": 1, "rounding": ROUND_FLOOR, "Emin": -1, "Emax": 1, "clamp": 1, "traps": []},
        {"prec": 3, "rounding": ROUND_CEILING, "Emin": -2, "Emax": 2, "clamp": 1, "traps": []},
        {
            "prec": 6,
            "rounding": ROUND_DOWN,
            "Emin": -10,
            "Emax": 10,
            "traps": [Rounded, Inexact, Overflow],
        },
        {"prec": 34, "rounding": ROUND_HALF_UP, "Emin": -999, "Emax": 999, "clamp": 0},
    ],
)
def test_f01_context_independent_decimal_serialization_magnitude_and_digest(
    ctx_kwargs: dict[str, object],
) -> None:
    start, end, as_of = _sample_window()
    fid = uuid4()

    with localcontext(Context(prec=34, rounding=ROUND_HALF_UP)):
        ref_env = issue_authoritative_result(
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-F01",
            period_start=start,
            period_end=end,
            as_of=as_of,
            metric_id="KPI-W11",
            metric_version="1.0.0",
            quantity_kind=QuantityKind.CURRENCY,
            unit="CUR",
            currency="CUR",
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.AVAILABLE,
            scientific_qualification=ScientificQualification.QUALIFIED,
            financial_authority=FinancialAuthorityStatus.APPROVED,
            value=Decimal("1234.5678"),
            coverage=CoverageSupport(expected_count=3, observed_count=3, missing_count=0),
            source_provenance=("src:1",),
            calculation_policy="exact_ctx_test",
        )

    with localcontext(Context(**ctx_kwargs)):  # type: ignore[arg-type]
        assert canonical_decimal_str(Decimal("1234.5678")) == "1234.5678"
        assert canonical_decimal_str(Decimal("1000000000000000000000000")) == (
            "1000000000000000000000000"
        )
        # Adjacent over-limit magnitude must NEVER bypass through rounding even at prec=1 or prec=3
        with pytest.raises(ValueError, match="FINANCIAL_MAGNITUDE_OUT_OF_BOUNDS"):
            parse_financial_decimal(Decimal("1000000000000000000000001"))

        assert quantize_currency_amount(Decimal("1.235"), "CUR") == Decimal("1.24")
        alt_env = issue_authoritative_result(
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-F01",
            period_start=start,
            period_end=end,
            as_of=as_of,
            metric_id="KPI-W11",
            metric_version="1.0.0",
            quantity_kind=QuantityKind.CURRENCY,
            unit="CUR",
            currency="CUR",
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.AVAILABLE,
            scientific_qualification=ScientificQualification.QUALIFIED,
            financial_authority=FinancialAuthorityStatus.APPROVED,
            value=Decimal("1234.5678"),
            coverage=CoverageSupport(expected_count=3, observed_count=3, missing_count=0),
            source_provenance=("src:1",),
            calculation_policy="exact_ctx_test",
        )
        assert alt_env.content_sha256 == ref_env.content_sha256
