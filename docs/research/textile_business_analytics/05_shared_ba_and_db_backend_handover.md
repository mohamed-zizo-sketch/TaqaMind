# 05 — Shared BA Core Handover & DB-R / Backend Coordination

## 1. Unified Shared BA Core Handover (Reconciled with Iron & Food BA)

Full cross-sector mapping: [TX_BA_DEF_Cross_Sector_Reuse_Matrix.csv](tables/TX_BA_DEF_Cross_Sector_Reuse_Matrix.csv). No separate Textile analytics engine is authorized, and final Shared BA interfaces remain unfrozen pending central architecture review.

- **Shared BA Core Responsibilities:** Immutable metric registry & versioning, symbol binding validation, unit-aware arithmetic & homogeneous-compatibility guards, versioned financial parameter governance, non-overlapping reporting population management, observation-level aggregation & dual coverage (`row_coverage_pct` + `quantity_coverage_pct`), per-symbol provenance (`input_origin_map`), positive-allowlist presentation gating, isolated scenario evaluation, and historical reproducibility.
- **Textile Sector-Specific Definitions:** Weaving/Knitting waste & recovery lifecycles, fabric-state (`grey` vs `finished`) GSM/width conversion rules (`D-TX-04`), air-jet compressed-air boundary & allocation rules (`D-TX-03`), ISO 1144 / Munden `cm` tightness physics, and Textile KPI specifications.

## 2. Consolidated `DB-R` (Khaled) & `BE-R` (Mohamed Mansour) Coordination

Full register: [TX_BA_DEF_DB_and_Backend_Coordination_Register.csv](tables/TX_BA_DEF_DB_and_Backend_Coordination_Register.csv).
- **Logical Entities != Physical Tables:** All `21` conceptual entities (including `PublicProxyRecord` and `N:1` `ProductionObservation`) are logical specifications only; final PostgreSQL schemas, constraints, indexes, HTTP routes, and DTOs remain subject to `DB-R` and `BE-R` coordination.
- **Authoritative Historical Calculation Records vs Recalculable Dashboard Views:** Persist period-close KPIs and approved financial ledgers as immutable snapshots binding `(result_id, metric_id, metric_version, population_id, financial_parameter_set_id, approval_ref, input_origin_map, coverage_metadata, presentation_class, limitations)` separately from live recalculable exploratory views.
