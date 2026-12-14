"""Deterministic quantities and hypothetical EGP costs, using real CEI/HiGHS and BA."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4
import pytest
from taqamind.backend.bakery_decision import Inputs, Options, solve


def sample(**overrides):
    values = dict(
        material="5",
        current="10",
        alternative="6",
        capacity="40",
        residual="80",
        expense="20",
        action="weigh",
        hypothetical=True,
    )
    return Inputs(
        reference=uuid4(),
        factory=uuid4(),
        actor=uuid4(),
        prediction=uuid4(),
        issued=datetime.now(UTC),
        kg="93.327706",
        output="2590",
        options=Options(**(values | overrides)),
    )


@pytest.mark.parametrize(
    ("overrides", "saving", "alternative"),
    [
        ({}, "339.92", "40"),
        ({"expense": "1000"}, "-640.08", "40"),
        ({"residual": "93.327706"}, "140.00", "40"),
        ({"residual": "80.55", "alternative": "6.33"}, "318.47", "40"),
        ({"alternative": "12"}, "179.92", "0"),
        ({"alternative": "0"}, "579.92", "40"),
        ({"capacity": "40.55", "alternative": "6.46", "residual": "93.327706"}, "123.55", "40.55"),
        (
            {"capacity": "100.001", "alternative": "5.5", "residual": "33.12345"},
            "1032.12",
            "33.12345",
        ),
    ],
)
def test_verified_allocation(overrides, saving, alternative):
    x = sample(**overrides)
    result = solve(x)
    assert result.prediction == x.prediction and result.status == "review_only"
    assert result.saving == Decimal(saving)
    assert result.alternative_kg == Decimal(alternative)
    assert result.normal_kg + result.alternative_kg == Decimal(x.options.residual)
    assert result.baseline == Decimal("1399.92")
    assert all(len(i) == 64 for i in (result.comparison, result.dependency))


@pytest.mark.parametrize(
    "overrides",
    [
        {"capacity": "-1"},
        {"material": "1e5"},
        {"residual": "NaN"},
        {"action": "activate"},
        {"hypothetical": False},
        {"expense": "0.1234567"},
        {"amount": "123"},
    ],
)
def test_rejected_input(overrides):
    with pytest.raises(ValueError):
        sample(**overrides)
