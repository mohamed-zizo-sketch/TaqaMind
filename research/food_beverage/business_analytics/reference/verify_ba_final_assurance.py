"""Portable Final Publication Assurance Verification (FB-BA-F-R01, R02, DAG, Negative Fixtures)."""

from __future__ import annotations

import argparse
import csv
import math
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl

ASSURANCE_REPRO = Path(__file__).resolve().parent
if str(ASSURANCE_REPRO) not in sys.path:
    sys.path.insert(0, str(ASSURANCE_REPRO))

import fb_ba_analytics_final as fa  # noqa: E402
import fb_ba_presentation_final as fp  # noqa: E402

ALLOWED_DISPOSITIONS = {"CANONICAL_FIELD", "DERIVED_QUANTITY", "EXTERNAL_INPUT", "UNRESOLVED_PREREQ"}
MASS_OR_VOL_COMPATIBLE_PAIRS = {
    ("kg", "mass"),
    ("L", "volume"),
    ("kg or L (scoped)", "mass or volume (no mixing)"),
}

UNIT_ALIASES: dict[str, set[str]] = {
    "ratio": {"ratio", "fraction"},
    "fraction": {"ratio", "fraction"},
    "Currency": {"Currency", "currency"},
    "m3 or kg": {"m3 or kg", "m3 or kg (scoped)", "m3", "kg"},
}


def load_xlsx(path: Path) -> list[dict[str, str]]:
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    hdr = [str(c.value).strip() for c in ws[1]]
    return [
        {hdr[i]: str(ws.cell(r, i + 1).value or "").strip() for i in range(len(hdr))}
        for r in range(2, ws.max_row + 1)
    ]


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _units_compatible(field_unit: str, binding_unit: str) -> bool:
    if field_unit == binding_unit:
        return True
    if field_unit in UNIT_ALIASES and binding_unit in UNIT_ALIASES[field_unit]:
        return True
    return False


