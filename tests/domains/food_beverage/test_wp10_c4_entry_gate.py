"""Exercise the C4 residual gates using ordinary Food preparation."""

import pandas as pd
import pytest

from taqamind.core.contracts import DatasetPurpose, PlatformModule
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from tests.domains.food_beverage.conftest import (
    FACTORY_A,
    make_synthetic_bakery_dataframe,
    make_synthetic_target_confirmation,
)


def make_pipeline(tmp_path):
    return FoodBeveragePipeline(FoodBeverageStorageConfig(root_dir=tmp_path / "s"))


@pytest.mark.parametrize(
    "variant",
    [
        "canonical",
        "convertible",
        "ambiguous",
        "incompatible",
        "duplicate_header",
        "duplicate_approval",
    ],
)
def test_source_unit_approval(tmp_path, variant):
    pipe = make_pipeline(tmp_path)
    df = make_synthetic_bakery_dataframe(n_rows=10, include_target=True)
    canonical = "planned_batch_quantity_kg"
    alias = "planned_qty_kg"
    expected = df[canonical].iloc[0]
    explicit = None
    if variant != "canonical":
        df = df.rename(columns={canonical: "  " + alias + "  "})
    if variant == "convertible":
        df["  " + alias + "  "] *= 1000
        explicit = {alias: "g"}
    elif variant == "incompatible":
        explicit = {alias: "L"}
    elif variant == "duplicate_header":
        df[alias] = df["  " + alias + "  "]
    elif variant == "duplicate_approval":
        explicit = {alias: "g", "  " + alias: "kg"}
    path = tmp_path / "source.csv"
    df.to_csv(path, index=False)
    options = dict(
        csv_path=path,
        factory_id=FACTORY_A,
        process_id="bakery",
        purpose=DatasetPurpose.TRAINING,
        target_confirmation=make_synthetic_target_confirmation(),
        explicit_source_units=explicit,
    )
    errors = {
        "ambiguous": "(?i)source unit",
        "incompatible": "(?i)incompatible|cannot convert",
        "duplicate_header": "(?i)duplicate",
        "duplicate_approval": "(?i)duplicate",
    }
    if variant in errors:
        with pytest.raises(ValueError, match=errors[variant]):
            pipe.prepare_dataset(**options)
        return
    prepared = pipe.prepare_dataset(**options)
    with pipe.dataset_storage.open_verified(
        factory_id=FACTORY_A, reference=prepared.engineered_artifact.reference
    ) as stream:
        assert pd.read_csv(stream)[canonical].iloc[0] == pytest.approx(expected)


def test_waste_task_remains_bound_when_another_task_precedes_it(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path)
    domain = pipe._domain
    process = domain.get_process("bakery")
    waste = domain.get_task("bakery", "pre_production_waste_kg")
    other = waste.model_copy(
        update={"task_id": "test_energy", "module": PlatformModule.ENERGY_EFFICIENCY}
    )
    reordered = process.model_copy(update={"tasks": (other, waste)})
    monkeypatch.setattr(
        pipe,
        "_domain",
        domain.model_copy(
            update={
                "processes": tuple(
                    reordered if p.process_id == "bakery" else p for p in domain.processes
                )
            }
        ),
    )
    scope = pipe._scope(FACTORY_A, "bakery")
    assert scope.task_id == waste.task_id
    assert calculate_contract_fingerprint(pipe.get_contract("bakery")) == (
        "3058a11c5102092f9e00e93ffb0fcc06b1db65599760936d36ff8a69ac4e4f05"
    )
    path = tmp_path / "waste.csv"
    make_synthetic_bakery_dataframe(n_rows=10, include_target=True).to_csv(path, index=False)
    prepared = pipe.prepare_dataset(
        csv_path=path, factory_id=FACTORY_A, process_id="bakery", purpose=DatasetPurpose.TRAINING
    )
    assert prepared.context.task_id == waste.task_id
    assert prepared.lineage.manifest.scope.dataset_id == waste.dataset_contract.dataset_id
