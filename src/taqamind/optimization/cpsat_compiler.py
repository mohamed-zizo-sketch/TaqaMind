"""Deterministic integer-tick interval compilation for CP-SAT scheduling (OR-WP05-B).

Pure-Python compiler with zero runtime dependency on `ortools`. Enforces strict
INT_TICKS_V1 numerical authority, exact integer bounds, mandatory constraint
coverage, and deterministic sorted ordering across Iron OR02.B1, Food FB-OR02,
and Textile TX-OR-P02.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .compiler import CompilationError
from .contracts import (
    MathFamily,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationInstance,
    RequestAdmissionStatus,
    ScenarioDefinition,
)
from .execution_contracts import CompiledSchedulingIntervalModel
from .numerical import NumericalValidationError, validate_integer_tick
from .registry import OptimizationRegistry
from .scheduling_verifier import SCHEDULING_OBJECTIVE_UNITS, SUPPORTED_SCHEDULING_CONSTRAINTS
from .validation import (
    normalize_outage_windows,
    resolve_seq_setup_ticks,
    validate_instance_admission,
)

MAX_CPSAT_JOBS = 200
MAX_CPSAT_MACHINES = 50
MAX_CPSAT_TICK = 10**9
MAX_CPSAT_AGGREGATE_OBJ = 10**12
# OR-WP05B-R03: Explicit preconstruction structural limits preventing quadratic O(M*J^2) blowup
MAX_CPSAT_CIRCUIT_ARCS = 25_000
MAX_CPSAT_VARIABLES = 50_000
MAX_CPSAT_INTERVALS = 25_000
MAX_CPSAT_CONSTRAINTS = 60_000


def _req_int_tick(val: Any, name: str, *, allow_zero: bool = True) -> int:
    try:
        iv = validate_integer_tick(val, field_name=name, allow_zero=allow_zero)
    except NumericalValidationError as exc:
        raise CompilationError("NUMERICAL_REJECTION", str(exc)) from exc
    if iv > MAX_CPSAT_TICK:
        raise CompilationError(
            "NUMERICAL_MAGNITUDE_EXCEEDED",
            f"{name}={iv} exceeds MAX_CPSAT_TICK ({MAX_CPSAT_TICK}).",
        )
    return iv


def compile_scheduling_cpsat_model(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    objective_spec: ObjectiveSpecification,
    *,
    objective_caps: Mapping[str, int] | None = None,
    objective_floors: Mapping[str, int] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> CompiledSchedulingIntervalModel:
    """Deterministically compile an integer-tick scheduling instance for CP-SAT."""
    adm = validate_instance_admission(
        registry,
        instance,
        objective_spec=objective_spec,
        scenario=scenario,
        parent_instance=parent_instance,
    )
    if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY:
        raise CompilationError("UNSUPPORTED_CAPABILITY", ";".join(adm.errors))
    if adm.status != RequestAdmissionStatus.ADMITTED:
        raise CompilationError("INVALID_REQUEST", ";".join(adm.errors))

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    problem = registry.get_problem(form.problem_id) if form is not None else None
    if (
        form is None
        or problem is None
        or form.family != MathFamily.SCHEDULING
        or instance.numerical_policy_id != NumericalPolicyId.INT_TICKS_V1
    ):
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY", "CP-SAT compiler requires INT_TICKS_V1 scheduling."
        )

    enabled = set(instance.constraint_config.enabled_constraints)
    mandatory = set(form.mandatory_constraints)
    allowed = mandatory | set(form.optional_supported_constraints)
    if mandatory - enabled:
        raise CompilationError(
            "INVALID_REQUEST", f"Missing mandatory constraints: {sorted(mandatory - enabled)}"
        )
    if enabled - allowed or enabled - SUPPORTED_SCHEDULING_CONSTRAINTS:
        unsupported = sorted((enabled - allowed) | (enabled - SUPPORTED_SCHEDULING_CONSTRAINTS))
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY", f"Unsupported scheduling constraints: {unsupported}"
        )

    oid = objective_spec.objective_id
    if oid not in problem.supported_objectives or oid not in SCHEDULING_OBJECTIVE_UNITS:
        raise CompilationError("UNSUPPORTED_CAPABILITY", f"Unsupported scheduling objective: {oid}")
    exp_unit = SCHEDULING_OBJECTIVE_UNITS[oid]
    if objective_spec.unit != exp_unit:
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY",
            f"Objective unit mismatch for {oid}: {objective_spec.unit} != {exp_unit}",
        )

    params = instance.parameters
    # Explicit payload presence checks matching scheduling_verifier.py R02
    if "hard_deadlines" in enabled and (
        not isinstance(params.get("hard_deadlines"), Mapping) or not params.get("hard_deadlines")
    ):
        raise CompilationError("INVALID_REQUEST", "Missing required payload: hard_deadlines.")
    if "outage_windows" in enabled and not isinstance(params.get("outage_windows"), Mapping):
        raise CompilationError("INVALID_REQUEST", "Missing required payload: outage_windows.")
    if "prohibited_transitions" in enabled and "prohibited_transitions" not in params:
        raise CompilationError(
            "INVALID_REQUEST", "Missing required payload: prohibited_transitions."
        )
    if "precedence" in enabled and "precedence_arcs" not in params:
        raise CompilationError("INVALID_REQUEST", "Missing required payload: precedence_arcs.")
    if "setup" in enabled and (
        "initial_setup_ticks" not in params and "seq_setup_ticks" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing required payload: setup_ticks.")
    if "shared_cip_capacity" in enabled and "shared_cip_capacity" not in params:
        raise CompilationError("INVALID_REQUEST", "Missing required payload: shared_cip_capacity.")
    if "frozen_commitments" in enabled and not isinstance(
        params.get("frozen_commitments"), Mapping
    ):
        raise CompilationError("INVALID_REQUEST", "Missing required payload: frozen_commitments.")

    jobs = tuple(sorted(str(j) for j in params.get("jobs", params.get("batches", ()))))
    machines = tuple(sorted(str(m) for m in params.get("machines", params.get("lines", ()))))
    if not jobs or not machines:
        raise CompilationError("INVALID_REQUEST", "Scheduling requires non-empty jobs/machines.")
    if len(jobs) > MAX_CPSAT_JOBS or len(machines) > MAX_CPSAT_MACHINES:
        raise CompilationError(
            "MODEL_SIZE_LIMIT_EXCEEDED",
            f"Model ({len(jobs)} jobs, {len(machines)} machines) exceeds CP-SAT size guard.",
        )

    horizon = _req_int_tick(params["horizon_ticks"], "horizon_ticks", allow_zero=False)
    elig_raw = params.get("eligible_machines", params.get("eligible_lines", {}))
    eligible_pairs_list: list[tuple[str, str]] = []
    for j in jobs:
        eligs = sorted(str(m) for m in elig_raw.get(j, ()))
        if not eligs:
            raise CompilationError("INVALID_REQUEST", f"No eligible machines for job {j}.")
        for m in eligs:
            if m not in machines:
                raise CompilationError("INVALID_REQUEST", f"Unknown eligible machine {m} for {j}.")
            eligible_pairs_list.append((j, m))
    eligible_pairs = tuple(eligible_pairs_list)
    elig_set = set(eligible_pairs)

    proc_raw = params["proc_ticks"]
    proc_ticks: dict[tuple[str, str], int] = {}
    for pair in eligible_pairs:
        if pair not in proc_raw:
            raise CompilationError("INVALID_REQUEST", f"Missing proc_ticks for {pair}.")
        proc_ticks[pair] = _req_int_tick(
            proc_raw[pair], f"proc_ticks[{pair[0]},{pair[1]}]", allow_zero=False
        )

    release_ticks: dict[str, int] = {
        j: _req_int_tick(params["release_ticks"][j], f"release_ticks[{j}]") for j in jobs
    }
    due_ticks: dict[str, int] = {
        j: _req_int_tick(params["due_ticks"][j], f"due_ticks[{j}]") for j in jobs
    }

    hard_deadlines: dict[str, int] = {}
    if "hard_deadlines" in enabled:
        for j, dl_raw in sorted(params["hard_deadlines"].items()):
            if str(j) not in jobs:
                raise CompilationError("INVALID_REQUEST", f"Unknown job in hard_deadlines: {j}")
            hard_deadlines[str(j)] = _req_int_tick(dl_raw, f"hard_deadlines[{j}]")

    # Initial & sequence setups (OR-WP05B-R02: explicit two-pass precedence, no silent zero)
    init_setup: dict[tuple[str, str], int] = {}
    raw_init = params.get("initial_setup_ticks", {})
    for (j, m), sval in sorted(raw_init.items()):
        pair = (str(j), str(m))
        if pair not in elig_set:
            raise CompilationError(
                "INVALID_REQUEST", f"Ineligible initial_setup_ticks pair: {pair}."
            )
        init_setup[pair] = _req_int_tick(sval, f"initial_setup_ticks[{j},{m}]")
    if "setup" in enabled:
        for pair in eligible_pairs:
            if pair not in init_setup:
                raise CompilationError(
                    "INVALID_REQUEST",
                    f"Missing required initial_setup_ticks for eligible pair {pair}.",
                )

    raw_seq = params.get("seq_setup_ticks", {})
    for k, sval in sorted(raw_seq.items()):
        _req_int_tick(sval, f"seq_setup_ticks[{k!r}]")
        if len(k) not in (2, 3):
            raise CompilationError("INVALID_REQUEST", f"Invalid seq_setup_ticks key arity: {k!r}.")
        if str(k[0]) == str(k[1]):
            raise CompilationError("INVALID_REQUEST", f"Self-loop in seq_setup_ticks: {k!r}.")
        if str(k[0]) not in jobs or str(k[1]) not in jobs:
            raise CompilationError("INVALID_REQUEST", f"Unknown job in seq_setup_ticks: {k!r}.")
        if len(k) == 3 and str(k[2]) not in machines:
            raise CompilationError("INVALID_REQUEST", f"Unknown machine in seq_setup_ticks: {k!r}.")
    seq_setup = resolve_seq_setup_ticks(raw_seq, elig_set, machines)

    # Prohibited transitions normalized to (i, j, m)
    prohibited_set: set[tuple[str, str, str]] = set()
    if "prohibited_transitions" in enabled or "prohibited_transitions" in params:
        for item in params.get("prohibited_transitions", ()):
            if len(item) == 3:
                prohibited_set.add((str(item[0]), str(item[1]), str(item[2])))
            elif len(item) == 2:
                for m_id in machines:
                    prohibited_set.add((str(item[0]), str(item[1]), m_id))
    prohibited_transitions = tuple(sorted(prohibited_set))

    # Outage windows per machine (OR-WP05B-R01: union-normalize disjoint windows, keep raw evidence)
    outage_windows: dict[str, tuple[tuple[int, int], ...]] = {m: () for m in machines}
    raw_outage_evidence: dict[str, Any] = {}
    outage_count = 0
    if "outage_windows" in enabled:
        for m_id, wins in sorted(params["outage_windows"].items()):
            ms = str(m_id)
            if ms not in machines:
                raise CompilationError("INVALID_REQUEST", f"Unknown machine in outages: {ms}")
            raw_wins: list[tuple[int, int]] = []
            for ws_raw, we_raw in wins:
                ws = _req_int_tick(ws_raw, f"outage_start[{ms}]")
                we = _req_int_tick(we_raw, f"outage_end[{ms}]", allow_zero=False)
                if ws >= we or we > horizon:
                    raise CompilationError(
                        "INVALID_REQUEST",
                        f"Invalid outage window [{ws}, {we}) on {ms} for horizon {horizon}.",
                    )
                raw_wins.append((ws, we))
            merged_wins, norm_meta = normalize_outage_windows(raw_wins)
            outage_windows[ms] = merged_wins
            raw_outage_evidence[ms] = norm_meta
            outage_count += len(merged_wins)

    precedence_arcs: tuple[tuple[str, str], ...] = ()
    if "precedence" in enabled:
        precedence_arcs = tuple(sorted((str(a), str(b)) for a, b in params["precedence_arcs"]))

    frozen_commitments: dict[str, tuple[str, int]] = {}
    if "frozen_commitments" in enabled:
        for f_job, (f_mach, f_start) in sorted(params["frozen_commitments"].items()):
            fj, fm = str(f_job), str(f_mach)
            fs = _req_int_tick(f_start, f"frozen_commitments[{fj}]")
            if (fj, fm) not in elig_set:
                raise CompilationError(
                    "INVALID_REQUEST", f"Ineligible frozen commitment ({fj}, {fm})."
                )
            frozen_commitments[fj] = (fm, fs)

    shared_cip_cap: int | None = None
    if "shared_cip_capacity" in enabled:
        shared_cip_cap = _req_int_tick(
            params["shared_cip_capacity"], "shared_cip_capacity", allow_zero=False
        )

    norm_caps: dict[str, int] = {}
    if objective_caps is not None:
        for coid, cap_raw in sorted(objective_caps.items()):
            if coid not in problem.supported_objectives or coid not in SCHEDULING_OBJECTIVE_UNITS:
                raise CompilationError(
                    "UNSUPPORTED_CAPABILITY", f"Unsupported scheduling cap objective: {coid}"
                )
            norm_caps[coid] = _req_int_tick(cap_raw, f"objective_caps[{coid}]")

    norm_floors: dict[str, int] = {}
    if objective_floors is not None:
        for foid, floor_raw in sorted(objective_floors.items()):
            if foid not in problem.supported_objectives or foid not in SCHEDULING_OBJECTIVE_UNITS:
                raise CompilationError(
                    "UNSUPPORTED_CAPABILITY", f"Unsupported scheduling floor objective: {foid}"
                )
            norm_floors[foid] = _req_int_tick(floor_raw, f"objective_floors[{foid}]")

    # OR-WP05B-R03: Preconstruction exact model-size estimation & admission gate
    # Computed BEFORE native CP-SAT model allocation, with fast short-circuit on huge instances.
    setup_enabled = "setup" in enabled
    rel_setup_mode = instance.constraint_config.release_applies_to == "SETUP_AND_PROCESSING"
    circuit_arc_count = 0
    permitted_seq_arcs = 0
    optional_setup_intervals = 0
    expected_constraints = (
        len(jobs)  # AddExactlyOne per job
        + (len(hard_deadlines) if "hard_deadlines" in enabled else 0)
        + (len(precedence_arcs) if "precedence" in enabled else 0)
        + (2 * len(frozen_commitments) if "frozen_commitments" in enabled else 0)
        + 1  # makespan AddMaxEquality
        + 2 * len(jobs)  # lateness + tardiness AddMaxEquality
        + len(norm_caps)
        + len(norm_floors)
    )

    for m in machines:
        m_jobs = [j for j in jobs if (j, m) in elig_set]
        km = len(m_jobs)
        if km == 0:
            continue
        # empty self-loop + opening + closing arcs
        circuit_arc_count += 1 + 2 * km
        expected_constraints += 2  # AddCircuit + AddNoOverlap
        for j in m_jobs:
            stp0 = init_setup.get((j, m), 0)
            expected_constraints += 1 + (1 if rel_setup_mode else 0)
            if stp0 > 0:
                optional_setup_intervals += 1
                expected_constraints += 1

        if setup_enabled:
            m_seq_arcs = sum(
                1
                for (i_id, j_id, m_id) in seq_setup
                if m_id == m and (i_id, j_id, m) not in prohibited_set
            )
            m_pos_seq = sum(
                1
                for (i_id, j_id, m_id), sv in seq_setup.items()
                if m_id == m and (i_id, j_id, m) not in prohibited_set and sv > 0
            )
        else:
            m_jobs_set = set(m_jobs)
            proh_m = sum(
                1
                for (i_id, j_id, m_id) in prohibited_set
                if m_id == m and i_id != j_id and i_id in m_jobs_set and j_id in m_jobs_set
            )
            m_seq_arcs = km * (km - 1) - proh_m
            m_pos_seq = sum(
                1
                for (i_id, j_id, m_id), sv in seq_setup.items()
                if m_id == m and (i_id, j_id, m) not in prohibited_set and sv > 0
            )

        permitted_seq_arcs += m_seq_arcs
        circuit_arc_count += m_seq_arcs
        optional_setup_intervals += m_pos_seq
        expected_constraints += m_seq_arcs * (1 + (1 if rel_setup_mode else 0)) + m_pos_seq

        if circuit_arc_count > MAX_CPSAT_CIRCUIT_ARCS:
            raise CompilationError(
                "MODEL_SIZE_LIMIT_EXCEEDED",
                f"Estimated CP-SAT circuit arcs ({circuit_arc_count}) exceed "
                f"MAX_CPSAT_CIRCUIT_ARCS ({MAX_CPSAT_CIRCUIT_ARCS}).",
            )

    if "shared_cip_capacity" in enabled and optional_setup_intervals > 0:
        expected_constraints += 1

    expected_bool_vars = len(eligible_pairs) + circuit_arc_count
    expected_int_vars = 2 * len(jobs) + optional_setup_intervals + 1 + 2 * len(jobs)
    expected_total_vars = expected_bool_vars + expected_int_vars
    expected_intervals = len(eligible_pairs) + optional_setup_intervals + outage_count

    if expected_total_vars > MAX_CPSAT_VARIABLES:
        raise CompilationError(
            "MODEL_SIZE_LIMIT_EXCEEDED",
            f"Estimated CP-SAT variables ({expected_total_vars}) exceed "
            f"MAX_CPSAT_VARIABLES ({MAX_CPSAT_VARIABLES}).",
        )
    if expected_intervals > MAX_CPSAT_INTERVALS:
        raise CompilationError(
            "MODEL_SIZE_LIMIT_EXCEEDED",
            f"Estimated CP-SAT intervals ({expected_intervals}) exceed "
            f"MAX_CPSAT_INTERVALS ({MAX_CPSAT_INTERVALS}).",
        )
    if expected_constraints > MAX_CPSAT_CONSTRAINTS:
        raise CompilationError(
            "MODEL_SIZE_LIMIT_EXCEEDED",
            f"Estimated CP-SAT constraints ({expected_constraints}) exceed "
            f"MAX_CPSAT_CONSTRAINTS ({MAX_CPSAT_CONSTRAINTS}).",
        )

    # Verify aggregate integer objective upper bound stays safely below int64 overflow
    max_stp = max(
        [0, *init_setup.values(), *seq_setup.values()],
    )
    max_obj_bound = max(horizon, len(jobs) * horizon, len(jobs) * max_stp)
    if max_obj_bound > MAX_CPSAT_AGGREGATE_OBJ:
        raise CompilationError(
            "NUMERICAL_MAGNITUDE_EXCEEDED",
            f"Aggregate objective bound {max_obj_bound} exceeds {MAX_CPSAT_AGGREGATE_OBJ}.",
        )

    return CompiledSchedulingIntervalModel(
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        instance_digest=instance.instance_digest,
        objective_id=oid,
        objective_sense=objective_spec.sense,
        numerical_policy_id=instance.numerical_policy_id,
        jobs=jobs,
        machines=machines,
        horizon_ticks=horizon,
        release_applies_to=instance.constraint_config.release_applies_to,
        enabled_constraints=tuple(sorted(enabled)),
        eligible_pairs=eligible_pairs,
        proc_ticks=proc_ticks,
        release_ticks=release_ticks,
        due_ticks=due_ticks,
        hard_deadlines=hard_deadlines,
        initial_setup_ticks=init_setup,
        seq_setup_ticks=seq_setup,
        outage_windows=outage_windows,
        prohibited_transitions=prohibited_transitions,
        precedence_arcs=precedence_arcs,
        frozen_commitments=frozen_commitments,
        shared_cip_capacity=shared_cip_cap,
        objective_caps=norm_caps,
        objective_floors=norm_floors if norm_floors else None,
        max_objective_bound=max_obj_bound,
        model_stats={
            "job_count": len(jobs),
            "machine_count": len(machines),
            "eligible_pair_count": len(eligible_pairs),
            "permitted_seq_arc_count": permitted_seq_arcs,
            "estimated_circuit_arcs": circuit_arc_count,
            "estimated_bool_vars": expected_bool_vars,
            "estimated_int_vars": expected_int_vars,
            "estimated_total_vars": expected_total_vars,
            "estimated_intervals": expected_intervals,
            "estimated_constraints": expected_constraints,
            "outage_count": outage_count,
            "raw_outage_evidence": raw_outage_evidence,
            "precedence_count": len(precedence_arcs),
        },
    )