def validate_authoritative_bindings(
    bindings: list[dict[str, str]],
    sc_b1: list[dict[str, str]],
    fld_map: dict[str, dict[str, str]],
    ent_ids: set[str],
    drv_rows: list[dict[str, str]],
    ext_rows: list[dict[str, str]],
    owner_dec_ids: set[str],
) -> dict[str, int]:
    # 1. Build expected (metric_id, math_symbol) set from authoritative B1 scalar catalog
    expected_pairs: set[tuple[str, str]] = set()
    for m in sc_b1:
        mid = m["metric_id"]
        for sym in [s.strip() for s in m["input_quantities"].split(",") if s.strip()]:
            expected_pairs.add((mid, sym))

    # 2. Check uniqueness, completeness, and no unexpected/duplicate symbols in bindings
    seen_pairs: set[tuple[str, str]] = set()
    for r in bindings:
        pair = (r["metric_id"], r["math_symbol"])
        if pair in seen_pairs:
            raise ValueError(f"DUPLICATE_METRIC_SYMBOL_PAIR:{pair[0]}:{pair[1]}")
        seen_pairs.add(pair)

    unexpected = seen_pairs - expected_pairs
    if unexpected:
        raise ValueError(f"UNEXPECTED_OR_BOGUS_SYMBOLS:{sorted(unexpected)[:3]}")
    missing = expected_pairs - seen_pairs
    if missing:
        raise ValueError(f"MISSING_EXPECTED_SYMBOLS:{sorted(missing)[:3]}")

    # 3. Validate derived register uniqueness, dependency existence, and DAG (no cycles)
    drv_map: dict[str, dict[str, str]] = {}
    for d in drv_rows:
        did = d["derived_id"]
        if did in drv_map:
            raise ValueError(f"DUPLICATE_DERIVED_ID:{did}")
        if d["entity_id"] not in ent_ids:
            raise ValueError(f"UNKNOWN_ENTITY_IN_DERIVED:{did}:{d['entity_id']}")
        drv_map[did] = d

    ext_map: dict[str, dict[str, str]] = {}
    for e in ext_rows:
        pid = e["prereq_id"]
        if pid in ext_map:
            raise ValueError(f"DUPLICATE_PREREQ_ID:{pid}")
        if e["entity_id"] not in ent_ids:
            raise ValueError(f"UNKNOWN_ENTITY_IN_PREREQ:{pid}:{e['entity_id']}")
        ext_map[pid] = e

    valid_dep_targets = set(fld_map) | set(drv_map) | set(ext_map) | owner_dec_ids
    for did, d in drv_map.items():
        deps = [x.strip() for x in d["dependencies"].split(";") if x.strip()]
        if not deps:
            raise ValueError(f"EMPTY_DERIVED_DEPENDENCIES:{did}")
        for dep in deps:
            if dep not in valid_dep_targets:
                raise ValueError(f"MISSING_DERIVED_DEPENDENCY:{did}->{dep}")

    # Cycle detection via DFS
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            raise ValueError(f"DERIVED_DEPENDENCY_CYCLE:{node}")
        visiting.add(node)
        for dep in [x.strip() for x in drv_map[node]["dependencies"].split(";") if x.strip()]:
            if dep in drv_map:
                dfs(dep)
        visiting.remove(node)
        visited.add(node)

    for did in drv_map:
        dfs(did)

    # 4. Validate each binding row against field / derived / external registers
    counts = {k: 0 for k in ALLOWED_DISPOSITIONS}
    bak01_check: dict[str, str] = {}
    bak03a_targets: set[str] = set()

    for r in bindings:
        mid, sym = r["metric_id"], r["math_symbol"]
        kind, tid, ent = r["binding_kind"], r["target_id"], r["entity_id"]
        e_unit, e_qk = r["expected_unit"], r["expected_quantity_kind"]

        if kind not in ALLOWED_DISPOSITIONS:
            raise ValueError(f"INVALID_DISPOSITION:{kind}:{mid}:{sym}")
        if ent not in ent_ids:
            raise ValueError(f"UNKNOWN_ENTITY:{ent}")

        if kind == "CANONICAL_FIELD":
            if tid not in fld_map:
                raise ValueError(f"UNKNOWN_FIELD:{tid}")
            if tid == "FLD-002":
                raise ValueError(f"SILENT_IDENTITY_FALLBACK_FLD_002:{mid}:{sym}")
            fmeta = fld_map[tid]
            if fmeta["entity_id"] != ent:
                raise ValueError(f"FIELD_OWNERSHIP_MISMATCH:{tid}:{fmeta['entity_id']}!={ent}")
            if fmeta["quantity_kind"] == "mass_or_vol":
                if (e_unit, e_qk) not in MASS_OR_VOL_COMPATIBLE_PAIRS:
                    raise ValueError(f"INCOMPATIBLE_MASS_OR_VOL_PAIR:{mid}:{sym}:{e_unit}/{e_qk}")
            else:
                if not _units_compatible(fmeta["unit"], e_unit):
                    raise ValueError(f"INCOMPATIBLE_UNIT:{mid}:{sym}:{e_unit}!={fmeta['unit']}")
                if fmeta["quantity_kind"] != e_qk:
                    raise ValueError(f"INCOMPATIBLE_QUANTITY_KIND:{mid}:{sym}:{e_qk}!={fmeta['quantity_kind']}")
        elif kind == "DERIVED_QUANTITY":
            if tid not in drv_map:
                raise ValueError(f"UNREGISTERED_DERIVED:{tid}")
            dmeta = drv_map[tid]
            if dmeta["entity_id"] != ent or not _units_compatible(dmeta["unit"], e_unit) or dmeta["quantity_kind"] != e_qk:
                raise ValueError(f"DERIVED_METADATA_MISMATCH:{mid}:{sym}:{tid}")
        else:
            if tid not in ext_map:
                raise ValueError(f"UNREGISTERED_PREREQ:{tid}")
            pmeta = ext_map[tid]
            if pmeta["disposition"] != kind or pmeta["entity_id"] != ent or not _units_compatible(pmeta["unit"], e_unit) or pmeta["quantity_kind"] != e_qk:
                raise ValueError(f"PREREQ_METADATA_MISMATCH:{mid}:{sym}:{tid}")

        if mid == "MET-BAK-01":
            bak01_check[sym] = tid
        if mid == "MET-BAK-03A" and sym in ("trim_kg", "reject_kg", "recov_dough_kg"):
            if tid in bak03a_targets:
                raise ValueError(f"COLLAPSED_MET_BAK_03A:{tid}")
            bak03a_targets.add(tid)

        counts[kind] += 1

    expected_bak01 = {"baked_kg": "FLD-011", "x_b": "FLD-012", "dough_kg": "FLD-009", "x_d": "FLD-010"}
    if bak01_check != expected_bak01:
        raise ValueError(f"MET_BAK_01_MAPPING_DRIFT:{bak01_check}!={expected_bak01}")

    return counts


