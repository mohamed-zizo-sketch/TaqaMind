"""Regression coverage for accepted Food Waste measurement and candidate semantics."""

import pandas as pd
import pytest

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import AcceptancePolicy, ModelFamily
from taqamind.core.interfaces.training_registry import calculate_training_configuration_fingerprint
from taqamind.core.mapping.unit_conversion import (
    InvalidConversionValueError,
    UnitConverter,
    UnknownUnitError,
)
from taqamind.domains.food_beverage.pipeline import default_training_configuration
from taqamind.domains.food_beverage.processes.bakery import build_bakery_dataset_contract
from taqamind.domains.food_beverage.processes.beverage import build_beverage_dataset_contract
from taqamind.domains.food_beverage.processes.dairy import build_dairy_dataset_contract
from tests.domains.food_beverage.conftest import (
    FACTORY_A,
    make_synthetic_bakery_dataframe,
    make_synthetic_target_confirmation,
)


def test_food_converter_preserves_missing_value_positions_and_source_data() -> None:
    index = pd.Index([10, 20, 30, 40, 50, 60], name="row_id")
    raw = pd.Series(["1500.0", 2000, None, float("nan"), "NA", "  "], index=index, name="mass")
    result = UnitConverter(food_measurements=True).convert_series(
        raw, source_unit="g", canonical_unit="kg"
    )
    assert list(result.index) == list(index)
    assert list(result.iloc[:2]) == pytest.approx([1.5, 2.0])
    assert result.iloc[2:].isna().all()
    assert raw.iloc[0] == "1500.0"


def test_food_unit_approval_matches_the_trimmed_csv_header(tmp_pipeline, tmp_path) -> None:
    source = make_synthetic_bakery_dataframe(n_rows=10, include_target=True)
    expected = source["planned_batch_quantity_kg"].iloc[0]
    source["planned_batch_quantity_kg"] *= 1000
    source = source.rename(columns={"planned_batch_quantity_kg": "  planned_qty_kg  "})
    path = tmp_path / "spaced-header.csv"
    source.to_csv(path, index=False)

    prepared = tmp_pipeline.prepare_dataset(
        csv_path=path,
        factory_id=FACTORY_A,
        process_id="bakery",
        purpose=DatasetPurpose.TRAINING,
        target_confirmation=make_synthetic_target_confirmation(),
        explicit_source_units={"planned_qty_kg": "g"},
    )
    with tmp_pipeline.dataset_storage.open_verified(
        factory_id=FACTORY_A, reference=prepared.engineered_artifact.reference
    ) as stream:
        actual = pd.read_csv(stream)["planned_batch_quantity_kg"].iloc[0]
    assert actual == pytest.approx(expected)


@pytest.mark.parametrize(
    "bad_measurement",
    [
        [True, False],
        [100.0, True],
        ["100.0", "not_a_number"],
        [100.0, float("inf")],
        [100.0, float("-inf")],
        [10**400],
    ],
)
def test_food_converter_rejects_invalid_numeric_values(bad_measurement) -> None:
    with pytest.raises(InvalidConversionValueError):
        UnitConverter(food_measurements=True).convert_series(
            pd.Series(bad_measurement, dtype=object), source_unit="g", canonical_unit="kg"
        )


def test_food_converter_rejects_scale_overflow_and_unknown_units() -> None:
    converter = UnitConverter(food_measurements=True)
    with pytest.raises(InvalidConversionValueError, match="non-finite"):
        converter.convert_series(pd.Series([1e308]), source_unit="ton", canonical_unit="kg")
    with pytest.raises(UnknownUnitError):
        converter.resolve(source_unit="unknown-mass-unit", canonical_unit="kg")


def test_historical_rate_waste_v1_contracts_and_numerical_semantics() -> None:
    """Contract-based Waste V1 HistoricalRate numerical checks across Bakery, Dairy, Beverage."""
    v1_families = {c.family for c in default_training_configuration().candidates}
    assert v1_families == {
        ModelFamily.DUMMY_REGRESSOR,
        ModelFamily.RIDGE,
        ModelFamily.RANDOM_FOREST,
        ModelFamily.HIST_GRADIENT_BOOSTING,
    }
    config = default_training_configuration()
    assert [(c.family, {p.name: p.value for p in c.parameters}) for c in config.candidates] == [
        (ModelFamily.DUMMY_REGRESSOR, {"strategy": "median"}),
        (ModelFamily.RIDGE, {"alpha": 1.0}),
        (ModelFamily.RANDOM_FOREST, {"n_estimators": 60, "max_depth": 6}),
        (
            ModelFamily.HIST_GRADIENT_BOOSTING,
            {"max_iter": 60, "max_depth": 5, "learning_rate": 0.08},
        ),
    ]
    policy = AcceptancePolicy(minimum_improvement_pct=1.0, justification="Synthetic policy")
    assert calculate_training_configuration_fingerprint(
        config, policy
    ) == calculate_training_configuration_fingerprint(default_training_configuration(), policy)
    assert calculate_training_configuration_fingerprint(
        config, policy
    ) != calculate_training_configuration_fingerprint(default_training_configuration(9), policy)

    conf = make_synthetic_target_confirmation()
    for builder, denom_col, target_col, unit in (
        (build_bakery_dataset_contract, "planned_batch_quantity_kg", "waste_quantity_kg", "kg"),
        (build_dairy_dataset_contract, "planned_batch_quantity_kg", "waste_quantity_kg", "kg"),
        (build_beverage_dataset_contract, "planned_batch_volume_l", "waste_quantity_l", "L"),
    ):
        contract = builder(confirmation=conf)
        assert contract.target.feature.name == target_col
        assert contract.target.feature.unit == unit
        assert contract.target.derived_rate is not None
        assert contract.target.derived_rate.denominator == denom_col
        denom_feat = contract.column_map[denom_col]
        assert denom_feat.unit == unit
        assert denom_feat.required is True
        assert denom_feat.nullable is False
        assert (
            denom_feat.constraints is not None
            and denom_feat.constraints.minimum == 0.0
            and denom_feat.constraints.minimum_inclusive is False
        )
