"""Research-only result and comparison presentation contract."""
from decimal import Decimal, InvalidOperation
import re

STATUSES={
 "VALID":"Valid","PARTIAL":"Partial","UNAVAILABLE":"Unavailable","UNDEFINED":"Undefined",
 "INVALID":"Invalid","NOT_APPLICABLE":"Not applicable","PENDING":"Pending",
 "UNRESOLVED_DEFINITION":"Unresolved definition",
}
ORIGINS={
 "MEASURED_ACTUAL":"Measured actual","ACTUAL_DERIVED":"Actual-derived",
 "ACTUAL_RECOGNIZED":"Recognized actual cost","RECORDED_PROXY":"Recorded proxy",
 "RECORDED_FACILITY":"Recorded facility observation","ESTIMATED":"Estimate",
 "PREDICTED":"Prediction","PLANNED":"Plan","SYNTHETIC":"Synthetic illustration",
}


class ContractError(ValueError):
    """Intentional rejection of an external presentation payload."""


def need(test, code):
    if not test:
        raise ContractError(code)


def numeric(value):
    need(type(value) in {int,float,str,Decimal},"NUMBER_REQUIRED")
    try:
        result=Decimal(str(value))
    except InvalidOperation as exc:
        raise ContractError("NUMBER_REQUIRED") from exc
    need(result.is_finite(),"NONFINITE_VALUE")
    need(abs(result)<=Decimal("1e30"),"DISPLAY_MAGNITUDE_UNSUPPORTED")
    return result


def nonempty(s):
    return type(s) is str and bool(s.strip())


def format_number(value,unit,currency=None):
    value=numeric(value)
    fraction_digits=2 if currency else 4
    text=f"{value:,.{fraction_digits}f}"
    if not currency and "." in text:
        text=text.rstrip("0").rstrip(".")
    if currency:
        need(type(currency) is str and re.fullmatch("[A-Z]{3}",currency),"MISSING_OR_INVALID_CURRENCY")
        need(unit in {"currency","currency/t","currency/kWh"},"CURRENCY_UNIT_CONFLICT")
        suffix="" if unit=="currency" else unit[len("currency"):]
        return f"{currency} {text}{suffix}"
    need(not unit.startswith("currency"),"MISSING_OR_INVALID_CURRENCY")
    return text+("%" if unit=="%" else f" {unit}")


