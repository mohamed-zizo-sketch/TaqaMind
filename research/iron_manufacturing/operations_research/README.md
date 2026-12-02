# Iron Manufacturing Operations Research

## Executive decision

Two decision problems have a bounded mathematical foundation. OR01.B1 allocates released scrap to mandatory orders at approved marginal rates. OR02.B1 schedules mandatory rolling jobs on eligible unrelated lines while respecting the calendar, frozen work and setup occupancy. A through E establish qualification, formulation, routing, verification and illustrative decision trade-offs. A plant still needs dated owner approvals, reconciled inputs and an independent evaluation of its operating boundaries before using either result.

| Inventory | Disposition and evidence |
|---|---|
| OR01.B1 | Mandatory transportation LP and exact scalable flow. Fixed avoidable transfer charges and separately authorized shortage change the formulation. E tests lot activation, cost preferences and finite common-plan minimax decisions. See reference/OR01_Allocation_Specification.md and Decision_support.md. |
| OR02.B1 | Nonpreemptive integer scheduling with immediate-predecessor setup. Restricted path MILP and CP-SAT share the qualified finite-grid semantics. E tests tardiness, setup, stability and fixed-plan exposure to time changes. See reference/OR02_Scheduling_Specification.md. |
| OR03 | Defer tariff and peak scheduling pending coincident demand, meter scope, tariffs and an approved batch-shifting envelope. |
| OR04 | Defer charge blending pending assays, recoveries, compatible mass basis and a metallurgy-approved recipe envelope. |
| OR05 | Defer inbound logistics pending receipt-to-inspection identity, service times and transport-specific capacity. |
| OR06 | Defer integrated planning pending linkage among heat, casting, billet stock and rolling, custody and a common decision clock. |

## Reading order and evidence

1. Read the two reference specifications for sets, domains, units, equations, infeasibility, verifier duties and variant boundaries. They preserve B's formulation; the authority and routing guide below records the later numerical corrections.
2. Authority_and_routing.md defines qualification, lifecycle, numerical authority, solver eligibility and benchmark interpretation.
3. Decision_support.md gives the E equations, verified trade-offs, regret and sensitivities. Limitations_and_owners.md governs interpretation and factory qualification.
4. Handover.md identifies shared interfaces, Iron responsibilities, sequencing and links to the accepted BA measures.
5. archives.json identifies the seven external archives by size and digest. The original D benchmark remains the historical performance record. Final Assurance supplies retained candidate artifacts and the closure supplies their corrected authority. E retains both its failed early series and final reporting protocol.

## Offline reproduction

Place the seven ZIPs named in archives.json together. From this directory use Python 3.13 and run the following in a trusted local environment. The same command succeeded with the desktop bundled Python interpreter. The wrapper uses the standard library; it invokes the reviewed archive scripts in temporary directories. It requires write access to system temporary storage and optionally to the output path. It neither calls a solver nor installs packages.

    python verification/replay.py --archives <directory-containing-seven-zips> --output replay.json

Compare the resulting successor identities, individual receipts, objective vectors and named checks with the F assurance record. The archive pins, preserved candidate contents and reviewed code are prerequisites. Replacing all three together would defeat a purely self-referential check. The original native packages and measurements remain described inside D and E. This proposed publication contains a portable evidence index and a replay route to the original artifacts. Access to those external artifacts must be arranged for any future reviewer.
