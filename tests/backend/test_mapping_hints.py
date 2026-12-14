from uuid import uuid4

import pytest

from taqamind.backend.bakery_preview import suggest, suggestions


@pytest.mark.parametrize(
    ("column", "target", "unit"),
    [
        ("planned_batch_quantity_kg", "planned_batch_quantity_kg", "kg"),
        ("Planned Batch Quantity (g)", "planned_batch_quantity_kg", "g"),
        ("PLANNED-PROCESSING-DURATION-MIN", "planned_processing_duration_min", "min"),
        ("Plant ID", "factory_id", None),
        ("sku_family", "product_category", None),
        ("مُعرّف المصنع", "factory_id", None),
        ("تاريخ ووقت الانتاج", "production_timestamp", None),
        ("درجة حرارة المعالجة المخططة", "planned_processing_temp_c", None),
        ("مدة المعالجة المخططة (ثواني)", "planned_processing_duration_min", "s"),
        ("Oven Temp (°C)", "planned_processing_temp_c", "degC"),
        ("Oven Temp (°F)", "planned_processing_temp_c", "degF"),
        ("كمية الفاقد (كجم)", "waste_quantity_kg", "kg"),
    ],
)
def test_hints(column, target, unit):
    hints = suggestions([column], False)
    assert hints["mapping_suggestions"].get(column, column) == target
    assert hints["unit_suggestions"].get(column) == unit


@pytest.mark.parametrize(
    "columns",
    [
        ["مدة المعالجة المخططة (kg)"],
        ["temperature"],
        ["الكمية"],
        ["waste cost"],
        ["batch_id", "Lot Number"],
        ["plant_id", "معرف المصنع"],
        ["Oven Temp C", "درجة حرارة المعالجة المخططة"],
        ["كمية الفاقد (kg) (g)"],
        ["sku", "unknown"],
        ["__proto__", "constructor"],
    ],
)
def test_uncertain(columns):
    hints = suggestions(columns, False)
    assert not hints["mapping_suggestions"]
    assert not hints["unit_suggestions"]


def test_no_leakage():
    hints = suggestions(["waste_quantity_kg", "كمية الفاقد", "scrap_kg", "actual_yield_pct"], True)
    assert not hints["mapping_suggestions"]
    assert not hints["unit_suggestions"]
    assert "waste_quantity_kg" not in hints["required_mapping_fields"]
    assert "waste_quantity_kg" in suggestions([], False)["required_mapping_fields"]


def test_real_mapper(tmp_path, monkeypatch):
    monkeypatch.setenv("TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH", str(tmp_path))
    columns = [
        "factory_id",
        "LOT_NUMBER",
        "Production Timestamp",
        "خط الانتاج",
        "sku_family",
        "batch_size_kg",
        "Oven Temp (°C)",
        "مدة المعالجة المخططة (ثواني)",
        "كمية الفاقد",
    ]
    raw = (",".join(columns) + "\n1,2,2025-01-01T12:00:00Z,A,B,250,180,1800,10\n").encode()
    result = suggest(raw, uuid4(), None)
    assert result == suggestions(columns, False)
    assert len(result["mapping_suggestions"]) == 8
    assert "كمية الفاقد" not in result["unit_suggestions"]
    assert not list(tmp_path.iterdir())
