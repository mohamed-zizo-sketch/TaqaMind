# FB-OR02 Mathematical Specification: Production & Shared-CIP Scheduling

## 1. Integer-Tick Scheduling & Mandatory Sanitation Constraints
For mandatory production batches $j \in B$ and unrelated lines $m \in M$ over discrete integer horizon $[0, H]$:
- Each batch $j$ is assigned to exactly one eligible line $m$, with start $S_j \ge \text{release\_tick}_j$, completion $E_j = S_j + p_{j,m} \le \min(H, \text{hard\_deadline}_j)$, and tardiness $T_j = \max(0, E_j - \text{due\_tick}_j)$.
- **Line No-Overlap & Outages**: No two batches or line outages overlap on any line $m$.
- **Directional Transitions & Immediate-Predecessor CIP**: Adjacent batches $(u, v)$ on line $m$ obey transition policy (`PERMITTED_CLEAN`, `MANDATORY_CIP` with exact `cip_dur`, or `FORBIDDEN` / `UNRESOLVED`).
- **Shared CIP Resource & Outages**: At every tick $t \in [0, H)$, active CIP intervals $\le \text{cip\_capacity}$ (with CIP outages blocking capacity).
- **Frozen Commitments**: Pre-committed batches remain pinned to their approved `(line_id, start)`.

## 2. Genuine Synthetic Multi-Objective Trade-off Fixture
- Fixture: `B1` (`due=10`, eligible `M1:4, M2:10`), `B2` (`due=6`, eligible `M1:4`); `M1` transition `A -> B` permitted, `B -> A` forbidden.
- **Plan A**: `B1` on `M1 [0,4)`, `B2` on `M1 [4,8)` -> `Total Tardiness = 2 ticks`, `Makespan = 8 ticks`.
- **Plan B**: `B2` on `M1 [0,4)`, `B1` on `M2 [0,10)` -> `Total Tardiness = 0 ticks`, `Makespan = 10 ticks`.
- Both vectors `(2, 8)` and `(0, 10)` are non-dominated within this finite synthetic fixture.

## 3. Fixed-Plan Uncertainty Verification (`U_OR02_CIP_EXT`)
- The preserved nominal schedule (`M1: B2 [0,4), B4 [4,8); M2: B1 [0,5), B3 [5,9)`, no CIP events) remains feasible under `cip_dur: 2 -> 4` with `0` tardiness and `0` absolute regret. Fixed-interval schedules are strictly distinguished from adaptive scheduling policies.
