from types import SimpleNamespace
from uuid import uuid4

import pytest

from taqamind.backend.bakery_preview import suggest, suggestions
from taqamind.backend.bakery_profile import TASK_ID
from taqamind.backend.contracts import Dataset
from taqamind.backend.factory_mapping_memory import blend


@pytest.mark.parametrize(
    ("name", "field", "unit", "reason"),
    [
        ("Factroy ID", "factory_id", None, "spelling"),
        ("كود المصنع", "factory_id", None, "wording"),
        ("رقم الدفعع", "batch_id", None, "spelling"),
        ("Bacth ID", "batch_id", None, "spelling"),
        ("رقم Batch", "batch_id", None, "wording"),
        ("Batch ID (رقم الدفعة)", "batch_id", None, "wording"),
        ("رقم الدفعة / Lot number", "batch_id", None, "wording"),
        ("FactoryID", "factory_id", None, "wording"),
        ("توقيت الإنتاج", "production_timestamp", None, "wording"),
        ("ProductionLineID", "production_line_id", None, "wording"),
        ("فئة Product", "product_category", None, "wording"),
        ("category product", "product_category", None, "wording"),
        ("درجة حرارة الفرن (°F)", "planned_processing_temp_c", "degF", "wording"),
        ("Oven Temprature (°C)", "planned_processing_temp_c", "degC", "spelling"),
        ("Planned Batch Wieght (g)", "planned_batch_quantity_kg", "g", "spelling"),
        ("وزن الخامات المخطط (كجم)", "planned_raw_material_kg", "kg", "wording"),
        ("مدة الخبز المخططه (ثواني)", "planned_processing_duration_min", "s", "wording"),
        ("الوردية Planned", "planned_shift", None, "wording"),
        ("وزن الهالك (كجم)", "waste_quantity_kg", "kg", "wording"),
        ("Baking Duuration", "planned_processing_duration_min", None, "spelling"),
        ("وزن الفاقدد", "waste_quantity_kg", None, "spelling"),
    ],
)
def test_review_only(name, field, unit, reason):
    result = suggestions([name], False)
    assert not result["mapping_suggestions"] and not result["unit_suggestions"]
    assert result["review_candidates"][name].model_dump() == dict(
        field=field, unit=unit, reason=reason
    )


@pytest.mark.parametrize(
    "name",
    [
        "Code",
        "الكمية",
        "waste cost",
        "planned price",
        "الكمية الإجمالية",
        "الوزن",
        "Batch ID / Plant ID",
        "Oven Temprature (kg)",
        "Oven Temperature (CC)",
        "Batch Weight (kg) (g)",
        "مدة الخبز (طن)",
        "actual batch weight",
        "daily waste",
        "فاقد يومي",
        "Waste %",
        "Waste rate kg",
        "تاريخ الصلاحية",
        "رقم خط البيع",
        "سعر الهالك",
        "Production Line 3",
        "Bacth Nomber",
        "Temperature",
        "cost of waste",
        "T" * 160,
        "constructor",
        "__proto__",
        "estimated waste",
        "kg",
        "Product ID",
    ],
)
def test_unknown(name):
    result = suggestions([name], False)
    assert not result["review_candidates"] and not result["mapping_suggestions"]


def test_no_prediction_target():
    for column in ("وزن الهالك (كجم)", "Waste weight", "Wastte Weight (kg)", "ActualYieldPct"):
        assert not suggestions([column], True)["review_candidates"]


def test_duplicates_and_priorities():
    for headers in [
        ["Bacth ID", "رقم Batch"],
        ["batch_id", "Bacth ID"],
        ["رقم الدفعة", "Bacth ID"],
    ]:
        assert not suggestions(headers, False)["review_candidates"]


@pytest.mark.parametrize("conflict", [True, False])
def test_factory_precedence(conflict):
    cols = ["Bacth ID"]
    d = Dataset(
        dataset_id=uuid4(),
        latest_revision_id=uuid4(),
        task_id=TASK_ID,
        filename="test.csv",
        process_code="bakery",
        source_columns=cols,
        synthetic_reference=False,
        mode="production",
        **suggestions(cols, False),
    )
    row = SimpleNamespace(
        name=cols[0], field="batch_id", unit="", purpose="training", mixed=False, ambiguous=conflict
    )
    result = blend(d, [row])
    assert not result.review_candidates
    assert bool(result.mapping_suggestions) != conflict


def test_ingestion(tmp_path, monkeypatch):
    monkeypatch.setenv("TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH", str(tmp_path))
    columns = ["Factroy ID", "رقم الدفعع", "ProductionLineID", "وزن الهالك (كجم)"]
    raw = (",".join(columns) + "\n1,2,3,4\n").encode()
    assert suggest(raw, uuid4(), None) == suggestions(columns, False)
    assert not list(tmp_path.iterdir())
