"""Conservative, local Bakery vocabulary for opt-in column suggestions.

Compare whole phrases, never percent overlap or row values. Only public contract
vocabulary is cached. Source names, approvals and units are never auto-corrected.
"""

import re
from collections import Counter, defaultdict
from functools import lru_cache

from .bakery_preview import UNITS, key, lookup, split_unit
from .contracts import ColumnCandidate

# Equivalence applies only inside a recognized phrase, not to arbitrary columns.
WORDS = {
    "id": "identifier code number no معرف رقم كود رمز",
    "factory": "plant site مصنع",
    "batch": "lot دفعه دفعة تشغيلة تشغيله باتش",
    "production": "انتاج",
    "line": "خط",
    "product": "منتج",
    "category": "class فئة فئه تصنيف نوع",
    "timestamp": "توقيت",
    "time": "وقت",
    "date": "تاريخ",
    "planned": "scheduled مخطط مخططة مخططه",
    "weight": "qty quantity mass وزن كمية كميه",
    "raw": "خام",
    "material": "materials مادة مواد",
    "materialsraw": "خامات",
    "oven": "فرن",
    "temperature": "temp حرارة حراره",
    "processing": "معالجة معالجه",
    "baking": "خبز",
    "duration": "مدة مده زمن",
    "shift": "وردية ورديه شيفت",
    "waste": "scrap فاقد هالك هدر مخلفات",
}
PHRASES = {
    "factory_id": ("factory id",),
    "batch_id": ("batch id",),
    "production_timestamp": (
        "production date time",
        "production timestamp",
        "planned production time",
        "تاريخ ووقت الانتاج",
        "تاريخ ووقت production",
    ),
    "production_line_id": ("production line", "line id", "production line id"),
    "product_category": ("product category",),
    "planned_batch_quantity_kg": ("planned batch weight", "batch weight", "planned batch size"),
    "planned_raw_material_kg": (
        "planned raw material weight",
        "raw material weight",
        "planned materialsraw weight",
        "materialsraw weight",
    ),
    "planned_processing_temp_c": (
        "oven temperature",
        "planned oven temperature",
        "درجة حرارة الفرن",
        "درجة حرارة الفرن المخططة",
        "planned processing temperature",
        "درجة حرارة المعالجة المخططة",
    ),
    "planned_processing_duration_min": (
        "baking duration",
        "planned baking duration",
        "baking time",
        "planned processing duration",
    ),
    "planned_shift": ("planned shift",),
    "waste_quantity_kg": ("waste weight", "batch waste", "batch waste weight", "measured waste"),
}
TOKEN = {
    key(word): concept for concept, aliases in WORDS.items() for word in (concept, *aliases.split())
}
UNIT_WORDS = {word for names in UNITS.values() for name in names for word in name.split()}


def words(label):
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    tokens = key(s).split()
    return tuple(t[2:] if t.startswith("ال") and len(t) > 3 else t for t in tokens)


def signature(tokens):
    return tuple(sorted(TOKEN.get(t, t) for t in tokens))


@lru_cache(maxsize=2)
def vocabulary(prediction):
    from taqamind.domains.food_beverage.processes.bakery import build_bakery_dataset_contract

    index, _ = lookup(prediction)
    dimensions = {
        c.name: c.unit
        for c in build_bakery_dataset_contract().all_columns
        if c.name in PHRASES and key(c.name) in index
    }
    phrases = defaultdict(set)
    vocab = set(TOKEN)

    def add(label, field):
        terms = words(label)
        if len(terms) >= 2:
            phrases[signature(terms)].add(field)
            vocab.update(terms)

    for label, pairs in index.items():
        for field, unit in pairs:
            if field in dimensions and not unit:
                add(label, field)
    for field in dimensions:
        for label in PHRASES[field]:
            add(label, field)
    by_length = defaultdict(list)
    for term in vocab:
        if len(term) >= 4 and term.isalpha() and term not in UNIT_WORDS:
            by_length[len(term)].append(term)
    return dimensions, phrases, vocab, by_length


