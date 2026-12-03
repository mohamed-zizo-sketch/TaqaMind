# 05 — Shared Optimization Core Handover, DB-R/BE-R Coordination & Scientific Limits

- **Unified Shared Optimization Core:** Reconciled with Iron OR (`d0b5349e`) and Food OR (`b6318168`) — ONE shared engine owns canonical instance sealing, numerical policies, solver adapters, pre-execution authorization, independent verification, and append-only receipts; Textile extension owns Weaving length vs Knitting mass physics, yarn BOM, machine compatibility, and warp/gauge setup semantics. Production interfaces remain **unfrozen**.
- **DB-R (Khaled) & BE-R (Mohamed Mansour):** Strict separation between Backend application job identity (async job status, RBAC, UI polling) and Shared Optimization Core authoritative `execution_attempt_id` + append-only `receipt_id` ([TX_OR_EF_Shared_Core_and_DB_Backend_Handover.csv](tables/TX_OR_EF_Shared_Core_and_DB_Backend_Handover.csv)).
- **Preserved Scientific & Economic Limits ([TX_OR_EF_Scientific_and_Economic_Limitations_Register.csv](tables/TX_OR_EF_Scientific_and_Economic_Limitations_Register.csv)):**
  - All 4 Textile ML tasks remain `NOT_QUALIFIED` (Weaving/Knitting Waste: `SCIENTIFIC_MODELABILITY_DEFERRED`; Weaving/Knitting Energy: `COLLECTION_MODE_ONLY`).
  - All 4 canonical contract fingerprints and all 13 owner decisions (`D-TX-01..05`, `D-TX-BA-01..05`, `D-TX-OR-01..03`) remain preserved and unresolved.
  - Formal spec coverage (`P01`/`P02`), executable verifier coverage, native HiGHS adapter coverage, synthetic experimental evidence, and industrial qualification are strictly separated.
