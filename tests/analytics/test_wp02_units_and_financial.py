"""Unit conversion, currency/effective-date FX & price, and inventory valuation tests."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics import (
    AnalyticsUnitAuthority,
    CurrencyAmount,
    DensitySpec,
    EffectivePriceBook,
    EffectivePriceSpec,
    FabricConversionSpec,
    FXRateBook,
    FXRateSpec,
    InventoryCostLayer,
    InventoryValuationEngine,
    PriceBasisKind,
    ResultAvailability,
    ValuationMethod,
    compute_standard_cost_variances,
    sum_currency_amounts,
    value_physical_quantity,
)
from taqamind.core.mapping.unit_conversion import IncompatibleUnitError


def test_unit_authority_compatibility_and_domain_guards() -> None:
    auth_base = AnalyticsUnitAuthority(profile="baseline")
    # Mass conversion
    conv = auth_base.convert(Decimal("2.5"), source_unit="t", target_unit="kg")
    assert conv.converted_value == Decimal("2500")

    # Never add/convert kg and L without explicit density
    with pytest.raises(IncompatibleUnitError):
        auth_base.convert(Decimal("100"), source_unit="L", target_unit="kg")

    density_milk = DensitySpec(density_kg_per_l=Decimal("1.03"), source_authority="QA-DAIRY-LAB")
    dairy_mass = auth_base.convert(
        Decimal("100"), source_unit="L", target_unit="kg", density=density_milk
    )
    assert dairy_mass.converted_value == Decimal("103.00")

    # Never convert Textile length to mass without confirmed state, width and GSM
    auth_tx = AnalyticsUnitAuthority(profile="textile")
    with pytest.raises(IncompatibleUnitError):
        auth_tx.convert(Decimal("100"), source_unit="m", target_unit="kg")

    fabric = FabricConversionSpec(
        fabric_state="grey",
        width_m=Decimal("1.5"),
        gsm_g_per_m2=Decimal("200"),
        approval_ref="FORM-TX-GSM-01",
    )
    # 100 m * 1.5 m * 200 g/m2 = 30,000 g = 30 kg
    tx_mass = auth_tx.convert(Decimal("100"), source_unit="m", target_unit="kg", fabric_spec=fabric)
    assert tx_mass.converted_value == Decimal("30")

    # Never confuse electrical energy kWh with thermal energy MJ or infer power kW
    with pytest.raises(IncompatibleUnitError):
        auth_base.convert(Decimal("100"), source_unit="kWh", target_unit="MJ")
    with pytest.raises(IncompatibleUnitError):
        auth_base.convert(Decimal("100"), source_unit="kWh", target_unit="kW")
    assert auth_base.convert(
        Decimal("2.5"), source_unit="GJ", target_unit="MJ"
    ).converted_value == Decimal("2500")


def test_currency_fx_and_effective_price_books() -> None:
    # Mixed currency sum fails closed
    with pytest.raises(ValueError, match="MIXED_CURRENCY_AGGREGATION_FORBIDDEN"):
        sum_currency_amounts(
            [
                CurrencyAmount(amount=Decimal("100"), currency="USD"),
                CurrencyAmount(amount=Decimal("200"), currency="EGP"),
            ]
        )

    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)

    # Overlapping FX windows rejected
    with pytest.raises(ValueError, match="AMBIGUOUS_OVERLAPPING_FX_WINDOW"):
        FXRateBook(
            [
                FXRateSpec(
                    fx_id="FX-1",
                    base_currency="USD",
                    quote_currency="EGP",
                    rate=Decimal("49.5"),
                    effective_start=t0,
                    effective_end=t2,
                    source_identity="CBE",
                    approval_ref="APP-1",
                    policy_version="v1",
                ),
                FXRateSpec(
                    fx_id="FX-2",
                    base_currency="USD",
                    quote_currency="EGP",
                    rate=Decimal("50.0"),
                    effective_start=t1,
                    effective_end=t2,
                    source_identity="CBE",
                    approval_ref="APP-2",
                    policy_version="v1",
                ),
            ]
        )

    book = FXRateBook(
        [
            FXRateSpec(
                fx_id="FX-JAN",
                base_currency="USD",
                quote_currency="EGP",
                rate=Decimal("48.50"),
                effective_start=t0,
                effective_end=t1,
                source_identity="CBE",
                approval_ref="APP-1",
                policy_version="v1",
            )
        ]
    )
    ok_res = book.convert(
        CurrencyAmount(amount=Decimal("10"), currency="USD"),
        target_currency="EGP",
        at=datetime(2026, 1, 15, tzinfo=UTC),
    )
    assert ok_res.availability == ResultAvailability.AVAILABLE
    assert ok_res.converted is not None
    assert ok_res.converted.amount == Decimal("485.00")

    # Inverted rate rejected transparently
    inv_res = book.convert(
        CurrencyAmount(amount=Decimal("485"), currency="EGP"),
        target_currency="USD",
        at=datetime(2026, 1, 15, tzinfo=UTC),
    )
    assert inv_res.availability == ResultAvailability.UNAVAILABLE
    assert inv_res.reason_code == "FX_ORIENTATION_MISMATCH_INVERSE_ONLY"

    # Out-of-window date returns UNAVAILABLE (no nearest-rate fallback!)
    miss_res = book.convert(
        CurrencyAmount(amount=Decimal("10"), currency="USD"),
        target_currency="EGP",
        at=datetime(2026, 2, 15, tzinfo=UTC),
    )
    assert miss_res.availability == ResultAvailability.UNAVAILABLE
    assert miss_res.converted is None

    # Effective price resolution preserves historical price across changes & aligns t -> kg
    fid = uuid4()
    pbook = EffectivePriceBook(
        [
            EffectivePriceSpec(
                price_id="PR-JAN",
                factory_id=fid,
                accounting_scope="MILL-A",
                material_or_scrap_code="YARN-30",
                price_kind=PriceBasisKind.MATERIAL_UNIT,
                unit_price=Decimal("120"),
                currency="CUR",
                denominator_unit="kg",
                effective_start=t0,
                effective_end=t1,
                source_identity="ERP-PO",
                approval_ref="CTRL-1",
                policy_version="v1",
            ),
            EffectivePriceSpec(
                price_id="PR-FEB",
                factory_id=fid,
                accounting_scope="MILL-A",
                material_or_scrap_code="YARN-30",
                price_kind=PriceBasisKind.MATERIAL_UNIT,
                unit_price=Decimal("135"),
                currency="CUR",
                denominator_unit="kg",
                effective_start=t1,
                effective_end=t2,
                source_identity="ERP-PO",
                approval_ref="CTRL-2",
                policy_version="v1",
            ),
        ]
    )
    jan_p = pbook.resolve(
        factory_id=fid,
        accounting_scope="MILL-A",
        material_or_scrap_code="YARN-30",
        price_kind=PriceBasisKind.MATERIAL_UNIT,
        at=datetime(2026, 1, 20, tzinfo=UTC),
    )
    assert jan_p.spec is not None and jan_p.spec.unit_price == Decimal("120")
    valued = value_physical_quantity(
        quantity=Decimal("0.015"), quantity_unit="t", price_spec=jan_p.spec
    )
    assert valued.amount == Decimal("1800.0")  # 15 kg * 120 CUR/kg

    missing_p = pbook.resolve(
        factory_id=fid,
        accounting_scope="MILL-A",
        material_or_scrap_code="YARN-30",
        price_kind=PriceBasisKind.MATERIAL_UNIT,
        at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    assert missing_p.availability == ResultAvailability.UNAVAILABLE
    assert missing_p.spec is None


def test_inventory_valuation_fifo_wavg_conventions_and_standard_variances() -> None:
    fid = uuid4()
    engine = InventoryValuationEngine()
    t_l1 = datetime(2026, 1, 5, tzinfo=UTC)
    t_l2 = datetime(2026, 1, 10, tzinfo=UTC)
    t_issue = datetime(2026, 1, 12, tzinfo=UTC)
    t_post_issue = datetime(2026, 1, 25, tzinfo=UTC)

    # Accepted SCEN-03 textile reference alignment:
    # Layer 1 (acquired earlier): 15 kg @ 120 CUR/kg = 1800
    # Layer 2 (acquired before issue): 15 kg @ 110 CUR/kg = 1650
    # FIFO 15 kg issue -> 15 * 120 = 1800 CUR
    # Moving Weighted Avg -> (1800 + 1650)/30 = 115 CUR/kg -> 15 * 115 = 1725 CUR (delta = 75 CUR!)
    # Layer 3 (acquired AFTER issue): 30 kg @ 95 CUR/kg -> included ONLY in Periodic Pool WAvg!
    layers = [
        InventoryCostLayer(
            layer_id="L1",
            factory_id=fid,
            material_code="COTTON-30",
            quantity=Decimal("15"),
            unit="kg",
            unit_cost=Decimal("120"),
            currency="CUR",
            acquired_at=t_l1,
            source_identity="GRN-01",
        ),
        InventoryCostLayer(
            layer_id="L2",
            factory_id=fid,
            material_code="COTTON-30",
            quantity=Decimal("15"),
            unit="kg",
            unit_cost=Decimal("110"),
            currency="CUR",
            acquired_at=t_l2,
            source_identity="GRN-02",
        ),
        InventoryCostLayer(
            layer_id="L3-POST",
            factory_id=fid,
            material_code="COTTON-30",
            quantity=Decimal("30"),
            unit="kg",
            unit_cost=Decimal("95"),
            currency="CUR",
            acquired_at=t_post_issue,
            source_identity="GRN-03",
        ),
    ]

    fifo_res = engine.valuate_issue(
        factory_id=fid,
        material_code="COTTON-30",
        layers=layers,
        issue_quantity=Decimal("15"),
        issue_unit="kg",
        method=ValuationMethod.FIFO,
        consumption_event_id="ISS-01",
        issued_at=t_issue,
    )
    mov_res = engine.valuate_issue(
        factory_id=fid,
        material_code="COTTON-30",
        layers=layers,
        issue_quantity=Decimal("15"),
        issue_unit="kg",
        method=ValuationMethod.WEIGHTED_AVG_MOVING,
        consumption_event_id="ISS-01",
        issued_at=t_issue,
    )
    per_res = engine.valuate_issue(
        factory_id=fid,
        material_code="COTTON-30",
        layers=layers,
        issue_quantity=Decimal("15"),
        issue_unit="kg",
        method=ValuationMethod.WEIGHTED_AVG_PERIODIC,
        consumption_event_id="ISS-01",
        issued_at=t_issue,
    )
    assert fifo_res.total_cost.amount == Decimal("1800")
    assert mov_res.total_cost.amount == Decimal("1725")
    assert fifo_res.total_cost.amount - mov_res.total_cost.amount == Decimal("75")
    # Periodic includes L3-POST (1800+1650+2850)/60 = 105 CUR/kg -> 15 * 105 = 1575 CUR
    assert per_res.effective_unit_cost == Decimal("105")
    assert per_res.total_cost.amount == Decimal("1575")
    assert fifo_res.remaining_quantity == Decimal("45")

    # Standard cost & price/quantity variance
    std_res = engine.valuate_issue(
        factory_id=fid,
        material_code="COTTON-30",
        layers=layers,
        issue_quantity=Decimal("15"),
        issue_unit="kg",
        method=ValuationMethod.STANDARD,
        consumption_event_id="ISS-STD",
        issued_at=t_issue,
        standard_unit_cost=Decimal("100"),
    )
    assert std_res.total_cost.amount == Decimal("1500")

    # Price variance = (120 - 100)*15 = 300; Qty variance = (15 - 12)*100 = 300; Total = 600
    var = compute_standard_cost_variances(
        actual_quantity=Decimal("15"),
        standard_quantity=Decimal("12"),
        actual_unit_price=Decimal("120"),
        standard_unit_price=Decimal("100"),
        currency="CUR",
    )
    assert var.price_variance.amount == Decimal("300")
    assert var.quantity_variance.amount == Decimal("300")
    assert var.total_variance.amount == Decimal("600")

    # Duplicate layer ID & insufficient stock rejected
    with pytest.raises(ValueError, match="DUPLICATE_INVENTORY_LAYER_ID"):
        engine.valuate_issue(
            factory_id=fid,
            material_code="COTTON-30",
            layers=[layers[0], layers[0]],
            issue_quantity=Decimal("5"),
            issue_unit="kg",
            method=ValuationMethod.FIFO,
            consumption_event_id="ERR-1",
            issued_at=t_issue,
        )
    with pytest.raises(ValueError, match="INSUFFICIENT_INVENTORY_STOCK"):
        engine.valuate_issue(
            factory_id=fid,
            material_code="COTTON-30",
            layers=layers,
            issue_quantity=Decimal("100"),
            issue_unit="kg",
            method=ValuationMethod.FIFO,
            consumption_event_id="ERR-2",
            issued_at=t_issue,
        )


def test_section8_model_copy_bypasses_fail_closed_across_all_boundaries() -> None:
    fid = uuid4()
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    t1 = datetime(2026, 2, 1, tzinfo=UTC)

    bad_amt = CurrencyAmount(amount=Decimal("10"), currency="CUR").model_copy(
        update={"currency": "ZZZ", "amount": Decimal("NaN")}
    )
    with pytest.raises(ValidationError):
        sum_currency_amounts([bad_amt])
    with pytest.raises(ValidationError):
        bad_amt.quantized()

    bad_density = DensitySpec(density_kg_per_l=Decimal("1.0"), source_authority="QA").model_copy(
        update={"density_kg_per_l": Decimal("-1")}
    )
    with pytest.raises(ValidationError):
        AnalyticsUnitAuthority().convert(
            Decimal("10"), source_unit="L", target_unit="kg", density=bad_density
        )

    bad_fabric = FabricConversionSpec(
        fabric_state="grey", width_m=Decimal("1.5"), gsm_g_per_m2=Decimal("200"), approval_ref="R"
    ).model_copy(update={"gsm_g_per_m2": Decimal("0")})
    with pytest.raises(ValidationError):
        AnalyticsUnitAuthority(profile="textile").convert(
            Decimal("10"), source_unit="m", target_unit="kg", fabric_spec=bad_fabric
        )

    bad_fx = FXRateSpec(
        fx_id="FX1",
        base_currency="USD",
        quote_currency="CUR",
        rate=Decimal("10"),
        effective_start=t0,
        effective_end=t1,
        source_identity="CBE",
        approval_ref="A",
        policy_version="v1",
    ).model_copy(update={"rate": Decimal("-5")})
    with pytest.raises(ValidationError):
        FXRateBook([bad_fx])

    bad_price = EffectivePriceSpec(
        price_id="P1",
        factory_id=fid,
        accounting_scope="S",
        material_or_scrap_code="M",
        price_kind=PriceBasisKind.MATERIAL_UNIT,
        unit_price=Decimal("10"),
        currency="CUR",
        denominator_unit="kg",
        effective_start=t0,
        effective_end=t1,
        source_identity="ERP",
        approval_ref="A",
        policy_version="v1",
    ).model_copy(update={"unit_price": Decimal("-1")})
    with pytest.raises(ValidationError):
        EffectivePriceBook([bad_price])
    with pytest.raises(ValidationError):
        value_physical_quantity(quantity=Decimal("1"), quantity_unit="kg", price_spec=bad_price)

    bad_layer = InventoryCostLayer(
        layer_id="L1",
        factory_id=fid,
        material_code="M",
        quantity=Decimal("10"),
        unit="kg",
        unit_cost=Decimal("5"),
        currency="CUR",
        acquired_at=t0,
        source_identity="GRN",
    ).model_copy(update={"quantity": Decimal("0")})
    with pytest.raises(ValidationError):
        InventoryValuationEngine().valuate_issue(
            factory_id=fid,
            material_code="M",
            layers=[bad_layer],
            issue_quantity=Decimal("1"),
            issue_unit="kg",
            method=ValuationMethod.FIFO,
            consumption_event_id="E1",
            issued_at=t1,
        )
