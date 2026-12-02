"""Verify CSV structural/schema consistency and publication markdown reference resolution."""

from __future__ import annotations

import re

import pandas as pd
from research_config import get_publication_root

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def main() -> None:
    pub = get_publication_root()

    # 1. Verify all 6 templates match the 110-entry semantically qualified field dictionary
    dict_df = pd.read_csv(pub / "tables" / "TX_R_F_Semantically_Qualified_Field_Dictionary.csv")
    assert len(dict_df) == 110, f"Expected 110 dictionary entries, got {len(dict_df)}"

    tpl_dir = pub / "templates"
    tpl_files = sorted(tpl_dir.glob("TPL_*.csv"))
    assert len(tpl_files) == 6, f"Expected 6 templates, got {len(tpl_files)}"
    total_cols = 0
    for tf in tpl_files:
        df = pd.read_csv(tf)
        total_cols += len(df.columns)
        sub = dict_df[dict_df["template_file"] == tf.name]
        assert list(sub["field_name"]) == list(df.columns), (
            f"Column mismatch between {tf.name} and field dictionary."
        )
    assert total_cols == 110, f"Expected 110 template columns, got {total_cols}"

    # 2. Verify register row counts
    gaps_df = pd.read_csv(pub / "tables" / "TX_R_F_Contract_Fields_Not_In_Templates.csv")
    assert len(gaps_df) == 22, f"Expected 22 contract gap entries, got {len(gaps_df)}"

    tasks_df = pd.read_csv(pub / "tables" / "TX_R_F_Final_Four_Task_Modelability_Matrix.csv")
    assert len(tasks_df) == 4, f"Expected 4 task modelability entries, got {len(tasks_df)}"

    ds_df = pd.read_csv(
        pub / "tables" / "TX_R_F_Final_Dataset_Qualification_and_Limitations_Register.csv"
    )
    assert len(ds_df) == 4, f"Expected 4 dataset qualification entries, got {len(ds_df)}"

    hist_df = pd.read_csv(pub / "tables" / "TX_R_F_Historical_Archive_Identity_Register.csv")
    assert len(hist_df) == 8, f"Expected 8 historical archive entries, got {len(hist_df)}"

    # 3. Verify all relative markdown links resolve inside publication directory
    md_files = sorted(pub.rglob("*.md"))
    checked_links = 0
    for mf in md_files:
        text = mf.read_text(encoding="utf-8")
        for target in LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (mf.parent / target.split("#")[0]).resolve()
            assert resolved.exists(), f"Broken link in {mf.name}: {target}"
            checked_links += 1

    print(
        f"PUBLICATION_CONSISTENCY_OK (templates=6, dict=110, gaps=22, "
        f"tasks=4, archives=8, md_links_checked={checked_links})"
    )


if __name__ == "__main__":
    main()