def present(record):
    required={"metric","definition","label","status","origin","value","unit","factory","site",
              "subsector","boundary","quantity_kind","denominator","period","as_of","source",
              "approved","reason","support","expected","coverage_required"}
    need(type(record) is dict and required<=record.keys(),"MISSING_PRESENTATION_FIELDS")
    status,origin=record["status"],record["origin"]
    need(type(status) is str and status in STATUSES,"UNKNOWN_RESULT_STATUS")
    need(type(origin) is str and origin in ORIGINS,"UNKNOWN_VALUE_ORIGIN")
    need(all(nonempty(record[key]) for key in ("metric","definition","label","unit","factory","site",
        "subsector","boundary","quantity_kind","denominator","period","as_of","source")),"MISSING_SCOPE_OR_PROVENANCE")
    need(type(record["approved"]) is bool and type(record["coverage_required"]) is bool,"BOOLEAN_REQUIRED")
    observed,expected=record["support"],record["expected"]
    for count in (observed,expected):
        need(count is None or (type(count) is int and count>=0),"INVALID_SUPPORT")
    if observed is not None and expected is not None:
        need(observed<=expected,"SUPPORT_EXCEEDS_EXPECTED")
    if record["coverage_required"] and expected is None:
        need(status=="UNAVAILABLE","EXPECTED_POPULATION_UNKNOWN")
    if record["coverage_required"] and expected==0:
        need(status=="UNDEFINED","EMPTY_EXPECTED_POPULATION")
    if not record["approved"] and origin in {"MEASURED_ACTUAL","ACTUAL_DERIVED","ACTUAL_RECOGNIZED"}:
        need(status=="UNRESOLVED_DEFINITION","UNCONFIRMED_FACTORY_METRIC")
    claims={
        "MEASURED_CONTAMINATION":{"MEASURED_ACTUAL","ACTUAL_DERIVED"},
        "RECOGNIZED_COST":{"ACTUAL_RECOGNIZED"},
        "ACTUAL_OUTPUT":{"MEASURED_ACTUAL","ACTUAL_DERIVED"},
        "PREDICTED_OUTPUT":{"PREDICTED"},
    }
    claim=record.get("claim")
    if claim is not None:
        need(type(claim) is str and claim in claims and origin in claims[claim],"VALUE_ORIGIN_CLAIM_CONFLICT")
    if status in {"VALID","PARTIAL"}:
        need(record["value"] is not None,"NUMERIC_STATUS_REQUIRES_VALUE")
        if status=="PARTIAL":
            need(nonempty(record.get("missing_portion")) and nonempty(record.get("subtotal_scope")),
                 "PARTIAL_REQUIRES_SCOPE_AND_MISSING_PORTION")
        number=format_number(record["value"],record["unit"],record.get("currency"))
    else:
        need(record["value"] is None,"VALUE_FOR_NONNUMERIC_STATUS")
        need(nonempty(record["reason"]),"STATUS_REASON_REQUIRED")
        number=None
    integrity=record.get("integrity_status")
    warning=None
    if integrity is not None:
        need(integrity in {"VALID","INVALID","UNAVAILABLE"},"UNKNOWN_INTEGRITY_STATUS")
    if integrity=="INVALID":
        need(nonempty(record.get("integrity_reason")) and record.get("current_use_blocked") is True,
             "HISTORICAL_WARNING_REQUIRED")
        warning="Current use blocked · "+record["integrity_reason"]
    cov=("Expected population unavailable" if expected is None else
          "No eligible expected opportunities" if expected==0 else
          f"{observed:,} of {expected:,}" if observed is not None else "Contributing support unavailable")
    return {
        "metric":record["metric"],"label":record["label"],"status":STATUSES[status],
        "value":number,"unit":record["unit"],"origin":ORIGINS[origin],
        "scope":f'{record["factory"]} / {record["site"]} / {record["subsector"]} · {record["boundary"]}',
        "coverage":cov,"reason":record["reason"],"missing_portion":record.get("missing_portion"),
        "subtotal_scope":record.get("subtotal_scope"),"warning":warning,
        "source":record["source"],"period":record["period"],"as_of":record["as_of"],
        "definition":record["definition"],"approved":record["approved"],
    }


def compare(left,right,mode="LIKE_FOR_LIKE"):
    present(left)
    present(right)
    need(mode in {"LIKE_FOR_LIKE","ACTUAL_PLAN","FIXED_MIX"},"UNKNOWN_COMPARISON")
    fields=("metric","definition","unit","factory","site","subsector","quantity_kind","boundary","denominator","currency")
    need(all(left.get(k)==right.get(k) for k in fields),"INCOMPATIBLE_COMPARISON_SCOPE")
    need(left["status"]==right["status"]=="VALID","COMPARISON_REQUIRES_VALID_INPUTS")
    if mode=="ACTUAL_PLAN":
        need(left["origin"] in {"ACTUAL_DERIVED","MEASURED_ACTUAL"} and right["origin"]=="PLANNED",
             "ACTUAL_PLAN_ORIGIN_MISMATCH")
        need(left["period"]==right["period"],"ACTUAL_PLAN_PERIOD_MISMATCH")
    else:
        need(left["origin"]==right["origin"],"INCOMPATIBLE_VALUE_ORIGINS")
    need(left.get("exposure_class") is not None and left.get("exposure_class")==right.get("exposure_class"),
         "INCOMPATIBLE_ELAPSED_EXPOSURE")
    if mode=="FIXED_MIX":
        need(nonempty(left.get("weights_version")) and left.get("weights_version")==right.get("weights_version"),
             "INCOMPATIBLE_FROZEN_WEIGHTS")
        need(left.get("all_strata") is True and right.get("all_strata") is True,"MISSING_COMPARABLE_STRATA")
    return {"mode":mode,"difference":str(numeric(left["value"])-numeric(right["value"])),
            "difference_unit":"percentage points" if left["unit"]=="%" else left["unit"]}