def one_edit(a, b):
    """One insertion, deletion, substitution or adjacent transposition."""
    if len(a) > len(b):
        a, b = b, a
    if len(b) - len(a) > 1 or a == b:
        return False
    i = next((i for i, c in enumerate(a) if b[i] != c), len(a))
    if len(a) < len(b):
        return a[i:] == b[i + 1 :]
    return a[i + 1 :] == b[i + 1 :] or (
        a[i : i + 2] == b[i : i + 2][::-1] and a[i + 2 :] == b[i + 2 :]
    )


def phrase(tokens, vocabulary):
    _, phrases, vocab, by_length = vocabulary
    if not 2 <= len(tokens) <= 7 or any(not t.isalpha() for t in tokens):
        return None
    exact = phrases.get(signature(tokens), set())
    if exact:
        return (next(iter(exact)), False) if len(exact) == 1 else None
    unknown = [i for i, t in enumerate(tokens) if t not in vocab]
    if len(unknown) != 1:
        return None
    i = unknown[0]
    bad = tokens[i]
    if (
        len(bad) < 4
        or bad in UNIT_WORDS
        or bad in {"cost", "price", "actual", "loss", "value", "تكلفة", "سعر"}
    ):
        return None
    candidates = set()
    for length in (len(bad) - 1, len(bad), len(bad) + 1):
        for good in by_length.get(length, ()):
            if bad.isascii() == good.isascii() and one_edit(bad, good):
                candidates.update(
                    phrases.get(signature(tokens[:i] + (good,) + tokens[i + 1 :]), ())
                )
    return (next(iter(candidates)), True) if len(candidates) == 1 else None


def candidate(label, prediction):
    vocab = vocabulary(prediction)
    normalized = " ".join(words(label)).replace("deg c", "degc").replace("deg f", "degf")
    dimension = unit = None
    for dim in UNITS:
        stem, code = split_unit(normalized, dim)
        if code:
            normalized, dimension, unit = stem, dim, code
            break
    # A slash or vertical bar requires agreement of both full labels.
    parts = re.split(r"[/|]", normalized)
    if len(parts) > 2:
        return None
    results = []
    for part in parts:
        tokens = tuple(part.split())
        if tokens == ("waste",) or (len(tokens) == 1 and TOKEN.get(tokens[0]) == "waste"):
            result = ("waste_quantity_kg", False) if dimension == "kg" and not prediction else None
        else:
            result = phrase(tokens, vocab)
            # Some exports put the equivalent translation in parentheses.
            # Only allow a split if both complete sides agree.
            if not result and len(parts) == 1 and 4 <= len(tokens) <= 14:
                pairs = set()
                for i in range(2, len(tokens) - 1):
                    if tokens[i - 1].isascii() == tokens[i].isascii():
                        continue
                    left, right = phrase(tokens[:i], vocab), phrase(tokens[i:], vocab)
                    if left and right and left[0] == right[0] and not (left[1] and right[1]):
                        pairs.add((left[0], left[1] or right[1]))
                if len(pairs) == 1:
                    result = next(iter(pairs))
        if not result:
            return None
        results.append(result)
    field = results[0][0]
    if any(f != field for f, _ in results) or field not in vocab[0]:
        return None
    if dimension and dimension != vocab[0][field]:
        return None
    return ColumnCandidate(
        field=field,
        unit=unit,
        reason="spelling" if any(corrected for _, corrected in results) else "wording",
    )


def review_candidates(columns, prediction, found):
    used = {field for field, _ in found.values()}
    possible = {}
    for name in columns:
        if name in found:
            continue
        hint = candidate(name, prediction)
        if hint and hint.field not in used:
            possible[name] = hint
    counts = Counter(h.field for h in possible.values())
    return {name: h for name, h in possible.items() if counts[h.field] == 1}
