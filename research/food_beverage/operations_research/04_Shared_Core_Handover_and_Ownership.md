# Shared Optimization Core Handover & Ownership Register

## 1. Shared Optimization Core vs Food & Beverage Domain Responsibilities

| Capability | Target Layer | Rationale |
|---|---|---|
| Canonical instance identity (`SHA-256` payload sealing) | **Shared Core** | Domain-agnostic immutability & digest verification |
| Pre-execution authorization (`FrozenProtocolSpec`, `PreExecutionAuthorization`) | **Shared Core** | Uniform protocol/trial/budget/seed governance |
| Native solver adapter interfaces & effective config capture | **Shared Core** | Unified HiGHS, GLOP, MinCostFlow, CP-SAT wrappers |
| Execution captures & receipts (`CapturedNativeExecution`, `ExecutionResultReceipt`) | **Shared Core** | Auditable provenance & candidate digest binding |
| Numerical policy enforcement (`EXACT` vs `LP_TOL` vs `INT_TICKS`) | **Shared Core** | Prevents caller tolerance bypass across sectors |
| Multi-objective, sensitivity & uncertainty/regret orchestration | **Shared Core** | Reusable Pareto, epsilon-constraint, and minimax drivers |
| Ingredient eligibility, quality release, quarantine, expiry, FEFO, mass/volume | **Food & Beverage** | Sector-specific food safety & inventory physics |
| Recipe approval, `max_lots`, directional CIP transitions, shared CIP capacity | **Food & Beverage** | Sector-specific sanitation & batch traceability rules |

## 2. Industrial Owner-Decision Register (Pending Production Authorization)
1. **Quality Assurance**: Approves `quality_release`, `quarantined`, `expiry_tick`, and FEFO enforcement policy.
2. **R&D / Formulation**: Approves `recipe_version_approved` and `approved_substitutions`.
3. **Sanitation / Food Safety**: Approves `MANDATORY_CIP` / `FORBIDDEN` transition matrices, `cip_dur`, and `cip_capacity`.
4. **Production Planning & Finance**: Approves `due_tick`, `frozen_commitments`, `marginal_cost_approved`, and multi-objective preference weights/budgets.
