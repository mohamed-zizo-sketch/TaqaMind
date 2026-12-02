# Engineering handover

## Shared contracts and acceptance tests

Each row defines a proposed interface for future centrally governed work. Arrows specify input and output. Dependencies follow the order below. Owners must approve the open decisions before activation.

| Shared responsibility and contract | Iron authority / dependency | Failure and regression case | Deferred decision |
|---|---|---|---|
| Problem registry: version and units → typed problem specification | OR01 mandatory, OR02 rolling; planning release | Reject unknown variant; distinguish shortage from equality | Version migration |
| Qualification: observations and cutoff → accepted records plus issues | QA, stock controller, planner; registry | Missing unit or late release withholds field | Site source linkage |
| Population: independent roster + records → coverage proof | Default-deny arc policy or full expected roster | Dropping one required key must fail even after rehash | Roster issuer |
| Instance: qualified population + model → reconstructible immutable seal | Exact stock/demand or job/line calendar | Recompute after altered cost/setup; reject stale seal | Canonical encoding version |
| Numeric policy: quantity kinds and precision → scale or bounded LP policy | Mass basis and integer ticks | Reject overflow, Boolean, nonfinite value and tiny-demand erasure | Local reporting precision |
| Solver routing: formulation, policy, size → eligible adapter set | Connectivity vs fixed charge vs succession | Reject flow for setup or activation variables | Supported adapter versions |
| Resource policy: model dimensions and budget → scoped admission | Job horizon, arc density; routing | Reject excessive path graph; record timeout and incumbent separately | OS limits and stage deadline |
| Execution authorization: frozen protocol + seal + config → pre-grant | Approved objectives, reference and scenarios | Reject changed seed, solver, policy, time or reused foreign identity | Identity, expiry and replay protection |
| Extraction: native result and grant → lossless rows, bound, status | Lot-order rows or line/start/finish rows | Timeout with native incumbent but invalid solution flag | Adapter termination coverage |
| Independent verification: rows + instance → residuals and disposition | Original-unit balances, immediate setup and disjoint occupancy | Wrong demand or frozen start invalidates candidate | Independent verifier governance |
| Receipt: verification and native status → immutable result identity | Original candidate and release revision | Reject replacement even with internally consistent replacement hashes | Retention and external trust anchor |
| Objective vector: formula version + verified rows → original units | Cost, active lots, tardiness, setup | Reject incompatible dimension or reference | Owner priority and scale |
| Scenario overlay: frozen parent + approved delta → child instance and seal | Stock, prices, releases, calendars | Changed metadata with unchanged required model must fail | Who can authorize scenarios |
| Pareto comparison: comparable vectors → dominance and completeness scope | Same problem, population and objective versions | Tied rows and a missing non-dominated point | Frontier sampling budget |
| Sensitivity: labeled perturbations or LP basis → bounded responses | Eligible capacities, demand and due dates | Degenerate LP dual vs one-sided slopes | Admissible local perturbations |
| Robustness: common plan + uncertainty set → scenario feasibility and worst criterion | Fixed allocations, no implicit recourse | Independent reoptimization cannot prove shared-plan feasibility | Scope of uncertainty set |
| Decision stability: approved base and scenario plan → comparable movement | Allocation L1 or start shift plus line change | Infeasible baseline has no finite regret | Disruption weights |
| Result lifecycle: receipts, revisions, owner decisions → reviewed/withdrawn history | Planning, QA and operations sign-off | Withdraw stale release while preserving old receipt | Persistence and retention authority |

## Central implementation sequence

1. Agree shared versioned schemas for quantity kinds, event cutoffs, independent roster, canonical instances, issues and original-unit residuals. Iron extension contracts define eligibility, inventory accounting, rolling transitions and freezes. Obtain sample factory dictionaries and signed examples.
2. Introduce reviewed verifier interfaces and portable conformance fixtures before exposing adapters. Keep qualification, feasibility and optimality as distinct result properties. Migrate older representations explicitly.
3. Route only eligible problems to versioned adapters. Define budget scope, cancellation, termination coverage and lossless extraction. Test negative cases as well as tiny reference optima.
4. Design pre-execution authority, append-only receipts, retention and revocation with Central Core owners. Specify persistence requirements for full candidate rows, lineage, authority snapshots and review decisions. Technology selection and application APIs remain deferred.
5. Add versioned objective and scenario APIs, followed by decision-support presentation after original-unit verification. Gate factory trials on the owner register, matched historical event populations, operational review and an agreed rollback procedure. WP10 remains centrally owned.

## Iron Business Analytics bridge

Use the pinned BA parent's Entities.md, Operations_research_handoff.md, Result_contract.md, Metric_specifications.md and drilldown specification. Existing definitions retain their grain and eligibility.

| Input or output | BA handover and display | Owner and qualification |
|---|---|---|
| Released lot and delivery commitment | Link custody, receipt, inspection, held/reserved balances and frozen demand. Dashboard shows coverage and short capacity by approved arc. Drill to source release and expiry. | Receiving QA, inventory and planning. S07.MASS or receipt mass alone cannot release stock. |
| Rolling job and schedule | Link frozen plan revision, line and event/calendar keys. Compare planned sequence, late jobs, setup and disruption in ticks. Keep proposed tardiness distinct from realized P07.ADHERENCE. | Mill planner approves times, exceptions and initial state. Acquire eligibility, setup occupancy and freeze revisions. |
| Marginal rates and hypothetical scenarios | Show per-arc basis, approval window, units, scales and differences between two feasible decisions. Preserve restricted controller-level data in drilldown. | Finance approves avoidable costs and effective currency; no inferred savings. |
| Verified decision alternatives | Show feasibility issues, original objective vector, native bound, receipt, review status and scenario parent. Separate fixed-plan and reoptimized views. | Operations approves recommendation release. Only authorized viewers see underlying commercial data. |
| Energy, quality, uptake or savings | Existing BA measures remain descriptive at their own event boundaries. No energy or cost saving follows from setup ticks alone. | Separate measured events and a valid comparison design required. |
