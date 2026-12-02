"""Portable bounded raw-to-derived physical verification on Knitting inputs (E-R02 / F-R03).

Separates:
  1. Unambiguous simple single-ply Ne/1 + single-feeder stitch population (full-string match).
  2. Complex multi-component yarn strings with a leading Ne/1 prefix + single-feeder stitch
     (explicitly labeled first-component-only; NOT verification of complete yarn composition).

Uses declared numerical comparison tolerances (rtol=2e-2, atol=0.1 tex; rtol=2e-2, atol=0.05 TF)
rather than claiming bit-for-bit equality. Preserves all 5,150 Excel date-corrupted yarn counts
untouched and records the 10 Lot representation mismatches without claiming complete row identity.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from research_config import get_raw_data_root

FULL_SINGLE_PLY_NE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*/\s*1\s*$")
PREFIX_SINGLE_PLY_NE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*/\s*1\b")
SINGLE_STITCH_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*$")

TEX_RTOL = 2e-2
TEX_ATOL = 0.1
TF_RTOL = 2e-2
TF_ATOL = 0.05


def _evaluate_subset(
    mask: pd.Series,
    ne_s: pd.Series,
    st_s: pd.Series,
    kc: pd.DataFrame,
    *,
    scope_label: str,
) -> dict[str, Any]:
    recon_tex = 590.5 / ne_s[mask]
    recon_tf_cm = np.sqrt(recon_tex) / (st_s[mask] / 10.0)
    recon_tf_mm = np.sqrt(recon_tex) / st_s[mask]

    auth_tex = pd.to_numeric(kc.loc[mask, "yarn_count_tex_1"], errors="coerce")
    auth_tf = pd.to_numeric(kc.loc[mask, "tightness_factor"], errors="coerce")

    return {
        "scope_label": scope_label,
        "row_count": int(mask.sum()),
        "comparison_tolerances": {
            "tex": {"rtol": TEX_RTOL, "atol": TEX_ATOL},
            "tightness_factor": {"rtol": TF_RTOL, "atol": TF_ATOL},
            "note": "Tolerance-based numerical matching; not bit-for-bit equality.",
        },
        "independent_tex_590_5_over_ne_matches_author_tex_1": int(
            np.isclose(recon_tex, auth_tex, rtol=TEX_RTOL, atol=TEX_ATOL).sum()
        ),
        "independent_tf_mm_matches_author_tf": int(
            np.isclose(recon_tf_mm, auth_tf, rtol=TF_RTOL, atol=TF_ATOL).sum()
        ),
        "independent_tf_cm_taqamind_convention_matches_author_tf": int(
            np.isclose(recon_tf_cm, auth_tf, rtol=TF_RTOL, atol=TF_ATOL).sum()
        ),
    }


def run_bounded_physical_verification(raw_root: Path | None = None) -> dict[str, Any]:
    base = raw_root if raw_root is not None else get_raw_data_root()
    kx = pd.read_excel(base / "DS-TX-003" / "raw_data_production_reports_20222.xlsx")
    kc = pd.read_csv(
        base / "DS-TX-003" / "knitting_dataset.csv", encoding="cp1252", low_memory=False
    )

    lot_x = kx["Lot"].fillna("").astype(str).str.strip()
    lot_c = kc["Lot"].fillna("").astype(str).str.strip()
    mismatch_idx = kx.index[lot_x != lot_c].tolist()
    lot_mismatch_examples = [
        {"row_idx": int(i), "xlsx_lot": lot_x.iloc[i], "csv_lot": lot_c.iloc[i]}
        for i in mismatch_idx[:10]
    ]

    is_dt = kx["Yarn Count"].apply(lambda v: isinstance(v, datetime))
    is_na = kx["Yarn Count"].isna()

    ne_full_vals: list[float | None] = []
    ne_complex_vals: list[float | None] = []
    st_vals: list[float | None] = []
    complex_raw_strings: list[str] = []

    for _, row in kx.iterrows():
        yv = row["Yarn Count"]
        sv = row["Stich"]
        st_parsed: float | None = None
        if pd.notna(sv):
            m_st = SINGLE_STITCH_RE.match(str(sv).replace("\xa0", " ").strip())
            if m_st:
                st_parsed = float(m_st.group(1))
        st_vals.append(st_parsed)

        ne_full: float | None = None
        ne_cplx: float | None = None
        if not isinstance(yv, datetime) and pd.notna(yv):
            raw_s = str(yv).replace("\xa0", " ").strip()
            m_full = FULL_SINGLE_PLY_NE_RE.match(raw_s)
            if m_full:
                ne_full = float(m_full.group(1))
            else:
                m_pref = PREFIX_SINGLE_PLY_NE_RE.match(raw_s)
                if m_pref:
                    ne_cplx = float(m_pref.group(1))
                    if st_parsed is not None and st_parsed > 0:
                        complex_raw_strings.append(raw_s)
        ne_full_vals.append(ne_full)
        ne_complex_vals.append(ne_cplx)

    st_s = pd.Series(st_vals, dtype="float64")
    ne_full_s = pd.Series(ne_full_vals, dtype="float64")
    ne_cplx_s = pd.Series(ne_complex_vals, dtype="float64")

    simple_mask = ne_full_s.notna() & st_s.notna() & (ne_full_s > 0) & (st_s > 0)
    complex_mask = ne_cplx_s.notna() & st_s.notna() & (ne_cplx_s > 0) & (st_s > 0)

    simple_res = _evaluate_subset(
        simple_mask,
        ne_full_s,
        st_s,
        kc,
        scope_label="UNAMBIGUOUS_FULL_STRING_SINGLE_PLY_NE_1_AND_SINGLE_STITCH",
    )
    complex_res = _evaluate_subset(
        complex_mask,
        ne_cplx_s,
        st_s,
        kc,
        scope_label=("COMPLEX_MULTI_COMPONENT_FIRST_COMPONENT_ONLY_NOT_COMPLETE_YARN_COMPOSITION"),
    )

    return {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "total_rows": int(len(kx)),
        "row_alignment_limitation": (
            "Row-order alignment does NOT establish complete raw-to-processed row identity; "
            "10 Lot representation mismatches persist between raw XLSX and author CSV."
        ),
        "row_alignment_lot_mismatch_count": len(mismatch_idx),
        "lot_mismatch_examples": lot_mismatch_examples,
        "english_cotton_count_assumptions": (
            "Uses ISO 1144 English cotton count conversion tex = 590.5 / Ne assuming cotton "
            "system Ne/1 single-ply yarn where resultant tex equals single-yarn tex. Does not "
            "independently verify fiber blend or complete multi-component yarn composition."
        ),
        "tightness_factor_convention_note": (
            "Publisher CSV uses sqrt(tex) / stitch_mm (mm convention), which is exactly 10x "
            "smaller than TaqaMind's accepted cm convention sqrt(tex) / stitch_cm."
        ),
        "yarn_count_populations": {
            "excel_date_corrupted_unverifiable_preserved_untouched": int(is_dt.sum()),
            "raw_missing_unverifiable": int(is_na.sum()),
            "non_null_non_date_corrupted": int((~is_dt & ~is_na).sum()),
            "unambiguous_simple_single_ply_ne_1_and_single_stitch": int(simple_mask.sum()),
            "complex_multi_component_ne_1_prefix_and_single_stitch": int(complex_mask.sum()),
            "remaining_multi_feeder_or_other_non_date_rows": int(
                (~is_dt & ~is_na & ~simple_mask & ~complex_mask).sum()
            ),
        },
        "complex_subset_raw_string_counts": dict(Counter(complex_raw_strings).most_common()),
        "unambiguous_single_ply_reconstruction": simple_res,
        "complex_first_component_reconstruction": complex_res,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run bounded Knitting physical verification.")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path.")
    args = parser.parse_args()

    payload = run_bounded_physical_verification()
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    s = payload["unambiguous_single_ply_reconstruction"]
    c = payload["complex_first_component_reconstruction"]
    print(
        "BOUNDED_PHYSICAL_VERIFICATION_OK "
        f"(simple={s['row_count']}, "
        f"simple_tex_match={s['independent_tex_590_5_over_ne_matches_author_tex_1']}, "
        f"complex_first_comp={c['row_count']})"
    )


if __name__ == "__main__":
    main()