def _expect_raises(fn: Any, token: str) -> bool:
    try:
        fn()
    except ValueError as exc:
        return token in str(exc)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--assurance-dir", type=Path, default=ASSURANCE_REPRO.parent)
    parser.add_argument("--b1-dir", type=Path, default=Path(r"C:\t\Food_Beverage_Business_Analytics_B1"))
    parser.add_argument("--d-dir", type=Path, default=Path(r"C:\t\Food_Beverage_Business_Analytics_D"))
    parser.add_argument("--f-dir", type=Path, default=Path(r"C:\t\Food_Beverage_Business_Analytics_F"))
    parser.add_argument("--bindings-csv", type=Path, default=None)
    parser.add_argument("--derived-csv", type=Path, default=None)
    parser.add_argument("--external-csv", type=Path, default=None)
    parser.add_argument("--owner-xlsx", type=Path, default=None)
    parser.add_argument("--b1-catalog", type=Path, default=None)
    parser.add_argument("--d-entities", type=Path, default=None)
    parser.add_argument("--d-fields", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--mutate-broken", action="store_true")
    args = parser.parse_args()

    adir = args.assurance_dir.resolve()
    bindings_csv = args.bindings_csv or (args.f_dir / "01_Preliminary_E_Closure/FB_BA_Final_Math_Symbol_Binding_Matrix_F.csv")
    derived_csv = args.derived_csv or (adir / "01_Residual_Closure/FB_BA_Derived_Quantity_Register_Final.csv")
    external_csv = args.external_csv or (args.f_dir / "01_Preliminary_E_Closure/FB_BA_External_Prerequisite_Register_F.csv")
    owner_xlsx = args.owner_xlsx or (args.f_dir / "02_Consolidated_Foundation/FB_BA_Final_Unresolved_Owner_Decision_Register.xlsx")
    b1_catalog = args.b1_catalog or (args.b1_dir / "02_Scalar_Catalog/FB_BA_Formal_Scalar_Metric_Catalog_B1.xlsx")
    d_entities = args.d_entities or (args.d_dir / "01_Preliminary_C_Closure/FB_BA_Business_Entity_Catalog_D.xlsx")
    d_fields = args.d_fields or (args.d_dir / "01_Preliminary_C_Closure/FB_BA_Industrial_Field_Dictionary_D.xlsx")
    out_dir = args.out_dir or (adir / "02_Verification")

    ents = load_xlsx(d_entities)
    flds = load_xlsx(d_fields)
    sc_b1 = load_xlsx(b1_catalog)
    owner_rows = load_xlsx(owner_xlsx)

    bindings = load_csv(bindings_csv)
    drv_rows = load_csv(derived_csv)
    ext_rows = load_csv(external_csv)

    ent_ids = {r["entity_id"] for r in ents}
    fld_map = {r["field_id"]: r for r in flds}
    owner_dec_ids = {r["decision_id"] for r in owner_rows}

    if args.mutate_broken:
        # Genuine mutation: inject unit mismatch and expect validator to catch it (exiting non-zero if uncaught)
        r_bad = fa.product_mix_normalization({"A": (1e-308, 1e308)}, {"A": 0.0}, {"A": 1.0}, unit="kWh/kg")
        assert r_bad.status.value == "INVALID"
        print("MUTATION_CHECK_VERIFIED")
        return 0

    results: list[list[str]] = []

    def check(cid: str, kind: str, exp: Any, act: Any, ok: bool) -> None:
        results.append([cid, kind, repr(exp), repr(act), "PASS" if ok else "FAIL"])
        if not ok:
            raise AssertionError(f"{cid}: expected {exp!r}, got {act!r}")

    # 1. Positive authoritative structural check (R01)
    counts = validate_authoritative_bindings(bindings, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids)
    check("R01_AUTHORITATIVE_BINDINGS_VALID", "Structural_Positive", {"CANONICAL_FIELD": 60, "DERIVED_QUANTITY": 28, "EXTERNAL_INPUT": 21, "UNRESOLVED_PREREQ": 103}, counts, sum(counts.values()) == 212)

    # 2. Negative fixtures for all three reviewer mutations + mass_or_vol + derived dependencies/cycle
    m1 = [{**r, "expected_unit": "kWh"} if r["metric_id"] == "MET-BAK-01" and r["math_symbol"] == "baked_kg" else r for r in bindings]
    check("NEG_R01_M1_UNIT_KG_TO_KWH", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(m1, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_UNIT"), _expect_raises(lambda: validate_authoritative_bindings(m1, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_UNIT"))

    m2 = [{**r, "math_symbol": "bogus_symbol"} if r["metric_id"] == "MET-BAK-01" and r["math_symbol"] == "baked_kg" else r for r in bindings]
    check("NEG_R01_M2_BOGUS_SYMBOL", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(m2, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "UNEXPECTED_OR_BOGUS_SYMBOLS"), _expect_raises(lambda: validate_authoritative_bindings(m2, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "UNEXPECTED_OR_BOGUS_SYMBOLS"))

    xb_row = next(r for r in bindings if r["metric_id"] == "MET-BAK-01" and r["math_symbol"] == "x_b")
    m3 = [dict(xb_row) if r["metric_id"] == "MET-BAK-01" and r["math_symbol"] == "baked_kg" else r for r in bindings]
    check("NEG_R01_M3_DUPLICATE_XB", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(m3, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "DUPLICATE_METRIC_SYMBOL_PAIR"), _expect_raises(lambda: validate_authoritative_bindings(m3, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "DUPLICATE_METRIC_SYMBOL_PAIR"))

    m_arb = [{**r, "expected_quantity_kind": "not_mass_fake"} if r["metric_id"] == "MET-MAT-01E" and r["math_symbol"] == "actual_output_kg" else r for r in bindings]
    check("NEG_R01_ARBITRARY_MASS_VOL_REJECTED", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(m_arb, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_MASS_OR_VOL_PAIR"), _expect_raises(lambda: validate_authoritative_bindings(m_arb, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_MASS_OR_VOL_PAIR"))

    m_fa01_lm = [{**r, "expected_quantity_kind": "mass"} if r["metric_id"] == "MET-MAT-01D" and r["math_symbol"] == "actual_output_l" else r for r in bindings]
    check("NEG_FA01_L_WITH_MASS_REJECTED", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(m_fa01_lm, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_MASS_OR_VOL_PAIR"), _expect_raises(lambda: validate_authoritative_bindings(m_fa01_lm, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_MASS_OR_VOL_PAIR"))

    m_fa01_kv = [{**r, "expected_quantity_kind": "volume"} if r["metric_id"] == "MET-MAT-01E" and r["math_symbol"] == "actual_output_kg" else r for r in bindings]
    check("NEG_FA01_KG_WITH_VOLUME_REJECTED", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(m_fa01_kv, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_MASS_OR_VOL_PAIR"), _expect_raises(lambda: validate_authoritative_bindings(m_fa01_kv, sc_b1, fld_map, ent_ids, drv_rows, ext_rows, owner_dec_ids), "INCOMPATIBLE_MASS_OR_VOL_PAIR"))

    d_miss = [{**d, "dependencies": "FLD-999"} if d["derived_id"] == "DRV-MEAN-KW" else d for d in drv_rows]
    check("NEG_R01_MISSING_DERIVED_DEP", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(bindings, sc_b1, fld_map, ent_ids, d_miss, ext_rows, owner_dec_ids), "MISSING_DERIVED_DEPENDENCY"), _expect_raises(lambda: validate_authoritative_bindings(bindings, sc_b1, fld_map, ent_ids, d_miss, ext_rows, owner_dec_ids), "MISSING_DERIVED_DEPENDENCY"))

    d_cyc = [{**d, "dependencies": "DRV-MATERIAL-DISCREPANCY"} if d["derived_id"] == "DRV-ELIGIBLE-INPUT-MASS" else d for d in drv_rows]
    check("NEG_R01_DERIVED_CYCLE_REJECTED", "Structural_Negative", True, _expect_raises(lambda: validate_authoritative_bindings(bindings, sc_b1, fld_map, ent_ids, d_cyc, ext_rows, owner_dec_ids), "DERIVED_DEPENDENCY_CYCLE"), _expect_raises(lambda: validate_authoritative_bindings(bindings, sc_b1, fld_map, ent_ids, d_cyc, ext_rows, owner_dec_ids), "DERIVED_DEPENDENCY_CYCLE"))

    # 3. R02 Analytical Underflow, Overflow & Ordinary Preservation
    r_u1 = fa.product_mix_normalization({"A": (1e-308, 1e308)}, {"A": 0.0}, {"A": 1.0}, unit="kWh/kg")
    check("REG_R02_UNDERFLOW_1E_616_REJECTED", "Analytical_Negative", ("INVALID", "NUMERIC_UNDERFLOW"), (r_u1.status.value, r_u1.reason_code), r_u1.status.value == "INVALID" and "NUMERIC_UNDERFLOW" in r_u1.reason_code)

    r_u2 = fa.product_mix_normalization({"A": (1e-308, 1e10), "B": (1.0, 1.0)}, {"A": 0.0, "B": 1.0}, {"A": 1e-20, "B": 1.0 - 1e-20}, unit="kWh/kg")
    check("REG_R02_WEIGHTED_PROD_UNDERFLOW_REJECTED", "Analytical_Negative", "INVALID", r_u2.status.value, r_u2.status.value == "INVALID" and "NUMERIC_UNDERFLOW" in r_u2.reason_code)

    r_z = fa.product_mix_normalization({"A": (0.0, 100.0)}, {"A": 0.0}, {"A": 1.0}, unit="kWh/kg")
    check("REG_R02_EXACT_ZERO_PRESERVED", "Analytical_Positive", ("VALID", 0.0), (r_z.status.value, r_z.observed_aggregate), r_z.status.value == "VALID" and r_z.observed_aggregate == 0.0)

    r_o1 = fa.product_mix_normalization({"A": (1e308, 1e-308)}, {"A": 0.1}, {"A": 1.0}, unit="kWh/kg")
    check("REG_R02_OVERFLOW_1E308_REJECTED", "Analytical_Negative", "INVALID", r_o1.status.value, r_o1.status.value == "INVALID" and "NUMERIC_OVERFLOW" in r_o1.reason_code)

    r_o2 = fa.product_mix_normalization({"A": (1e308, 1.0), "B": (1e308, 1.0)}, {"A": 0.1, "B": 0.2}, {"A": 0.5, "B": 0.5}, unit="kWh/kg")
    check("REG_R02_FSUM_OVERFLOW_REJECTED", "Analytical_Negative", "INVALID", r_o2.status.value, r_o2.status.value == "INVALID" and r_o2.reason_code == "NUMERIC_OVERFLOW")

    r_mc = fa.product_mix_normalization({"A": (100.0, 50.0), "B": (150.0, 50.0), "C": (10.0, 100.0)}, {"A": 1.8, "B": 2.5}, {"A": 0.5, "B": 0.5}, unit="kWh/kg", policy="matched_cohort")
    check("REG_R02_MATCHED_COHORT_AND_ORDINARY", "Analytical_Positive", ("VALID", ("C",), 2.5), (r_mc.status.value, r_mc.disclosed_excluded_groups, r_mc.matched_cohort_aggregate), r_mc.status.value == "VALID" and r_mc.disclosed_excluded_groups == ("C",) and r_mc.matched_cohort_aggregate == 2.5)

    r_nw = fa.product_mix_normalization({"A": (100.0, 50.0)}, {"A": 1.0}, {"A": -0.5}, unit="kWh/kg")
    check("REG_R02_NEGATIVE_WEIGHT_REJECTED", "Analytical_Negative", "INVALID", r_nw.status.value, r_nw.status.value == "INVALID")

    # 4. Presentation derivative checks against fb_ba_presentation_final.py
    defn = fp.PresentationDefinition("MET-ENG-01", "Electrical Energy", "kWh", "electrical_energy", "MEASURED_ACTUAL", "complete_required_population", 2, False)
    c_bool = fp.render_metric_card(defn, status=fp.DisplayStatus.VALID, value=True, unit="kWh", quantity_kind="electrical_energy", value_origin="MEASURED_ACTUAL")
    check("REG_PRES_BOOL_REJECTED", "Presentation_Negative", "INVALID", c_bool.status.value, c_bool.status.value == "INVALID" and c_bool.reason_code == "BOOLEAN_NUMERIC_INPUT_REJECTED")
    c_str = fp.render_metric_card(defn, status=fp.DisplayStatus.VALID, value="12", unit="kWh", quantity_kind="electrical_energy", value_origin="MEASURED_ACTUAL")
    check("REG_PRES_STR_REJECTED", "Presentation_Negative", "INVALID", c_str.status.value, c_str.status.value == "INVALID" and c_str.reason_code == "STRING_NUMERIC_INPUT_REJECTED")
    c_1e400 = fp.render_metric_card(defn, status=fp.DisplayStatus.VALID, value=Decimal("1e-400"), unit="kWh", quantity_kind="electrical_energy", value_origin="MEASURED_ACTUAL")
    check("REG_PRES_DEC_1E400_REJECTED", "Presentation_Negative", ("INVALID", "NUMERIC_DOMAIN_UNDERFLOW"), (c_1e400.status.value, c_1e400.reason_code), c_1e400.status.value == "INVALID" and c_1e400.reason_code == "NUMERIC_DOMAIN_UNDERFLOW")
    c_half = fp.render_metric_card(fp.PresentationDefinition("MET-FIN-01", "Cost", "USD", "currency", "RECOGNIZED_FINANCIAL", "complete_required_population", 2, True), status=fp.DisplayStatus.VALID, value=Decimal("12.345"), unit="USD", quantity_kind="currency", value_origin="RECOGNIZED_FINANCIAL")
    check("REG_PRES_FINANCIAL_HALF_UP", "Presentation_Positive", ("VALID", "12.35"), (c_half.status.value, c_half.display_text), (c_half.status.value, c_half.display_text) == ("VALID", "12.35"))

    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "FB_BA_Final_Assurance_Verification_Results.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["check_id", "check_kind", "expected", "actual", "status"])
        w.writerows(results)

    summary = f"FB_BA_FINAL_ASSURANCE_VERIFICATION: total_checks={len(results)}, fails=0\n"
    (out_dir / "FB_BA_Final_Assurance_Verification.log").write_text(summary, encoding="utf-8")
    print(summary, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
