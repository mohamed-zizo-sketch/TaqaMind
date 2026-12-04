"""Permanent public contract and scoped Waste workflow regressions."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal, localcontext
from importlib import import_module, util
from uuid import UUID

import pytest
from pydantic import ValidationError

from taqamind.analytics.financial import PriceBasisKind
from taqamind.core.interfaces import ModelScope

SCOPE = ModelScope(
    factory_id=UUID(int=1),
    domain="food_beverage",
    process="bakery",
    task_id="pre_production_waste_kg",
)


def test_request_identity_is_canonical_and_immutable():
    assert util.find_spec("taqamind.integration") is not None
    api = import_module("taqamind.integration")
    raw = dict(
        request_id=UUID(int=2),
        scope=SCOPE,
        prediction_id=UUID(int=3),
        contract_version="1.0.0",
        accounting_scope="estimates",
        material_code="waste",
        price_kind=PriceBasisKind.MATERIAL_UNIT,
        as_of=datetime(2026, 1, 1, tzinfo=UTC),
    )
    first = api.WasteValuationRequest(**raw)
    offset = timezone(timedelta(hours=2))
    second = api.WasteValuationRequest(**(raw | {"as_of": raw["as_of"].astimezone(offset)}))
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.rounding = ROUND_DOWN
        assert second.request_sha256 == first.request_sha256
    assert (
        first.model_copy(update={"material_code": "other"}).request_sha256 != first.request_sha256
    )
    with pytest.raises(ValidationError):
        first.material_code = "forbidden"
    with pytest.raises(ValidationError):
        api.WasteValuationRequest(**raw, prediction_batch={"irrelevant": True})
    with pytest.raises(ValidationError):
        api.WasteValuationRequest(**(raw | {"as_of": datetime(2026, 1, 1)}))


def test_disposition_basis_exacts_decimal_authority():
    api = import_module("taqamind.integration") if util.find_spec("taqamind.integration") else None
    assert api is not None
    basis = api.ApprovedDisposition(policy_ref="released-policy", eligible_fraction=Decimal("0.40"))
    assert basis.eligible_fraction == Decimal("0.4")
    with pytest.raises(ValidationError):
        api.ApprovedDisposition(policy_ref="released-policy", eligible_fraction=1.1)
    with pytest.raises(ValidationError):
        api.ApprovedDisposition(policy_ref="released-policy", eligible_fraction="NaN")
