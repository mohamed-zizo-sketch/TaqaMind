from types import SimpleNamespace
from uuid import uuid4

import pytest

from taqamind.backend.bakery_preview import suggestions
from taqamind.backend.bakery_profile import TASK_ID
from taqamind.backend.contracts import Dataset
from taqamind.backend.factory_mapping_memory import blend, recall

NAME = "الوزن التجريبي"
FIELD = "planned_batch_quantity_kg"


def source(*columns, pred=False):
    return Dataset(
        dataset_id=uuid4(),
        latest_revision_id=uuid4(),
        task_id=TASK_ID,
        filename="test.csv",
        process_code="bakery",
        source_columns=columns,
        synthetic_reference=False,
        mode="production",
        **suggestions(columns, pred),
    )


def record(name=NAME, field=FIELD, unit="kg", ambiguous=False, mixed=False, purpose="training"):
    return SimpleNamespace(**locals())


def test_memory_is_a_hint_only():
    item = source(NAME)
    result = blend(item, [record()])
    assert result.mapping_suggestions == {NAME: FIELD}
    assert result.mapping_memory == {NAME: "remembered"}
    assert result.previous_units == {NAME: "kg"}
    assert not result.unit_suggestions and not item.mapping_suggestions


def test_conflicting_targets():
    result = blend(source(NAME), [record(ambiguous=True)])
    assert result.mapping_memory[NAME] == "conflict"
    assert not result.mapping_suggestions and not result.previous_units


@pytest.mark.parametrize("other", [FIELD, "batch_size_kg", "Planned Batch Quantity (kg)"])
def test_never_displace_existing_target(other):
    result = blend(source(NAME, other), [record()])
    assert NAME not in result.mapping_suggestions and not result.previous_units
    assert result.mapping_memory[NAME] == "conflict"


def test_two_new_columns_with_same_memory():
    result = blend(source(NAME, "other"), [record(), record("other")])
    assert not result.mapping_suggestions and not result.previous_units


@pytest.mark.parametrize("row", [record(mixed=True), record(unit="min"), record(unit="")])
def test_mixed_and_incompatible_units(row):
    result = blend(source(NAME), [row])
    assert result.mapping_memory[NAME] == "unit_conflict"
    assert not result.previous_units and not result.unit_suggestions


def test_alias_conflict():
    result = blend(source("oven_temp_c"), [record("oven_temp_c")])
    assert not result.mapping_suggestions and not result.unit_suggestions


@pytest.mark.parametrize("field", ["actual_yield_pct", "waste_quantity_kg", "retired_field"])
def test_prediction_restrictions(field):
    result = blend(source(NAME, pred=True), [record(field=field, purpose="prediction")])
    assert not result.mapping_memory and not result.mapping_suggestions


def test_unrelated_headers():
    assert not blend(source("other"), [record()]).mapping_memory


def test_non_lab(monkeypatch):
    monkeypatch.delenv("TAQAMIND_UPLOAD_PROFILE", raising=False)
    items = (source(NAME),)
    assert recall(None, uuid4(), uuid4(), items) is items
