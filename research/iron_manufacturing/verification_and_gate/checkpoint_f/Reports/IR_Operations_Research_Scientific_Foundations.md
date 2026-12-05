# Operations Research scientific foundations

A forecast feature is not automatically a safe control variable. The assignments below are candidate decision categories. Equipment owner and safety procedures set feasible boundaries. Site staff must validate quality and energy limits before any later optimization experiment. All recorded process outcomes remain observations for reconciliation.

| Process | Candidate variable | Control class | Required feasible set and limitations |
| --- | --- | --- | --- |
| EAF | Assign admissible job/order to available furnace and approved slot | Directly controllable within dispatch authority | Rated capacity, grade/route qualification, ramp demand, maintenance, access and due-date constraints |
| EAF | Charge-material blend, pre-existing approved recipe choice | Conditionally controllable | Independent metallurgy approval for chemistry, grade, impurity limits and material availability. Do not infer admissible settings from statistical coefficients. |
| EAF | Incoming Fe quality, actual meter trip, prior released heel | Uncontrollable context at the decision instant | Qualify uncertainty, residual metals and instrument quality. Use bounded scenario inputs only where supported. |
| EAF | Measured tap, captured dust and active energy | Post-production observation | No predicted authorization. Keep assay/scale boundaries and active meter intervals intact. |
| Rebar | Lot sequence and assignment to already-qualified line | Directly controllable within scheduling constraints | Product demands, coil/billet stock, pass configuration, roll availability, planned maintenance and contractual due dates |
| Rebar | Approved pass/cut recipe choice and product grouping | Conditionally controllable | Engineering approval for section, grade, temperature and line limits. Operator and safety rules take priority. |
| Rebar | Incoming grade and billet defects | Uncontrollable context for a fixed lot | Preserve known upstream definitions; unexpected material changes may require separate schedule intake. |
| Rebar | Actual crop, cobble, scale, quality rejection and kWh | Post-production observation | Measure separately; do not feed released outcomes back into the same cutoff decision. |
| Scrap Yard | Assign eligible processing jobs/assets to approved time windows | Directly controllable within dispatch limits | Job and shared-feeder capacity, personnel and safety envelope, maintenance, route and demand constraints |
| Scrap Yard | Shift receiving allocation, supplier mix or sorting workflow | Conditionally controllable | Contract and supplier restrictions, verified quality policy, legal/site inspection and equipment capabilities |
| Scrap Yard | Weather, true incoming contamination and port/road mode for fixed receipt | Uncontrollable context | Mode and timing availability must be proven. ALCHIMIA associations do not quantify effect of a changed workflow. |
| Scrap Yard | Later tare, settled deductions, measured material and electricity | Post-production observation | Keep release and measurement scope separate from planning inputs. |

Before assessing an optimization objective, obtain engineering approval of decision/constraint definitions, fail-safe logic, feasible regimes and scoped outcome evidence. Use uncertainty bounds that preserve safety and quality checks. No operational recommendation, algorithm, or change to metallurgical settings is authorized here.
