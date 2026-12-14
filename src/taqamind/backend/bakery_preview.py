"""Local Bakery previews. Suggestions have no approval or execution authority."""

import os
import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from taqamind.core.contracts import DatasetPurpose
from taqamind.domains.food_beverage import FoodBeveragePipeline, FoodBeverageStorageConfig

# Explicit, editable UI hints only. Only explicit suffixes suggest units. No target confirmation.
ARABIC = {
    "معرف المصنع": "factory_id",
    "رقم المصنع": "factory_id",
    "معرف الدفعة": "batch_id",
    "رقم الدفعة": "batch_id",
    "تاريخ ووقت الإنتاج": "production_timestamp",
    "وقت الإنتاج المخطط": "production_timestamp",
    "معرف خط الإنتاج": "production_line_id",
    "خط الإنتاج": "production_line_id",
    "فئة المنتج": "product_category",
    "كمية الدفعة": "planned_batch_quantity_kg",
    "كمية الدفعة المخططة": "planned_batch_quantity_kg",
    "كمية المواد الخام المخططة": "planned_raw_material_kg",
    "درجة حرارة المعالجة المخططة": "planned_processing_temp_c",
    "مدة المعالجة المخططة": "planned_processing_duration_min",
    "الوردية المخططة": "planned_shift",
    "كمية الفاقد": "waste_quantity_kg",
    "وزن الفاقد": "waste_quantity_kg",
}


# Normalize only lookup keys. Original CSV strings are required for approval.
def key(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub(r"[\u0640\u064b-\u065f\u0670]", "", s)
    s = re.sub("[أإآٱ]", "ا", s)
    return re.sub(r"[\s_\-()\[\]]+", " ", s).strip()


UNITS = {
    "kg": {
        "kg": "kg",
        "kilograms": "kg",
        "كجم": "kg",
        "كغ": "kg",
        "كيلوجرام": "kg",
        "كيلو جرام": "kg",
        "g": "g",
        "grams": "g",
        "جرام": "g",
        "غرام": "g",
        "t": "t",
        "طن": "t",
    },
    "degC": {
        "°c": "degC",
        "° c": "degC",
        "degc": "degC",
        "c": "degC",
        "مئوية": "degC",
        "درجة مئوية": "degC",
        "°f": "degF",
        "degf": "degF",
        "فهرنهايت": "degF",
        "k": "K",
        "كلفن": "K",
    },
    "min": {
        "min": "min",
        "minutes": "min",
        "دقيقة": "min",
        "دقائق": "min",
        "s": "s",
        "sec": "s",
        "seconds": "s",
        "ثانية": "s",
        "ثواني": "s",
        "ثوان": "s",
        "h": "h",
        "hours": "h",
        "ساعة": "h",
        "ms": "ms",
    },
}


def split_unit(name, dimension):
    for token, code in UNITS.get(dimension, {}).items():
        if name.endswith(" " + token):
            return name[: -(len(token) + 1)], code
    return name, None


@lru_cache(maxsize=2)
def lookup(prediction: bool):
    from taqamind.domains.food_beverage.processes.bakery import build_bakery_dataset_contract

    contract = build_bakery_dataset_contract()
    required = []
    index = defaultdict(set)
    for field in contract.all_columns:
        if prediction and (
            field.name == contract.target.feature.name
            or not contract.is_available_at_prediction(field)
        ):
            continue
        if field.required:
            required.append(field.name)
        names = [field.name, field.display_name, *field.aliases]
        names.extend(a for a, v in ARABIC.items() if v == field.name)
        for name in names:
            normalized = key(name)
            stem, unit = split_unit(normalized, field.unit)
            index[normalized].add((field.name, unit))
            if unit:
                index[stem].add((field.name, None))
    return index, tuple(required)


def suggestions(columns, prediction: bool, proposal=None):
    """Use contract names for reopened headers and defer ambiguous matches to the user."""
    index, required = lookup(prediction)
    found = {}
    for column in columns:
        normalized = key(column)
        matches = set(index.get(normalized, ()))
        if not matches:
            for dimension in UNITS:
                stem, unit = split_unit(normalized, dimension)
                if not unit:
                    continue
                for name, _ in index.get(stem, ()):
                    if (name, dimension) in index.get(key(name), ()):
                        matches.add((name, unit))
        if len(matches) == 1:
            dest, unit = next(iter(matches))
            if proposal is None or proposal.get(column, dest) == dest:
                found[column] = (dest, unit)
    from .bakery_smart import review_candidates

    counts = Counter(dest for dest, _ in found.values())
    fields = {}
    units = {}
    for source, (dest, unit) in found.items():
        if counts[dest] != 1 and source != dest:
            continue
        if source != dest:
            fields[source] = dest
        if unit:
            units[source] = unit
    return {
        "review_candidates": review_candidates(columns, prediction, found),
        "mapping_suggestions": fields,
        "unit_suggestions": units,
        "mapping_purpose": "prediction" if prediction else "training",
        "required_mapping_fields": required,
    }


def reopened(dataset, purpose):
    from .bakery_profile import TASK_ID, lab

    if (
        not lab()
        or dataset.process_code != "bakery"
        or dataset.task_id != TASK_ID
        or purpose not in ("training", "prediction")
        or dataset.synthetic_reference
    ):
        return dataset
    return dataset.model_copy(update=suggestions(dataset.source_columns, purpose == "prediction"))


def suggest(raw: bytes, factory: UUID, model: UUID | None) -> dict[str, object]:
    """Use the real ingestion stage in private transient storage, outside SQL."""
    root = os.environ["TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH"]
    with TemporaryDirectory(dir=root, prefix="preview-") as tmp:
        directory = Path(tmp)
        path = directory / "source.csv"
        path.write_bytes(raw)
        pipeline = FoodBeveragePipeline(
            storage_config=FoodBeverageStorageConfig(root_dir=directory / "platform")
        )
        contract = pipeline.get_contract("bakery")
        context, original, _ = pipeline._raw_request(
            csv_path=path,
            factory_id=factory,
            contract=contract,
            purpose=DatasetPurpose.PREDICTION if model else DatasetPurpose.TRAINING,
            explicit_source_units=None,
            model_version_id=model,
        )
        services = pipeline._services
        ingested = services.ingestion.ingest(context=context, artifact=original, contract=contract)
        if not ingested.is_successful or ingested.output_artifact is None:
            return {}
        proposal = services.mapper.propose_mapping(
            context=context,
            artifact=ingested.output_artifact,
            contract=contract,
        )
        return suggestions(
            [c.name for c in ingested.output_artifact.metadata.columns],
            model is not None,
            {e.source_column: e.canonical_column for e in proposal.entries},
        )
