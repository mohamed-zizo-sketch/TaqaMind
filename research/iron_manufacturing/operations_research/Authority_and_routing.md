# Data, numerical authority and solver routing

## Qualification and trust

At the decision cutoff fix the site, UTC origin/local calendar revision, data source and release revision for every expected entity. Compare observed records with a separately issued population of lots, stock components, eligible arcs and orders, or jobs, eligible lines, transitions, calendars and freezes. A compact eligibility roster needs an explicit default-deny rule. Reject missing required identities, unknown transitions, conflicting effective revisions and ambiguous units. Distinguish measured stock from QA release and reservation accounting. Net available mass must exclude quarantines and commitments once. Demand carries its planning owner's authority. A missing setup remains unknown. Resolve local clock overlaps and nonexistent times before converting to integer ticks.

Canonicalize ordered typed values without lossy conversion. Bind the reviewed population, frozen snapshot, mathematical model and executable semantics. Each hypothetical overlay names its authorized parent, field, key, original/proposed value, unit, source and scenario resolution. Apply it to a copy and reconstruct the resulting mathematics. Preserve measured, synthetic and hypothetical origin labels. A matching hash establishes content equality. Independent roster ownership and decision-time approval establish permission to use it.

## Lifecycle and failure semantics

Qualification → roster reconciliation → canonical reconstruction → authorized scenario and objective → eligible solver/policy → frozen protocol → pre-run grant → native termination → candidate extraction → independent verification → bound receipt → decision analysis → independent review. A historical D grant binds one of 29 reviewed stored candidates. An E pre-grant precedes the unknown candidate and binds a trial, seal, program version, reference, objective, solver, threads, seed, numerical policy and per-stage limit. Its result receipt binds the candidate and status afterwards. These catalogs assume trusted reviewed source and external pins. They do not establish operator authentication, revocation or unique invocation across machines.

Distinguish unqualified input, unsupported formulation, prohibited numerics, resource rejection, native infeasibility, timeout with/without incumbent, verified feasible point, native optimality and independent finite-domain proof. Preserve native status and any available dual bound or gap. Check every approved decision and all original-unit constraints before exposing an incumbent. Record withdrawal or supersession if later authority fails. Escalate uncertainty in an owner decision instead of relaxing constraints.

## Numerical routing

For rational mass data, K is the LCM of reduced mass denominators. L scales per-tick cost c/K exactly to integers. Verify physical residuals after reversing both scales. Check node balance, each coefficient, total flow times cost and accumulated objective before integer conversion; B's bounded graph policy uses one-quarter signed-int64 headroom and accounts for node count. Refuse unsafe scales. Exact policy has zero feasibility and objective tolerance. A verified integral candidate from a floating-point MILP backend is an original-unit statement, not proof that its native search used rational arithmetic.

D closure's continuous policy caps each absolute feasibility tolerance and its absolute and relative objective terms at 1e−6, with a 1/1000 relative guard for tiny nonzero demand. Use the policy bound to the specific execution and original units. E's separate LP development/reporting fixture uses an absolute 1e−7 check. Never select a more permissive policy after inspecting a candidate. Reject Boolean numerics, nonfinite values and malformed identifiers. Preserve authoritative decimal lexemes and bounded fractions before scaling. Exact ticks, freeze identities and eligibility do not have continuous tolerances.

| Formulation | Routing rule | Independent assurance |
|---|---|---|
| Mandatory transshipment | SimpleMinCostFlow on exactly scalable linear arcs; continuous HiGHS LP or GLOP only after numerical admission | Check original arcs, stock and demand; recompute cost. Integral extreme-point existence concerns the network domain. |
| Avoidable fixed charge / lot activation | Binary MILP with valid physical linking bounds; per-arc fee differs from per-lot activation | Verify positive movement and recompute charged activations. E unit-grid example uses exact extraction. |
| Approved shortfall | Separate service-first LP, noneligible shortage fixed to zero; cost second | Reconcile served plus shortage to each order and verify both objective levels. |
| Mandatory rolling | CP-SAT with eligible optional intervals, line succession and occupied setup; finite path MILP only when its grid and arc count pass admission | Recover the ordered line path, setup occupation, releases, hard dates, outages, frozen assignments, and tardiness from actual rows. |
| Multiple objectives or coupled scenarios | Recheck integer/discrete structure, stage limits, objective scalings and common-plan constraints | Original vector and budget first, then hierarchy, dominance or regret. A feasible point alone cannot certify a frontier. |

## Historical benchmark interpretation

D's raw benchmark ledger contains 14 development, 147 frozen reporting and two variant runs. Across all 163 attempts there were 128 optimal, seven infeasible, 14 time limits without an incumbent, six with an incumbent, seven model-size rejections and one numerical-domain rejection. The preserved 29 replayable candidates are a selected population; the complete ledger also contains runs without replay artifacts. The corrected successor authority rechecks candidate mathematics without replacing a historical solver status, time or bound.

In the D 500×500 sparse cell (three repeats), exact base flow had reported native solve 9.8309 ms and end-to-end 536.4686 ms; pruned HiGHS LP had 38.8172 ms and 522.7358 ms end-to-end. Both reported objective 7011 SCU. Startup, construction, extraction and verification affect that ordering. Consult the original cell summary for aggregation and precise values. D sampled the process tree; E sampled the immediate child. Neither constitutes a hard memory limit. Preserve stage and worker versus external process clocks, timeouts and bound origin; do not compare different thread regimes or infer factory throughput.
