"""Request-local suggestions derived from authorized approval history. No writes."""

from collections import Counter, defaultdict
from functools import cache
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from .bakery_preview import UNITS, key, split_unit
from .bakery_profile import TASK_ID, lab
from .contracts import Dataset

# One bounded result set per page. Read the requested revision's persisted scope
# rather than trusting model, purpose or names forwarded by the client.
HISTORY = text("""
WITH scope AS MATERIALIZED (
    SELECT dataset_id,purpose
    FROM industrial.datasets
    WHERE organization_id=:org AND factory_id=:factory
      AND sector_code='food_beverage' AND process_code='bakery'
      AND task_id=:task AND purpose IN ('training','prediction')
      AND (SELECT identity.has_factory_capability(:org,:factory,'dataset:read'))
      AND (SELECT identity.has_factory_capability(:org,:factory,'dataset:update'))
), revisions AS MATERIALIZED (
    SELECT r.revision_id, r.contract_sha256, d.purpose, r.feature_identities_jsonb
    FROM industrial.dataset_revisions r JOIN scope d USING (dataset_id)
    WHERE r.organization_id=:org AND r.factory_id=:factory AND NOT r.is_synthetic_reference
), wanted AS MATERIALIZED (
    SELECT * FROM revisions WHERE revision_id=ANY(CAST(:ids AS uuid[]))
), decisions AS MATERIALIZED (
    SELECT revision_id,mapping_spec_jsonb,unit_conversions_jsonb
    FROM industrial.mapping_and_unit_approvals
    WHERE organization_id=:org AND factory_id=:factory AND approval_status='approved'
      AND approved_by_user_id IS NOT NULL AND EXISTS (SELECT 1 FROM wanted)
), approved AS (
    SELECT r.purpose,r.contract_sha256,h.name,
           coalesce(a.mapping_spec_jsonb->'column_overrides'->>h.name,h.name) AS field,
           coalesce(a.unit_conversions_jsonb->>h.name,'') AS unit
    FROM decisions a JOIN revisions r USING (revision_id)
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(a.mapping_spec_jsonb->'confirmed_source_columns')='array'
             THEN a.mapping_spec_jsonb->'confirmed_source_columns' ELSE '[]'::jsonb END
    ) h(name)
    WHERE r.feature_identities_jsonb ? h.name
      AND (r.purpose,r.contract_sha256) IN (SELECT purpose,contract_sha256 FROM wanted)
), memory AS MATERIALIZED (
    SELECT purpose,contract_sha256,name,min(field) AS field,min(unit) AS unit,
           min(field)<>max(field) AS ambiguous,min(unit)<>max(unit) AS mixed
    FROM approved GROUP BY purpose,contract_sha256,name
)
SELECT w.revision_id,w.purpose,m.name,m.field,m.unit,m.ambiguous,m.mixed
FROM wanted w JOIN memory m USING (purpose,contract_sha256)
WHERE w.feature_identities_jsonb ? m.name
""")


@cache
def allowed(prediction: bool):
    # Only published contract metadata is cached. Never cache a customer's headers.
    from taqamind.domains.food_beverage.processes.bakery import build_bakery_dataset_contract

    contract = build_bakery_dataset_contract()
    return {
        f.name: f.unit
        for f in contract.all_columns
        if not prediction
        or (f.name != contract.target.feature.name and contract.is_available_at_prediction(f))
    }


def blend(dataset: Dataset, records) -> Dataset:
    fields = dict(dataset.mapping_suggestions)
    units = dict(dataset.unit_suggestions)
    columns = set(dataset.source_columns)
    status = {}
    previous = {}
    proposed = {}
    for row in records:
        name, field = row.name, row.field
        choices = allowed(row.purpose == "prediction")
        if name not in columns or field not in choices:
            continue
        default = name if name in choices else fields.get(name)
        if row.ambiguous or (default and default != field):
            # Exact canonical fields retain their identity, never a conflicting unit.
            status[name] = "conflict"
            fields.pop(name, None)
            units.pop(name, None)
            continue
        if not default:
            proposed[name] = field
        dimension = choices[field]
        explicit = {code for dim in UNITS if (code := split_unit(key(name), dim)[1])}
        if (
            row.mixed
            or (explicit and row.unit not in explicit)
            or (dimension and row.unit not in UNITS.get(dimension, {}).values())
        ):
            status[name] = "unit_conflict"
            units.pop(name, None)
        elif dimension and row.unit and name not in units:
            previous[name] = row.unit
            status[name] = "remembered"
        elif not default:
            status[name] = "remembered"

    used = Counter(fields.get(c, c) for c in columns)
    used.update(proposed.values())
    for name, field in proposed.items():
        if used[field] > 1:
            status[name] = "conflict"
            previous.pop(name, None)
        else:
            fields[name] = field
    return dataset.model_copy(
        update=dict(
            review_candidates={
                name: hint
                for name, hint in dataset.review_candidates.items()
                if name not in status and name not in fields and not used[hint.field]
            },
            mapping_suggestions=fields,
            unit_suggestions=units,
            mapping_memory=status,
            previous_units=previous,
        )
    )


def recall(
    conn: Connection, org: UUID, factory: UUID, items: tuple[Dataset, ...]
) -> tuple[Dataset, ...]:
    if not lab():
        return items
    ids = [
        d.latest_revision_id
        for d in items
        if d.task_id == TASK_ID and d.process_code == "bakery" and d.synthetic_reference is False
    ]
    if not ids:
        return items
    grouped = defaultdict(list)
    for row in conn.execute(HISTORY, dict(org=org, factory=factory, task=TASK_ID, ids=ids)):
        grouped[row.revision_id].append(row)
    return tuple(
        blend(d, grouped[d.latest_revision_id]) if d.latest_revision_id in grouped else d
        for d in items
    )
