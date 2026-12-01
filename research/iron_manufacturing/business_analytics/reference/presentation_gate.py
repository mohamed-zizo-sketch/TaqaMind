"""Final research presenter. Definitions must come from an independent reviewed registry."""
from datetime import datetime
import re
import sys
from pathlib import Path
from decimal import Decimal
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"Iron_Manufacturing_Business_Analytics_E"/"Reproducibility"))
import presentation as e

def present(record, registry):
    key=tuple(record.get(k) for k in ("metric","definition","origin","boundary"))
    e.need(isinstance(registry,dict) and key in registry,"UNKNOWN_DEFINITION")
    definition=registry[key]
    e.need(isinstance(definition,tuple) and len(definition)==3,"MALFORMED_DEFINITION")
    label,policy,pairs=definition
    e.need(e.nonempty(label) and isinstance(policy,str) and isinstance(pairs,frozenset) and pairs
           and all(isinstance(pair,tuple) and len(pair)==2 and all(e.nonempty(s) for s in pair) for pair in pairs),
           "MALFORMED_DEFINITION")
    unit,kind=record.get("unit"),record.get("quantity_kind")
    e.need(e.nonempty(unit) and e.nonempty(kind) and (unit,kind) in pairs,"UNIT_KIND_CONFLICT")
    e.need(record.get("label")==label,"LABEL_CONFLICT")
    for field in ("as_of","measured_at","issued_at","released_at","corrected_at"):
        if field!="as_of" and field not in record: continue
        stamp=record.get(field)
        e.need(isinstance(stamp,str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",stamp),"INVALID_TIMESTAMP")
        try: datetime.fromisoformat(stamp)
        except ValueError as exc: raise e.ContractError("INVALID_TIMESTAMP") from exc
    e.need(policy in {"complete","observed","selected","partial"},"UNKNOWN_COVERAGE_POLICY")
    r=dict(record)
    if policy in {"complete","partial"}: r["coverage_required"]=True
    if r["status"] in {"VALID","PARTIAL"}:
        obs,exp=r["support"],r["expected"]
        e.need(type(obs) is int and obs>0,"POSITIVE_SUPPORT_REQUIRED")
        if policy=="complete":
            e.need(type(exp) is int and obs==exp and r["status"]=="VALID","COMPLETE_POPULATION_REQUIRED")
        if policy=="partial" and obs!=exp:
            e.need(r["status"]=="PARTIAL","PARTIAL_DISCLOSURE_REQUIRED")
        if policy=="selected": e.need(e.nonempty(r.get("subtotal_scope")),"SELECTED_SCOPE_REQUIRED")
    out=e.present(r)
    if out["value"] is not None:
        v=e.numeric(r["value"])
        if not r.get("currency") and v and out["value"] in {e.format_number(Decimal("0"),r["unit"]), e.format_number(Decimal("-0"),r["unit"])}:
            out["value"]=format(v,"E")+" "+r["unit"]
        out["exact_value"]=str(v)
    out["coverage_policy"]=policy
    return out

def compare(left,right,registry,mode="LIKE_FOR_LIKE"):
    present(left,registry)
    present(right,registry)
    return e.compare(left,right,mode)
