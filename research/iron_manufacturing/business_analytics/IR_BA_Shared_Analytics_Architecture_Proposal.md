# Shared architecture and engineering handoff

| Proposed component | Trusted inputs → output | Validation, failure and regression gate |
|---|---|---|
| Identity and scope | Authenticated site and task, canonical event and version keys → scoped roster | Reject cross-tenant/task collisions, overlapping revisions and missing independent populations. Test repeated IDs and one-to-many joins. |
| Quantity and aggregation | Approved quantity kinds, canonical conversion, contributing facts → scoped sum, ratio or weighted mean | Require disjoint grain and compatible numerator/exposure. Test incompatible units, empty roster, zero, missing and signed adjustments. |
| Intervals and temporal summaries | Effective topology, released revision and calendar → aligned interval totals, coincident peak and as-of summaries | Reject overlap or ambiguous local time. Preserve gaps and historical integrity warnings. Test late releases and partial meter coverage. |
| Comparison and statistical summaries | Frozen comparable cohorts, common units and weights → distribution, change and normalized result | Display common support and assumptions. Test composition reversal, empty strata and unmatched periods. |
| Financial arithmetic | Authorized ledger, effective currency/rate, quantity and approved pool → recognized or estimated cost | Reject double-counted postings, mixed currencies and unapproved valuation. Test usage, demand, fixed, quantity, price and interaction reconciliation. |
| Scenario evaluation | Versioned baseline, named inputs and fixed assumptions → hypothetical result and sensitivity | Isolate scenario purpose, validate domains and units, retain baseline and scenario lineage. Test zero denominators and hypothetical pricing. |
| Prediction monitoring | Core response proof, observation, actual revision and frozen roster → stage counts and matched errors | Validate success, purpose, event uniqueness and time; exclude what-if and failed responses. Test pending and corrected actuals. |
| Result, readiness and reporting | Approved metric definition, authority, scope and as-of → displayable result and evidence envelope | Enforce F coverage, canonical label, timestamp and precision gates. Expose limits, missing facts and historical warnings. Test error paths and legitimate observed-cohort values. |

## Core boundary

The WP09 read-only receipt pinned to 30fe6aa64c1cbf48342ebdcac25fc64b427e4a6f identifies prediction and training registry interfaces and workflow orchestration documentation. Core supplies model/artifact identity, prediction provenance and governed lifecycle. A durable input observation can exist after failed scoring. The application resolves authenticated actor and scope; Iron supplies approved mapping. WP07/WP08 control training, protected evaluation, promotion and active generation. Analytics may consume qualified lineage and report outcomes. Each promotion and activation decision remains with the existing lifecycle authority. WP10 integration into Iron is pending.

## Ordered proposals for centralized review

| Requirement | Phase and responsible component | Dependency and acceptance evidence |
|---|---|---|
| BA-H01 | WP10 · Identity and authority adapter | Central authorization and Textile readiness. Verify scoped Core identity, version, artifact and proof round-trip. |
| BA-H02 | WP11 · Waste definitions | Domain and factory sign-off on heat/lot/receipt reconciliations. Test measured versus adjusted mass and recovery handling at each scoped grain. |
| BA-H03 | WP12 · Active electrical boundary | Meter owner approves required topology and interval roster. Verify partials, allocation, dimensional consistency and callback compatibility before enabling integration. |
| BA-H04 | Future shared analytics · Primitives | Approved result and population contracts. Replay B–F against proposed shared implementation, including all negative tests. |
| BA-H05 | Future domain and finance adapters | H01–H04, local physical and accounting protocols. Reconcile classifications and posting totals against independent owner records. |
| BA-H06 | Future persistence | Canonical keys, expected rosters, release history, confidentiality. Exercise fan-out, cross-scope collisions, effective intervals and as-of reconstruction. |
| BA-H07 | Future application · Reporting and scenarios | Qualified service results and approved actor scope. Verify localized origin, units, drill-down, scenario isolation and accessible status. |
| BA-H08 | Industrial validation | Paired measured facts, approved local protocols and independent review. Reconcile historical reproductions, unresolved decisions and signed site acceptance. |

Final_responsibilities.csv and Final_OR_handoff.csv identify candidate shared patterns and domain-specific owners. Central architecture governs shared mathematics and identity. Iron governs scientific process definitions. Factory configuration selects boundaries, measurement authorities sign source facts, Finance owns recognition and application owners control disclosure. OR would own the separate prescriptive model. Separate controllable decision variables from exogenous inputs, capacity constraints, initial inventories, objective coefficients and monitoring/validation quantities; every future parameter requires approved units, interval, origin and uncertainty. Compare requirements with Food & Beverage and Textile during central review.
