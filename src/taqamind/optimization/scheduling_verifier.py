"""Shared Independent Nonpreemptive Integer-Tick Scheduling Verifier (OR-WP03-B closed).

Closes OR-WP03-B-R01 through R04 & unified setup interval authority:
- R01: Enforces formulation-authoritative mandatory_constraints.
- R02: Enforces explicit required payload presence for every enabled constraint
  (hard_deadlines, outage_windows, prohibited_transitions, shared_cip_capacity,
  precedence, setup) and emits a complete constraint_coverage_ledger.
- R03 & R04: Validates ALL requested objective_spec, objective_caps, and
  claimed_objectives IDs and units; binds them into report_digest.
- Unified Setup Interval Authority: Uses ONE authoritative setup interval
  [setup_start, setup_end) = [start_ticks[j] - stp, start_ticks[j]) (or
  explicitly supplied setup_start_ticks[j]) consistently across machine
  non-overlap, release mode, machine outage windows, and shared CIP capacity.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contracts import (
    MathFamily,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationInstance,
    RequestAdmissionStatus,
    ScenarioDefinition,
)
from .numerical import NumericalValidationError, validate_integer_tick
from .registry import OptimizationRegistry
from .validation import (
    normalize_outage_windows,
    resolve_seq_setup_ticks,
    validate_instance_admission,
)
from .verification_contracts import (
    CandidateSolution,
    ConstraintCheckOutcome,
    IndependentVerificationReport,
    ObjectiveRecomputation,
    VerificationDisposition,
)

SUPPORTED_SCHEDULING_CONSTRAINTS = frozenset(
    {
        "nonpreemptive",
        "release",
        "horizon",
        "eligibility",
        "precedence",
        "setup",
        "hard_deadlines",
        "outage_windows",
        "prohibited_transitions",
        "shared_cip_capacity",
        "frozen_commitments",
    }
)
SCHEDULING_OBJECTIVE_UNITS: dict[str, str] = {
    "OBJ-IRON-TARDINESS": "ticks",
    "OBJ-IRON-SETUP": "ticks",
    "OBJ-FOOD-TARDINESS": "ticks",
    "OBJ-FOOD-MAKESPAN": "ticks",
    "OBJ-FOOD-SETUP": "ticks",
    "OBJ-P02-TARD": "ticks",
    "OBJ-P02-SETUP": "ticks",
    "OBJ-P02-MAKESPAN": "ticks",
}


def _fail_sched(
    instance: OptimizationInstance,
    candidate: CandidateSolution,
    disposition: VerificationDisposition,
    errors: list[str],
    *,
    variable_domain_ok: bool = False,
    ledger: list[str] | None = None,
    outcomes: list[ConstraintCheckOutcome] | None = None,
    objs: list[ObjectiveRecomputation] | None = None,
    req_obj_id: str | None = None,
    req_caps: Any = None,
) -> IndependentVerificationReport:
    return IndependentVerificationReport(
        disposition=disposition,
        instance_digest=instance.instance_digest,
        candidate_digest=candidate.candidate_digest,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        variable_domain_ok=variable_domain_ok,
        constraint_coverage_ledger=tuple(sorted(ledger or ())),
        constraint_outcomes=tuple(outcomes or ()),
        objective_recomputations=tuple(objs or ()),
        requested_objective_id=req_obj_id,
        requested_objective_caps=req_caps,
        errors=tuple(errors),
    )


def verify_scheduling_candidate(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    candidate: CandidateSolution,
    *,
    objective_spec: ObjectiveSpecification | None = None,
    objective_caps: Mapping[str, int] | None = None,
    objective_floors: Mapping[str, int] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> IndependentVerificationReport:
    """Independently verify a nonpreemptive integer-tick scheduling candidate."""
    req_obj_id = objective_spec.objective_id if objective_spec is not None else None
    if objective_caps is not None and not isinstance(objective_caps, Mapping):
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["OBJECTIVE_CAPS_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
        )
    if objective_floors is not None and not isinstance(objective_floors, Mapping):
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["OBJECTIVE_FLOORS_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
        )
    req_caps: Any = dict(objective_caps) if objective_caps is not None else None
    if objective_floors is not None:
        req_caps = {"caps": req_caps or {}, "floors": dict(objective_floors)}

    if candidate.claimed_objectives is not None and not isinstance(
        candidate.claimed_objectives, Mapping
    ):
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["CLAIMED_OBJECTIVES_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    invalid_cc: list[str] = []
    if objective_caps is not None:
        for k, v in objective_caps.items():
            if not isinstance(k, str) or not k.strip():
                invalid_cc.append("INVALID_OBJECTIVE_CAP_KEY")
            elif v is None:
                invalid_cc.append(f"INVALID_OBJECTIVE_CAP_NONE:{k}")
            elif isinstance(v, bool):
                invalid_cc.append(f"INVALID_OBJECTIVE_CAP_BOOL:{k}")
    if objective_floors is not None:
        for k, v in objective_floors.items():
            if not isinstance(k, str) or not k.strip():
                invalid_cc.append("INVALID_OBJECTIVE_FLOOR_KEY")
            elif v is None:
                invalid_cc.append(f"INVALID_OBJECTIVE_FLOOR_NONE:{k}")
            elif isinstance(v, bool):
                invalid_cc.append(f"INVALID_OBJECTIVE_FLOOR_BOOL:{k}")
    if isinstance(candidate.claimed_objectives, Mapping):
        for k, v in candidate.claimed_objectives.items():
            if not isinstance(k, str) or not k.strip():
                invalid_cc.append("INVALID_OBJECTIVE_CLAIM_KEY")
            elif v is None:
                invalid_cc.append(f"INVALID_OBJECTIVE_CLAIM_NONE:{k}")
            elif isinstance(v, bool):
                invalid_cc.append(f"INVALID_OBJECTIVE_CLAIM_BOOL:{k}")
    if invalid_cc:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            invalid_cc,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    adm = validate_instance_admission(
        registry,
        instance,
        objective_spec=objective_spec,
        scenario=scenario,
        parent_instance=parent_instance,
    )
    if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            list(adm.errors),
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    if adm.status != RequestAdmissionStatus.ADMITTED:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            list(adm.errors),
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    problem = registry.get_problem(form.problem_id) if form is not None else None
    if (
        form is None
        or problem is None
        or form.family != MathFamily.SCHEDULING
        or instance.numerical_policy_id != NumericalPolicyId.INT_TICKS_V1
    ):
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            ["FORMULATION_NOT_IN_INT_TICK_SCHEDULING_FAMILY"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    bind_errors: list[str] = []
    if candidate.candidate_digest != candidate.compute_expected_digest():
        bind_errors.append("CANDIDATE_DIGEST_INTEGRITY_MISMATCH")
    if candidate.instance_digest != instance.instance_digest:
        bind_errors.append("CANDIDATE_INSTANCE_DIGEST_MISMATCH")
    if (
        candidate.formulation_id != instance.formulation_id
        or candidate.formulation_version != instance.formulation_version
    ):
        bind_errors.append("CANDIDATE_FORMULATION_MISMATCH")
    if bind_errors:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            bind_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # R01: Mandatory constraint authority & allowed variants
    enabled = set(instance.constraint_config.enabled_constraints)
    mandatory = set(form.mandatory_constraints)
    allowed = mandatory | set(form.optional_supported_constraints)
    missing_mandatory = sorted(mandatory - enabled)
    if missing_mandatory:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            [f"MISSING_MANDATORY_CONSTRAINT:{c}" for c in missing_mandatory],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    unsupported = sorted(enabled - allowed)
    if unsupported:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            [f"UNSUPPORTED_CONSTRAINT_VARIANT:{c}" for c in unsupported],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # R02: Explicit payload requirements for every enabled constraint
    params = instance.parameters
    missing_payload: list[str] = []
    if "hard_deadlines" in enabled and (
        not isinstance(params.get("hard_deadlines"), Mapping) or not params.get("hard_deadlines")
    ):
        missing_payload.append(
            "MISSING_REQUIRED_CONSTRAINT_PARAMETER:hard_deadlines:hard_deadlines"
        )
    if "outage_windows" in enabled and not isinstance(params.get("outage_windows"), Mapping):
        missing_payload.append(
            "MISSING_REQUIRED_CONSTRAINT_PARAMETER:outage_windows:outage_windows"
        )
    if "prohibited_transitions" in enabled and "prohibited_transitions" not in params:
        missing_payload.append(
            "MISSING_REQUIRED_CONSTRAINT_PARAMETER:prohibited_transitions:prohibited_transitions"
        )
    if "precedence" in enabled and "precedence_arcs" not in params:
        missing_payload.append("MISSING_REQUIRED_CONSTRAINT_PARAMETER:precedence:precedence_arcs")
    if "setup" in enabled and (
        "initial_setup_ticks" not in params and "seq_setup_ticks" not in params
    ):
        missing_payload.append("MISSING_REQUIRED_CONSTRAINT_PARAMETER:setup:setup_ticks")
    if "shared_cip_capacity" in enabled and "shared_cip_capacity" not in params:
        missing_payload.append(
            "MISSING_REQUIRED_CONSTRAINT_PARAMETER:shared_cip_capacity:shared_cip_capacity"
        )
    if "frozen_commitments" in enabled and not isinstance(
        params.get("frozen_commitments"), Mapping
    ):
        missing_payload.append(
            "MISSING_REQUIRED_CONSTRAINT_PARAMETER:frozen_commitments:frozen_commitments"
        )
    if missing_payload:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.INCOMPLETE_VERIFICATION,
            missing_payload,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # R03 & R04: Validate ALL requested / capped / claimed objective IDs & units
    supported_objs = set(problem.supported_objectives)
    claimed_map: Mapping[str, Any] = (
        candidate.claimed_objectives if isinstance(candidate.claimed_objectives, Mapping) else {}
    )
    obj_req_errors: list[str] = []
    for oid in (
        ([objective_spec.objective_id] if objective_spec is not None else [])
        + sorted(objective_caps.keys() if objective_caps else ())
        + sorted(objective_floors.keys() if objective_floors else ())
        + sorted(claimed_map.keys())
    ):
        if oid not in supported_objs or oid not in SCHEDULING_OBJECTIVE_UNITS:
            obj_req_errors.append(f"UNSUPPORTED_OBJECTIVE_ID:{oid}")
    if objective_spec is not None and objective_spec.objective_id in SCHEDULING_OBJECTIVE_UNITS:
        exp_unit = SCHEDULING_OBJECTIVE_UNITS[objective_spec.objective_id]
        if objective_spec.unit != exp_unit:
            obj_req_errors.append(
                f"OBJECTIVE_UNIT_MISMATCH:{objective_spec.objective_id}:"
                f"{objective_spec.unit}!={exp_unit}"
            )
    if obj_req_errors:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            obj_req_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    jobs: tuple[str, ...] = tuple(params.get("jobs", params.get("batches", ())))
    machines: tuple[str, ...] = tuple(params.get("machines", params.get("lines", ())))
    elig_map = params.get("eligible_machines", params.get("eligible_lines", {}))
    proc_ticks = params["proc_ticks"]
    release_ticks = params["release_ticks"]
    due_ticks = params["due_ticks"]
    init_setup = params.get("initial_setup_ticks", {})
    seq_setup = params.get("seq_setup_ticks", {})
    horizon = validate_integer_tick(params["horizon_ticks"], field_name="horizon_ticks")

    vvals = candidate.variable_values
    if not isinstance(vvals, Mapping):
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["CANDIDATE_VARIABLES_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    for req_field in ("assignments", "start_ticks", "end_ticks"):
        if req_field not in vvals or not isinstance(vvals[req_field], Mapping):
            return _fail_sched(
                instance,
                candidate,
                VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
                [f"MISSING_OR_INVALID_CANDIDATE_FIELD:{req_field}"],
                req_obj_id=req_obj_id,
                req_caps=req_caps,
            )

    raw_assign = vvals["assignments"]
    raw_starts = vvals["start_ticks"]
    raw_ends = vvals["end_ticks"]
    raw_setup_starts = vvals.get("setup_start_ticks")
    raw_preds = vvals.get("predecessors")

    domain_errors: list[str] = []
    num_errors: list[str] = []
    job_set = set(jobs)
    machine_set = set(machines)

    for k in raw_assign:
        if k not in job_set:
            domain_errors.append(f"UNKNOWN_JOB_IN_ASSIGNMENTS:{k}")
    for k in raw_starts:
        if k not in job_set:
            domain_errors.append(f"UNKNOWN_JOB_IN_START_TICKS:{k}")
    for k in raw_ends:
        if k not in job_set:
            domain_errors.append(f"UNKNOWN_JOB_IN_END_TICKS:{k}")
    if raw_setup_starts is not None:
        if not isinstance(raw_setup_starts, Mapping):
            domain_errors.append("INVALID_SETUP_START_TICKS_MAPPING")
        else:
            for k in raw_setup_starts:
                if k not in job_set:
                    domain_errors.append(f"UNKNOWN_JOB_IN_SETUP_START_TICKS:{k}")
    if raw_preds is not None:
        if not isinstance(raw_preds, Mapping):
            domain_errors.append("INVALID_PREDECESSORS_MAPPING")
        else:
            for k, pv in raw_preds.items():
                if k not in job_set:
                    domain_errors.append(f"UNKNOWN_JOB_IN_PREDECESSORS:{k}")
                elif pv is not None and (not isinstance(pv, str) or pv not in job_set or pv == k):
                    domain_errors.append(f"INVALID_PREDECESSOR_VALUE:{k}:{pv!r}")

    assigns: dict[str, str] = {}
    starts: dict[str, int] = {}
    ends: dict[str, int] = {}
    explicit_setup_starts: dict[str, int] = {}

    for j in jobs:
        if j not in raw_assign:
            domain_errors.append(f"MISSING_ASSIGNMENT:{j}")
        elif not isinstance(raw_assign[j], str) or raw_assign[j] not in machine_set:
            domain_errors.append(f"UNKNOWN_MACHINE_ASSIGNMENT:{j}:{raw_assign[j]!r}")
        else:
            assigns[j] = raw_assign[j]

        if j not in raw_starts:
            domain_errors.append(f"MISSING_START_TICK:{j}")
        else:
            try:
                starts[j] = validate_integer_tick(raw_starts[j], field_name=f"start_ticks[{j}]")
            except NumericalValidationError as exc:
                num_errors.append(str(exc))

        if j not in raw_ends:
            domain_errors.append(f"MISSING_END_TICK:{j}")
        else:
            try:
                ends[j] = validate_integer_tick(raw_ends[j], field_name=f"end_ticks[{j}]")
            except NumericalValidationError as exc:
                num_errors.append(str(exc))

        if isinstance(raw_setup_starts, Mapping) and j in raw_setup_starts:
            try:
                explicit_setup_starts[j] = validate_integer_tick(
                    raw_setup_starts[j], field_name=f"setup_start_ticks[{j}]"
                )
            except NumericalValidationError as exc:
                num_errors.append(str(exc))

    if num_errors:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.NUMERICAL_REJECTION,
            num_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    if domain_errors:
        return _fail_sched(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            domain_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    outcomes: list[ConstraintCheckOutcome] = []
    ledger: list[str] = ["nonpreemptive", "eligibility", "release", "horizon"]
    infeas_errors: list[str] = []

    by_machine: dict[str, list[str]] = {m: [] for m in machines}
    for j in jobs:
        m = assigns[j]
        by_machine[m].append(j)
        s = starts[j]
        e = ends[j]

        elig_ok = m in elig_map.get(j, ())
        outcomes.append(
            ConstraintCheckOutcome(
                constraint_id=f"eligibility:{j}",
                satisfied=elig_ok,
                raw_residual=0 if elig_ok else 1,
                tolerance=0.0,
                exact_mode=True,
                detail="ELIGIBLE" if elig_ok else f"INELIGIBLE_MACHINE:{m}",
            )
        )
        if not elig_ok:
            infeas_errors.append(f"INELIGIBLE_ASSIGNMENT:{j}:{m}")

        expected_dur = proc_ticks.get((j, m))
        if expected_dur is None:
            infeas_errors.append(f"MISSING_PROC_TICKS:{j}:{m}")
        else:
            dur_diff = (e - s) - int(expected_dur)
            dur_ok = dur_diff == 0
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"duration:{j}",
                    satisfied=dur_ok,
                    raw_residual=dur_diff,
                    tolerance=0.0,
                    exact_mode=True,
                    detail="DURATION_EXACT" if dur_ok else "DURATION_MISMATCH",
                )
            )
            if not dur_ok:
                infeas_errors.append(f"DURATION_VIOLATION:{j}")

        hor_res = e - horizon
        hor_ok = hor_res <= 0
        outcomes.append(
            ConstraintCheckOutcome(
                constraint_id=f"horizon:{j}",
                satisfied=hor_ok,
                raw_residual=hor_res,
                tolerance=0.0,
                exact_mode=True,
                detail="WITHIN_HORIZON" if hor_ok else "HORIZON_EXCEEDED",
            )
        )
        if not hor_ok:
            infeas_errors.append(f"HORIZON_VIOLATION:{j}")

        if "hard_deadlines" in enabled and j in params["hard_deadlines"]:
            dl = int(params["hard_deadlines"][j])
            dl_res = e - dl
            dl_ok = dl_res <= 0
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"hard_deadline:{j}",
                    satisfied=dl_ok,
                    raw_residual=dl_res,
                    tolerance=0.0,
                    exact_mode=True,
                    detail="DEADLINE_OK" if dl_ok else "HARD_DEADLINE_VIOLATED",
                )
            )
            if not dl_ok:
                infeas_errors.append(f"HARD_DEADLINE_VIOLATION:{j}")

    if "hard_deadlines" in enabled:
        ledger.append("hard_deadlines")
    if "setup" in enabled:
        ledger.append("setup")
    if "prohibited_transitions" in enabled:
        ledger.append("prohibited_transitions")
    if "outage_windows" in enabled:
        ledger.append("outage_windows")
    if "frozen_commitments" in enabled:
        ledger.append("frozen_commitments")
        for f_job, (f_mach, f_start) in sorted(params["frozen_commitments"].items()):
            f_ok = assigns.get(f_job) == f_mach and starts.get(f_job) == int(f_start)
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"frozen_commitment:{f_job}",
                    satisfied=f_ok,
                    raw_residual=0 if f_ok else 1,
                    tolerance=0.0,
                    exact_mode=True,
                    detail="FROZEN_OK" if f_ok else "FROZEN_COMMITMENT_VIOLATED",
                )
            )
            if not f_ok:
                infeas_errors.append(f"FROZEN_COMMITMENT_VIOLATION:{f_job}")

    # Unified Authoritative Setup Interval [setup_start, setup_end) across ALL constraints
    total_setup = 0
    cip_intervals: list[tuple[int, int]] = []
    release_mode = instance.constraint_config.release_applies_to
    prohibited = set(params.get("prohibited_transitions", ()))
    raw_outages = params.get("outage_windows", {}) if "outage_windows" in enabled else {}
    elig_pairs_set = {(str(j), str(m)) for j in jobs for m in elig_map.get(j, ())}
    resolved_seq_setup = resolve_seq_setup_ticks(seq_setup, elig_pairs_set, machines)
    setup_enabled = "setup" in enabled

    for m in machines:
        seq = sorted(by_machine[m], key=lambda x: (starts[x], ends[x], x))
        m_outages, _ = normalize_outage_windows(raw_outages.get(m, ()))
        for idx, j in enumerate(seq):
            s = starts[j]
            e = ends[j]
            rel = int(release_ticks[j])
            if idx == 0:
                if setup_enabled and (j, m) not in init_setup:
                    infeas_errors.append(f"MISSING_INITIAL_SETUP_COEFFICIENT:{j}:{m}")
                    stp = 0
                else:
                    stp = int(init_setup.get((j, m), 0))
                prev_end = 0
                actual_pred: str | None = None
            else:
                prev = seq[idx - 1]
                prev_end = ends[prev]
                actual_pred = prev
                is_proh = (prev, j) in prohibited or (prev, j, m) in prohibited
                if is_proh:
                    outcomes.append(
                        ConstraintCheckOutcome(
                            constraint_id=f"prohibited_transition:{prev}->{j}",
                            satisfied=False,
                            raw_residual=1,
                            tolerance=0.0,
                            exact_mode=True,
                            detail="PROHIBITED_TRANSITION",
                        )
                    )
                    infeas_errors.append(f"PROHIBITED_TRANSITION_VIOLATION:{prev}->{j}")
                if setup_enabled:
                    if (prev, j, m) not in resolved_seq_setup:
                        if not is_proh:
                            outcomes.append(
                                ConstraintCheckOutcome(
                                    constraint_id=f"setup_transition:{prev}->{j}:{m}",
                                    satisfied=False,
                                    raw_residual=1,
                                    tolerance=0.0,
                                    exact_mode=True,
                                    detail="MISSING_OR_UNRESOLVED_SETUP_TRANSITION",
                                )
                            )
                            infeas_errors.append(
                                f"MISSING_OR_UNRESOLVED_SETUP_TRANSITION:{prev}->{j}:{m}"
                            )
                        stp = 0
                    else:
                        stp = resolved_seq_setup[(prev, j, m)]
                else:
                    stp = resolved_seq_setup.get((prev, j, m), 0)

            if isinstance(raw_preds, Mapping) and j in raw_preds and raw_preds[j] != actual_pred:
                infeas_errors.append(
                    f"PREDECESSOR_IDENTITY_MISMATCH:{j}:claimed={raw_preds[j]}:actual={actual_pred}"
                )

            total_setup += stp
            # Single authoritative setup interval: explicit setup_start_ticks or [s - stp, s)
            setup_start = explicit_setup_starts[j] if j in explicit_setup_starts else (s - stp)
            setup_end = setup_start + stp

            # Check setup placement consistency: prev_end <= setup_start and setup_end <= s
            gap_res = max(prev_end - setup_start, setup_end - s)
            gap_ok = gap_res <= 0
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"nonoverlap_setup:{m}:{j}",
                    satisfied=gap_ok,
                    raw_residual=gap_res,
                    tolerance=0.0,
                    exact_mode=True,
                    detail="NONOVERLAP_AND_SETUP_OK" if gap_ok else "OVERLAP_OR_SETUP_VIOLATION",
                )
            )
            if not gap_ok:
                infeas_errors.append(f"OVERLAP_OR_SETUP_VIOLATION:{m}:{j}")

            if stp > 0:
                cip_intervals.append((setup_start, setup_end))

            # Release mode uses the EXACT SAME authoritative setup_start
            eff_start = setup_start if release_mode == "SETUP_AND_PROCESSING" else s
            rel_res = rel - eff_start
            rel_ok = rel_res <= 0
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"release:{j}",
                    satisfied=rel_ok,
                    raw_residual=rel_res,
                    tolerance=0.0,
                    exact_mode=True,
                    detail="RELEASE_OK" if rel_ok else "RELEASE_TIME_VIOLATED",
                )
            )
            if not rel_ok:
                infeas_errors.append(f"RELEASE_VIOLATION:{j}")

            # Check outage windows against both processing and setup intervals
            for out_s, out_e in m_outages:
                proc_ov = s < int(out_e) and int(out_s) < e
                setup_ov = stp > 0 and (setup_start < int(out_e) and int(out_s) < setup_end)
                if proc_ov or setup_ov:
                    outcomes.append(
                        ConstraintCheckOutcome(
                            constraint_id=f"outage:{j}:{m}",
                            satisfied=False,
                            raw_residual=1,
                            tolerance=0.0,
                            exact_mode=True,
                            detail=f"OVERLAPS_OUTAGE:[{out_s},{out_e})",
                        )
                    )
                    infeas_errors.append(f"OUTAGE_OVERLAP_VIOLATION:{j}:{m}")

    if "precedence" in enabled:
        ledger.append("precedence")
        for a, b in params["precedence_arcs"]:
            prec_res = ends[a] - starts[b]
            prec_ok = prec_res <= 0
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"precedence:{a}->{b}",
                    satisfied=prec_ok,
                    raw_residual=prec_res,
                    tolerance=0.0,
                    exact_mode=True,
                    detail="PRECEDENCE_OK" if prec_ok else "PRECEDENCE_VIOLATED",
                )
            )
            if not prec_ok:
                infeas_errors.append(f"PRECEDENCE_VIOLATION:{a}->{b}")

    if "shared_cip_capacity" in enabled:
        ledger.append("shared_cip_capacity")
        cap_cip = validate_integer_tick(
            params["shared_cip_capacity"], field_name="shared_cip_capacity", allow_zero=False
        )
        events: list[tuple[int, int]] = []
        for cs, ce in cip_intervals:
            events.append((cs, 1))
            events.append((ce, -1))
        events.sort(key=lambda ev: (ev[0], ev[1]))
        active = 0
        peak = 0
        for _, delta in events:
            active += delta
            if active > peak:
                peak = active
        cip_ok = peak <= cap_cip
        outcomes.append(
            ConstraintCheckOutcome(
                constraint_id="shared_cip_capacity",
                satisfied=cip_ok,
                raw_residual=peak - cap_cip,
                tolerance=0.0,
                exact_mode=True,
                detail="SHARED_CIP_OK" if cip_ok else "SHARED_CIP_CAPACITY_EXCEEDED",
            )
        )
        if not cip_ok:
            infeas_errors.append("SHARED_CIP_CAPACITY_VIOLATION")

    # Exact integer objective recomputation for ALL supported objectives
    makespan = max(ends.values()) if ends else 0
    tardiness = sum(max(0, ends[j] - int(due_ticks[j])) for j in jobs)
    recomputed: dict[str, int] = {
        "OBJ-P02-TARD": tardiness,
        "OBJ-IRON-TARDINESS": tardiness,
        "OBJ-FOOD-TARDINESS": tardiness,
        "OBJ-P02-SETUP": total_setup,
        "OBJ-IRON-SETUP": total_setup,
        "OBJ-FOOD-SETUP": total_setup,
        "OBJ-P02-MAKESPAN": makespan,
        "OBJ-FOOD-MAKESPAN": makespan,
    }

    objs: list[ObjectiveRecomputation] = []
    for oid in problem.supported_objectives:
        if oid not in recomputed:
            continue
        val = recomputed[oid]
        c_val = claimed_map.get(oid)
        c_match: bool | None = None
        if c_val is not None:
            c_match = (not isinstance(c_val, bool)) and isinstance(c_val, int) and c_val == val
            if not c_match:
                infeas_errors.append(f"OBJECTIVE_CLAIM_MISMATCH:{oid}")
        cap_v = objective_caps.get(oid) if objective_caps else None
        cap_ok: bool | None = None
        if cap_v is not None:
            if isinstance(cap_v, bool) or not isinstance(cap_v, int):
                return _fail_sched(
                    instance,
                    candidate,
                    VerificationDisposition.NUMERICAL_REJECTION,
                    [f"INVALID_INTEGER_OBJECTIVE_CAP:{oid}"],
                    variable_domain_ok=True,
                    ledger=ledger,
                    outcomes=outcomes,
                    req_obj_id=req_obj_id,
                    req_caps=req_caps,
                )
            cap_ok = val <= cap_v
            if not cap_ok:
                infeas_errors.append(f"OBJECTIVE_CAP_VIOLATION:{oid}")
        floor_v = objective_floors.get(oid) if objective_floors else None
        if floor_v is not None:
            if isinstance(floor_v, bool) or not isinstance(floor_v, int):
                return _fail_sched(
                    instance,
                    candidate,
                    VerificationDisposition.NUMERICAL_REJECTION,
                    [f"INVALID_INTEGER_OBJECTIVE_FLOOR:{oid}"],
                    variable_domain_ok=True,
                    ledger=ledger,
                    outcomes=outcomes,
                    req_obj_id=req_obj_id,
                    req_caps=req_caps,
                )
            floor_ok = val >= floor_v
            if not floor_ok:
                infeas_errors.append(f"OBJECTIVE_FLOOR_VIOLATION:{oid}")
            cap_ok = floor_ok if cap_ok is None else (cap_ok and floor_ok)
        objs.append(
            ObjectiveRecomputation(
                objective_id=oid,
                recomputed_value=val,
                claimed_value=c_val,
                claim_matches=c_match,
                cap_value=cap_v,
                cap_satisfied=cap_ok,
                unit="ticks",
            )
        )

    disposition = (
        VerificationDisposition.INDEPENDENTLY_FEASIBLE
        if not infeas_errors
        else VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )
    return IndependentVerificationReport(
        disposition=disposition,
        instance_digest=instance.instance_digest,
        candidate_digest=candidate.candidate_digest,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        variable_domain_ok=True,
        constraint_coverage_ledger=tuple(sorted(ledger)),
        constraint_outcomes=tuple(outcomes),
        objective_recomputations=tuple(objs),
        requested_objective_id=req_obj_id,
        requested_objective_caps=req_caps,
        errors=tuple(infeas_errors),
    )
