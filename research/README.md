# TaqaMind Scientific, Business Analytics, and Operations Research Index

This directory retains active final scientific foundation, Business Analytics, Operations Research, and deep EDA reproducibility artifacts across **3 industrial sectors** (`179` active paths in `research/`, including `57` explicitly allowlisted scientific `.csv` files), consolidated from the **10** authoritative research branches.

- **Machine-Readable Provenance & Historical Recovery Index:** [provenance_index.json](provenance_index.json) locates all active artifacts alongside `132` superseded/intermediate historical research files retired from the active tree (each mapped to its immutable source commit and Git blob SHA).

## Retained Structure by Sector

| Sector | Scientific Foundation | Retained Exploratory Data Analysis (`.ipynb`) | Business Analytics & Operations Research |
| --- | --- | --- | --- |
| **Food & Beverage** | [scientific_foundation/](food_beverage/scientific_foundation/FB_Final_Scientific_Foundation_Report.md) | **7** active notebooks: `1` starter in `notebooks/food_beverage/` + `6` deep/readiness notebooks in [eda/](food_beverage/eda/) | [business_analytics/](food_beverage/business_analytics/FB_BA_Final_Scientific_and_Business_Foundation.md) · [operations_research/](food_beverage/operations_research/README.md) |
| **Iron Manufacturing** | [checkpoint_f/](iron_manufacturing/verification_and_gate/checkpoint_f/Reports/IR_R_F_Final_Research_Report.md) | **13** active notebooks: `1` starter in `notebooks/iron_manufacturing/` + `12` numbered notebooks (`01`–`12`) in [eda/](iron_manufacturing/eda/) | [business_analytics/](iron_manufacturing/business_analytics/README.md) · [operations_research/](iron_manufacturing/operations_research/README.md) |
| **Textile** | [scientific_foundation/](textile/scientific_foundation/README.md) | **0** `.ipynb` EDA notebooks exist in any accessible published remote ref (documented transparently; never fabricated) | [business_analytics/](textile/business_analytics/README.md) · [operations_research/](textile/operations_research/README.md) |

## Reproducibility & External Dataset Licensing Boundaries
- Raw industrial datasets (`06_Datasets_Raw/`, unapproved `*.csv`), third-party zip bundles, Excel workbooks, and institutional contact directories are excluded from the repository under global `*.csv` and licensing controls.
- Deep EDA notebooks (`food_beverage/eda/*.ipynb` and `iron_manufacturing/eda/*.ipynb`) retain exact original Git blob SHAs; re-executing notebooks that read raw third-party datasets requires staging those external datasets locally per each sector's licensing and dataset catalog.
