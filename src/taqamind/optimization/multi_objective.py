"""Multi-Objective Trade-off Authority & Independent Verifier (OR-WP06).

Implements source-grounded, fail-closed multi-objective optimization over the
existing Shared Optimization Core execution and verification engines:
- Lexicographic hierarchical optimization (preserving stage optimality
  qualification and never claiming global lexicographic optimality if any
  predecessor stage only reached a feasible incumbent).
- Finite epsilon-constraint trade-off sampling (explicit bounds, complete
  subproblem preservation without silent skipping, duplicate & dominated
  filtering, never claiming global Pareto completeness from finite samples).
- Exact/tolerance-aware mixed-direction Pareto dominance classification
  preserving physical and financial units.
- Independent multi-objective verification re-checking feasibility, caps/floors,
  objective recomputation, dominance classification, and claim integrity.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from .allocation_verifier import ALLOCATION_OBJECTIVE_UNITS, verify_allocation_candidate
from .campaign_contracts import (
    CampaignResourceBudget,
    CampaignStatus,
    EpsilonConstraintResult,
    LexicographicOptimizationResult,
    MultiObjectiveVerificationReport,
    OptimalityQualification,
    ParetoCandidateRecord,
    ParetoCoverageClaim,
    SubproblemExecutionRecord,
)
from .contracts import (
    MathFamily,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RequestAdmissionStatus,
    ResultPublicationStatus,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
)
from .execution import execute_optimization_request
from .execution_contracts import ExecutionDisposition, OptimizationExecutionReceipt
from .highs_adapter import SolverAdapter
from .registry import OptimizationRegistry
from .scheduling_verifier import SCHEDULING_OBJECTIVE_UNITS, verify_scheduling_candidate
from .validation import validate_instance_admission
from .verification_contracts import CandidateSolution, VerificationDisposition


def classify_optimality_qualification(
    receipt: OptimizationExecutionReceipt,
    requested_mip_rel_gap: float,
) -> OptimalityQualification:
    """Explicitly qualify whether a verified receipt proves exact optimality or incumbent only."""
    if not receipt.is_independently_verified_feasible:
        return OptimalityQualification.NOT_AVAILABLE
    if not receipt.solver_claimed_optimal:
        return OptimalityQualification.FEASIBLE_INCUMBENT_ONLY
    gap = receipt.available_mip_rel_gap
    if requested_mip_rel_gap > 0.0 or (gap is not None and gap > 1e-9):
        return OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
    return OptimalityQualification.SOLVER_PROVEN_OPTIMAL


def _to_exact_or_float(val: Any, name: str) -> Decimal | float:
    if isinstance(val, bool):
        raise ValueError(f"Boolean is not a valid objective value for {name}.")
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"Non-finite Decimal objective value for {name}.")
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"Non-finite float objective value for {name}.")
        return val
    raise ValueError(f"Unsupported objective value type for {name}: {type(val).__name__}")


def _compare_obj(
    a_raw: Any,
    b_raw: Any,
    *,
    sense: str,
    tol: float,
    oid: str,
) -> tuple[bool, bool]:
    """Compare candidate `a` vs candidate `b` on one objective.

    Returns `(a_no_worse_than_b, a_strictly_better_than_b)` respecting `sense`
    and `tol` (exact Decimal arithmetic when `tol == 0` and both values are
    int/Decimal).
    """
    a = _to_exact_or_float(a_raw, oid)
    b = _to_exact_or_float(b_raw, oid)
    if tol == 0.0 and isinstance(a, Decimal) and isinstance(b, Decimal):
        if sense == "minimize":
            return a <= b, a < b
        return a >= b, a > b
    af, bf = float(a), float(b)
    if sense == "minimize":
        return af <= bf + tol, af < bf - tol
    return af >= bf - tol, af > bf + tol


def _vectors_equivalent(
    vec_a: Mapping[str, Any],
    vec_b: Mapping[str, Any],
    objective_specs: Sequence[ObjectiveSpecification],
    tolerances: Mapping[str, float],
) -> bool:
    for spec in objective_specs:
        oid = spec.objective_id
        tol = float(tolerances.get(oid, 0.0))
        a = _to_exact_or_float(vec_a[oid], oid)
        b = _to_exact_or_float(vec_b[oid], oid)
        if tol == 0.0 and isinstance(a, Decimal) and isinstance(b, Decimal):
            if a != b:
                return False
        else:
            if abs(float(a) - float(b)) > tol:
                return False
    return True


def classify_pareto_dominance(
    candidates: Sequence[Mapping[str, Any]],
    objective_specs: Sequence[ObjectiveSpecification],
    *,
    tolerances: Mapping[str, float] | None = None,
) -> tuple[tuple[ParetoCandidateRecord, ...], tuple[ParetoCandidateRecord, ...]]:
    """Classify Pareto dominance for mixed minimize/maximize objectives with unit hygiene.

    Each item in `candidates` must provide:
    - `candidate_label`: non-empty str
    - `objective_vector`: Mapping[objective_id, Decimal | int | float]
    - optional `objective_units`: Mapping[objective_id, str] (validated against specs if supplied)
    - optional `candidate_digest`, `subproblem_label`, `optimality_qualification`,
      and `verified_feasible`

    Returns `(all_labeled_records, deduplicated_non_dominated_frontier)`.
    Equal objective vectors NEVER dominate each other; duplicate decision/vector
    entries are explicitly marked via `duplicate_of` and deduplicated in the
    returned frontier while preserved in `all_labeled_records`.
    """
    if len(objective_specs) < 2:
        raise ValueError("Pareto dominance classification requires at least 2 objectives.")
    seen_oids: set[str] = set()
    for spec in objective_specs:
        if spec.objective_id in seen_oids:
            raise ValueError(f"Duplicate objective_id in objective_specs: {spec.objective_id}")
        seen_oids.add(spec.objective_id)

    tol_map: dict[str, float] = {}
    if tolerances is not None:
        for oid, tval in tolerances.items():
            if isinstance(tval, bool) or not isinstance(tval, (int, float)):
                raise ValueError(f"Invalid tolerance for {oid}: {tval!r}")
            tf = float(tval)
            if not math.isfinite(tf) or tf < 0.0:
                raise ValueError(f"Tolerance for {oid} must be finite and >= 0 (got {tval!r}).")
            tol_map[oid] = tf

    expected_units = {spec.objective_id: spec.unit for spec in objective_specs}
    normalized_items: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    for item in candidates:
        label = str(item["candidate_label"])
        if not label or label in seen_labels:
            raise ValueError(f"Candidate labels must be unique and non-empty (got {label!r}).")
        seen_labels.add(label)
        vec = item.get("objective_vector")
        if not isinstance(vec, Mapping):
            raise ValueError(f"Candidate {label} missing objective_vector mapping.")
        supplied_units = item.get("objective_units")
        if supplied_units is not None:
            if not isinstance(supplied_units, Mapping):
                raise ValueError(f"Candidate {label} objective_units must be a mapping.")
            for oid, exp_u in expected_units.items():
                if oid not in supplied_units or supplied_units[oid] != exp_u:
                    raise ValueError(
                        f"Unit mismatch on candidate {label} for {oid}: "
                        f"got {supplied_units.get(oid)!r}, expected {exp_u!r}."
                    )
        clean_vec: dict[str, Any] = {}
        for spec in objective_specs:
            oid = spec.objective_id
            if oid not in vec:
                raise ValueError(f"Candidate {label} missing objective {oid}.")
            _to_exact_or_float(vec[oid], f"{label}.{oid}")
            clean_vec[oid] = vec[oid]
        normalized_items.append(
            {
                "candidate_label": label,
                "candidate_digest": item.get("candidate_digest"),
                "subproblem_label": item.get("subproblem_label"),
                "objective_vector": clean_vec,
                "objective_units": dict(expected_units),
                "optimality_qualification": item.get(
                    "optimality_qualification", OptimalityQualification.NOT_AVAILABLE
                ),
                "verified_feasible": bool(item.get("verified_feasible", True)),
            }
        )

    # Compute strict Pareto dominance & duplicate detection
    labeled: list[ParetoCandidateRecord] = []
    frontier: list[ParetoCandidateRecord] = []

    for idx, cur in enumerate(normalized_items):
        cur_vec = cur["objective_vector"]
        cur_dig = cur["candidate_digest"]
        dominated_by: list[str] = []
        duplicate_of: str | None = None

        for j_idx, other in enumerate(normalized_items):
            if j_idx == idx:
                continue
            other_vec = other["objective_vector"]
            other_dig = other["candidate_digest"]

            # Track first earlier duplicate (same candidate_digest OR equivalent objective vector)
            if j_idx < idx and duplicate_of is None:
                if (cur_dig is not None and other_dig == cur_dig) or _vectors_equivalent(
                    cur_vec, other_vec, objective_specs, tol_map
                ):
                    duplicate_of = other["candidate_label"]

            all_no_worse = True
            any_strictly_better = False
            for spec in objective_specs:
                oid = spec.objective_id
                no_worse, strictly_better = _compare_obj(
                    other_vec[oid],
                    cur_vec[oid],
                    sense=spec.sense,
                    tol=tol_map.get(oid, 0.0),
                    oid=oid,
                )
                if not no_worse:
                    all_no_worse = False
                    break
                if strictly_better:
                    any_strictly_better = True
            if all_no_worse and any_strictly_better:
                dominated_by.append(other["candidate_label"])

        rec = ParetoCandidateRecord(
            candidate_label=cur["candidate_label"],
            candidate_digest=cur["candidate_digest"],
            subproblem_label=cur["subproblem_label"],
            objective_vector=cur_vec,
            objective_units=cur["objective_units"],
            is_non_dominated=(len(dominated_by) == 0),
            dominated_by=tuple(dominated_by),
            duplicate_of=duplicate_of,
            optimality_qualification=cur["optimality_qualification"],
            verified_feasible=cur["verified_feasible"],
        )
        labeled.append(rec)
        if rec.is_non_dominated and rec.duplicate_of is None:
            frontier.append(rec)

    return tuple(labeled), tuple(frontier)


def _recompute_all_objectives_for_candidate(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    candidate: CandidateSolution,
    objective_specs: Sequence[ObjectiveSpecification],
    *,
    objective_caps: Mapping[str, Any] | None = None,
    objective_floors: Mapping[str, Any] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> tuple[bool, dict[str, Any], list[str]]:
    """Independently verify candidate and recompute ALL objectives in `objective_specs`."""
    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    if form is None:
        return False, {}, ["UNREGISTERED_FORMULATION"]

    recomputed: dict[str, Any] = {}
    errors: list[str] = []
    all_ok = True

    if form.family == MathFamily.SCHEDULING:
        # Scheduling verifier computes all supported objectives in one call
        rep = verify_scheduling_candidate(
            registry,
            instance,
            candidate,
            objective_spec=objective_specs[0],
            objective_caps=objective_caps,
            objective_floors=objective_floors,
            scenario=scenario,
            parent_instance=parent_instance,
        )
        if rep.disposition != VerificationDisposition.INDEPENDENTLY_FEASIBLE:
            all_ok = False
            errors.extend(rep.errors)
        by_id = {o.objective_id: o for o in rep.objective_recomputations}
        for spec in objective_specs:
            if spec.objective_id not in by_id:
                all_ok = False
                errors.append(f"MISSING_RECOMPUTED_OBJECTIVE:{spec.objective_id}")
            elif by_id[spec.objective_id].unit != spec.unit:
                all_ok = False
                errors.append(
                    f"OBJECTIVE_UNIT_MISMATCH:{spec.objective_id}:"
                    f"{by_id[spec.objective_id].unit}!={spec.unit}"
                )
            else:
                recomputed[spec.objective_id] = by_id[spec.objective_id].recomputed_value
        return all_ok, recomputed, errors

    # Allocation family: verify primary & each requested objective explicitly
    for spec in objective_specs:
        rep = verify_allocation_candidate(
            registry,
            instance,
            candidate,
            objective_spec=spec,
            objective_caps=objective_caps,
            objective_floors=objective_floors,
            scenario=scenario,
            parent_instance=parent_instance,
        )
        if rep.disposition != VerificationDisposition.INDEPENDENTLY_FEASIBLE:
            all_ok = False
            errors.extend(rep.errors)
        by_id = {o.objective_id: o for o in rep.objective_recomputations}
        if spec.objective_id in by_id:
            recomputed[spec.objective_id] = by_id[spec.objective_id].recomputed_value
        else:
            all_ok = False
            errors.append(f"MISSING_RECOMPUTED_OBJECTIVE:{spec.objective_id}")
    return all_ok, recomputed, errors


def _validate_mo_objectives(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    objective_specs: Sequence[ObjectiveSpecification],
) -> tuple[list[str], bool]:
    """Validate objective list against problem registry and unit authority."""
    errors: list[str] = []
    unsupported = False
    if len(objective_specs) < 2:
        errors.append("MULTI_OBJECTIVE_REQUIRES_AT_LEAST_TWO_OBJECTIVES")
        return errors, False
    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    if form is None:
        return ["UNREGISTERED_FORMULATION"], True
    problem = registry.get_problem(form.problem_id)
    if problem is None:
        return ["UNREGISTERED_PROBLEM"], True
    unit_map = (
        ALLOCATION_OBJECTIVE_UNITS
        if form.family == MathFamily.ALLOCATION
        else SCHEDULING_OBJECTIVE_UNITS
    )
    seen: set[str] = set()
    for spec in objective_specs:
        if spec.objective_id in seen:
            errors.append(f"DUPLICATE_OBJECTIVE_ID:{spec.objective_id}")
            continue
        seen.add(spec.objective_id)
        if (
            spec.objective_id not in problem.supported_objectives
            or spec.objective_id not in unit_map
        ):
            errors.append(f"UNSUPPORTED_OBJECTIVE_ID:{spec.objective_id}")
            unsupported = True
        elif spec.unit != unit_map[spec.objective_id]:
            errors.append(
                f"OBJECTIVE_UNIT_MISMATCH:{spec.objective_id}:"
                f"{spec.unit}!={unit_map[spec.objective_id]}"
            )
            unsupported = True
    return errors, unsupported


def verify_multi_objective_result(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    *,
    objective_specs: Sequence[ObjectiveSpecification],
    evaluated_records: Sequence[ParetoCandidateRecord],
    claimed_frontier: Sequence[ParetoCandidateRecord],
    candidates_by_label: Mapping[str, CandidateSolution],
    subproblems: Sequence[SubproblemExecutionRecord] = (),
    claimed_lexicographic_optimal: bool = False,
    claimed_globally_complete: bool = False,
    tolerances: Mapping[str, float] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> MultiObjectiveVerificationReport:
    """Independently verify multi-objective candidates, bounds, dominance & claims."""
    errors: list[str] = []
    bounds_ok = True
    dom_ok = True
    opt_ok = True
    cov_ok = True

    if claimed_globally_complete:
        cov_ok = False
        errors.append("INVALID_GLOBAL_PARETO_COMPLETENESS_CLAIM_ON_FINITE_SAMPLE")

    if claimed_lexicographic_optimal:
        if not subproblems:
            opt_ok = False
            errors.append("LEXICOGRAPHIC_OPTIMAL_CLAIM_WITHOUT_SUBPROBLEMS")
        else:
            for sp in subproblems:
                if sp.optimality_qualification not in {
                    OptimalityQualification.SOLVER_PROVEN_OPTIMAL,
                    OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE,
                }:
                    opt_ok = False
                    errors.append(
                        f"INVALID_LEXICOGRAPHIC_OPTIMALITY_CLAIM:stage={sp.subproblem_label}:"
                        f"qual={sp.optimality_qualification.value}"
                    )

    sp_by_label = {sp.subproblem_label: sp for sp in subproblems}
    recomputed_items: list[dict[str, Any]] = []

    for rec in evaluated_records:
        cand = candidates_by_label.get(rec.candidate_label)
        if cand is None:
            bounds_ok = False
            errors.append(f"MISSING_CANDIDATE_OBJECT:{rec.candidate_label}")
            continue
        sp = sp_by_label.get(rec.subproblem_label or "")
        caps = sp.applied_objective_caps if sp is not None else None
        floors = sp.applied_objective_floors if sp is not None else None
        ok, vec, verrs = _recompute_all_objectives_for_candidate(
            registry,
            instance,
            cand,
            objective_specs,
            objective_caps=caps,
            objective_floors=floors,
            scenario=scenario,
            parent_instance=parent_instance,
        )
        if not ok:
            bounds_ok = False
            errors.extend(f"{rec.candidate_label}:{e}" for e in verrs)
        else:
            # Verify claimed objective vector matches independently recomputed vector
            tol_map = dict(tolerances or {})
            if not _vectors_equivalent(vec, rec.objective_vector, objective_specs, tol_map):
                bounds_ok = False
                errors.append(f"OBJECTIVE_VECTOR_MISMATCH:{rec.candidate_label}")
            recomputed_items.append(
                {
                    "candidate_label": rec.candidate_label,
                    "candidate_digest": cand.candidate_digest,
                    "subproblem_label": rec.subproblem_label,
                    "objective_vector": vec,
                    "objective_units": {s.objective_id: s.unit for s in objective_specs},
                    "optimality_qualification": rec.optimality_qualification,
                    "verified_feasible": True,
                }
            )

    if recomputed_items:
        re_labeled, re_frontier = classify_pareto_dominance(
            recomputed_items, objective_specs, tolerances=tolerances
        )
        re_by_label = {r.candidate_label: r for r in re_labeled}
        for rec in evaluated_records:
            exp = re_by_label.get(rec.candidate_label)
            if exp is not None and exp.is_non_dominated != rec.is_non_dominated:
                dom_ok = False
                errors.append(f"DOMINANCE_LABEL_MISMATCH:{rec.candidate_label}")
        claimed_labels = [c.candidate_label for c in claimed_frontier]
        expected_labels = [c.candidate_label for c in re_frontier]
        if claimed_labels != expected_labels:
            dom_ok = False
            errors.append(f"FRONTIER_MISMATCH:claimed={claimed_labels}:expected={expected_labels}")
    elif claimed_frontier:
        dom_ok = False
        errors.append("NON_EMPTY_FRONTIER_WITHOUT_VERIFIED_CANDIDATES")

    verified = bounds_ok and dom_ok and opt_ok and cov_ok and (len(errors) == 0)
    return MultiObjectiveVerificationReport(
        verified=verified,
        instance_digest=instance.instance_digest,
        checked_candidates=len(evaluated_records),
        checked_non_dominated=len(claimed_frontier),
        dominance_consistent=dom_ok,
        bounds_consistent=bounds_ok,
        optimality_claims_consistent=opt_ok,
        coverage_claims_consistent=cov_ok,
        errors=tuple(errors),
    )


def execute_lexicographic_optimization(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    objective_specs: Sequence[ObjectiveSpecification],
    *,
    solver_family: str = "SciPy_HiGHS",
    budget: CampaignResourceBudget | None = None,
    factory_id: str = "FAC-01",
    requested_by: str = "mo_lexicographic",
    app_job_prefix: str = "LEX",
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
    adapter: SolverAdapter | None = None,
    stage_adapters: Mapping[int, SolverAdapter] | None = None,
) -> LexicographicOptimizationResult:
    """Execute a budgeted hierarchical lexicographic optimization campaign."""
    t_start = time.perf_counter()
    active_budget = budget or CampaignResourceBudget()

    # Order objectives by priority_rank if provided, preserving input order on ties
    ordered = tuple(
        sorted(
            objective_specs,
            key=lambda s: (s.priority_rank is None, s.priority_rank or 0),
        )
    )

    adm = validate_instance_admission(
        registry, instance, scenario=scenario, parent_instance=parent_instance
    )
    if adm.status != RequestAdmissionStatus.ADMITTED:
        status = (
            CampaignStatus.UNSUPPORTED_CAPABILITY
            if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY
            else CampaignStatus.INVALID_REQUEST
        )
        return LexicographicOptimizationResult(
            instance_digest=instance.instance_digest,
            ordered_objectives=ordered,
            status=status,
            publication_status=ResultPublicationStatus.WITHHELD,
            errors=adm.errors,
        )

    obj_errs, is_unsup = _validate_mo_objectives(registry, instance, ordered)
    if obj_errs:
        return LexicographicOptimizationResult(
            instance_digest=instance.instance_digest,
            ordered_objectives=ordered,
            status=(
                CampaignStatus.UNSUPPORTED_CAPABILITY
                if is_unsup
                else CampaignStatus.INVALID_REQUEST
            ),
            publication_status=ResultPublicationStatus.WITHHELD,
            errors=tuple(obj_errs),
        )

    subproblems: list[SubproblemExecutionRecord] = []
    acc_caps: dict[str, Any] = {}
    acc_floors: dict[str, Any] = {}
    last_cand: CandidateSolution | None = None
    last_vec: dict[str, Any] | None = None
    limitations: list[str] = []
    errors: list[str] = []
    all_stages_proven_opt = True
    any_tol_opt = False
    used_sub = 0

    for stage_idx, spec in enumerate(ordered):
        elapsed = time.perf_counter() - t_start
        remaining = active_budget.total_campaign_time_limit_s - elapsed
        if used_sub >= active_budget.max_subproblems or remaining <= 1e-6:
            limitations.append(
                f"CAMPAIGN_BUDGET_EXHAUSTED_BEFORE_STAGE:{stage_idx}:{spec.objective_id}"
            )
            return LexicographicOptimizationResult(
                instance_digest=instance.instance_digest,
                ordered_objectives=ordered,
                status=CampaignStatus.PARTIAL_BUDGET_EXHAUSTED,
                publication_status=ResultPublicationStatus.WITHHELD,
                subproblems=tuple(subproblems),
                final_candidate=last_cand,
                final_objective_vector=last_vec,
                optimality_qualification=(
                    OptimalityQualification.FEASIBLE_INCUMBENT_ONLY
                    if last_cand is not None
                    else OptimalityQualification.NOT_AVAILABLE
                ),
                lexicographic_optimality_proven=False,
                budget_used_subproblems=used_sub,
                budget_elapsed_s=round(elapsed, 6),
                limitations=tuple(limitations),
                errors=tuple(errors),
            )

        stage_tl = min(active_budget.per_solve_time_limit_s, remaining)
        req = OptimizationExecutionRequest(
            app_job_id=f"{app_job_prefix}-STAGE{stage_idx + 1}-{spec.objective_id}",
            instance_digest=instance.instance_digest,
            objective_spec=spec,
            solver_config=SolverConfigurationDescriptor(
                solver_family=solver_family,
                requested_time_limit_s=stage_tl,
                requested_mip_rel_gap=active_budget.requested_mip_rel_gap,
                requested_threads=active_budget.requested_threads,
                requested_seed=active_budget.requested_seed,
            ),
            factory_id=factory_id,
            requested_by=requested_by,
        )
        cur_adapter = (
            stage_adapters.get(stage_idx, adapter) if stage_adapters is not None else adapter
        )
        caps_snap = dict(acc_caps) if acc_caps else None
        floors_snap = dict(acc_floors) if acc_floors else None

        rec, cand, rep = execute_optimization_request(
            registry,
            req,
            instance,
            objective_caps=caps_snap,
            objective_floors=floors_snap,
            scenario=scenario,
            parent_instance=parent_instance,
            adapter=cur_adapter,
        )
        used_sub += 1
        stage_label = f"STAGE-{stage_idx + 1}-{spec.objective_id}"
        qual = classify_optimality_qualification(rec, active_budget.requested_mip_rel_gap)

        stage_vec: dict[str, Any] | None = None
        stage_errs = list(rec.errors)
        if rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE and cand is not None:
            ok_all, vec, verrs = _recompute_all_objectives_for_candidate(
                registry,
                instance,
                cand,
                ordered,
                objective_caps=caps_snap,
                objective_floors=floors_snap,
                scenario=scenario,
                parent_instance=parent_instance,
            )
            if ok_all:
                stage_vec = vec
            else:
                stage_errs.extend(verrs)

        subproblems.append(
            SubproblemExecutionRecord(
                subproblem_label=stage_label,
                objective_id=spec.objective_id,
                objective_sense=spec.sense,
                applied_objective_caps=caps_snap,
                applied_objective_floors=floors_snap,
                applied_time_limit_s=stage_tl,
                receipt=rec,
                optimality_qualification=qual,
                candidate_digest=cand.candidate_digest if cand else None,
                verification_report_digest=rep.report_digest if rep else None,
                recomputed_objectives=stage_vec,
                errors=tuple(stage_errs),
            )
        )

        if (
            rec.disposition != ExecutionDisposition.VERIFIED_FEASIBLE
            or cand is None
            or stage_vec is None
        ):
            errors.extend(stage_errs or [f"STAGE_FAILED:{stage_label}:{rec.disposition.value}"])
            if rec.disposition == ExecutionDisposition.NATIVE_INFEASIBLE:
                fail_status = CampaignStatus.INFEASIBLE
            elif rec.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY:
                fail_status = CampaignStatus.UNSUPPORTED_CAPABILITY
            else:
                fail_status = CampaignStatus.FAILED
            return LexicographicOptimizationResult(
                instance_digest=instance.instance_digest,
                ordered_objectives=ordered,
                status=fail_status,
                publication_status=ResultPublicationStatus.WITHHELD,
                subproblems=tuple(subproblems),
                final_candidate=last_cand,
                final_objective_vector=last_vec,
                optimality_qualification=OptimalityQualification.NOT_AVAILABLE,
                lexicographic_optimality_proven=False,
                budget_used_subproblems=used_sub,
                budget_elapsed_s=round(time.perf_counter() - t_start, 6),
                errors=tuple(errors),
                limitations=tuple(limitations),
            )

        if qual == OptimalityQualification.FEASIBLE_INCUMBENT_ONLY:
            all_stages_proven_opt = False
            limitations.append(
                f"PREDECESSOR_STAGE_NOT_PROVEN_OPTIMAL:{spec.objective_id}:"
                "lexicographic_optimality_not_proven"
            )
        elif qual == OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE:
            any_tol_opt = True

        last_cand = cand
        last_vec = stage_vec

        # Bind achieved value for subsequent hierarchical stages
        achieved = stage_vec[spec.objective_id]
        if spec.sense == "minimize":
            acc_caps[spec.objective_id] = achieved
        else:
            acc_floors[spec.objective_id] = achieved

    if last_cand is None or last_vec is None:
        return LexicographicOptimizationResult(
            instance_digest=instance.instance_digest,
            ordered_objectives=ordered,
            status=CampaignStatus.FAILED,
            publication_status=ResultPublicationStatus.WITHHELD,
            subproblems=tuple(subproblems),
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=("NO_VERIFIED_FINAL_CANDIDATE",),
            limitations=tuple(limitations),
        )
    if not all_stages_proven_opt:
        final_qual = OptimalityQualification.FEASIBLE_INCUMBENT_ONLY
        lex_proven = False
    elif any_tol_opt:
        final_qual = OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
        lex_proven = True
    else:
        final_qual = OptimalityQualification.SOLVER_PROVEN_OPTIMAL
        lex_proven = True

    final_rec = ParetoCandidateRecord(
        candidate_label=subproblems[-1].subproblem_label,
        candidate_digest=last_cand.candidate_digest,
        subproblem_label=subproblems[-1].subproblem_label,
        objective_vector=last_vec,
        objective_units={s.objective_id: s.unit for s in ordered},
        is_non_dominated=True,
        optimality_qualification=final_qual,
        verified_feasible=True,
    )
    ver_rep = verify_multi_objective_result(
        registry,
        instance,
        objective_specs=ordered,
        evaluated_records=(final_rec,),
        claimed_frontier=(final_rec,),
        candidates_by_label={final_rec.candidate_label: last_cand},
        subproblems=subproblems,
        claimed_lexicographic_optimal=lex_proven,
        claimed_globally_complete=False,
        scenario=scenario,
        parent_instance=parent_instance,
    )
    pub = (
        ResultPublicationStatus.PUBLISHED if ver_rep.verified else ResultPublicationStatus.WITHHELD
    )
    return LexicographicOptimizationResult(
        instance_digest=instance.instance_digest,
        ordered_objectives=ordered,
        status=CampaignStatus.COMPLETE if ver_rep.verified else CampaignStatus.FAILED,
        publication_status=pub,
        subproblems=tuple(subproblems),
        final_candidate=last_cand,
        final_objective_vector=last_vec,
        optimality_qualification=final_qual,
        lexicographic_optimality_proven=lex_proven,
        contains_simulated_fault_evidence=any(sp.receipt.is_simulated_fault for sp in subproblems),
        budget_used_subproblems=used_sub,
        budget_elapsed_s=round(time.perf_counter() - t_start, 6),
        verification_report=ver_rep,
        errors=ver_rep.errors,
        limitations=tuple(limitations),
    )


def execute_epsilon_constraint_optimization(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    primary_objective: ObjectiveSpecification,
    constrained_objectives: Sequence[ObjectiveSpecification],
    epsilon_grid: Sequence[Mapping[str, Any]],
    *,
    solver_family: str = "SciPy_HiGHS",
    budget: CampaignResourceBudget | None = None,
    factory_id: str = "FAC-01",
    requested_by: str = "mo_epsilon",
    app_job_prefix: str = "EPS",
    tolerances: Mapping[str, float] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
    adapter: SolverAdapter | None = None,
    sample_adapters: Mapping[int, SolverAdapter] | None = None,
) -> EpsilonConstraintResult:
    """Execute a budgeted finite epsilon-constraint trade-off campaign."""
    t_start = time.perf_counter()
    active_budget = budget or CampaignResourceBudget()
    con_specs = tuple(constrained_objectives)
    all_specs = (primary_objective, *con_specs)

    adm = validate_instance_admission(
        registry, instance, scenario=scenario, parent_instance=parent_instance
    )
    if adm.status != RequestAdmissionStatus.ADMITTED:
        status = (
            CampaignStatus.UNSUPPORTED_CAPABILITY
            if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY
            else CampaignStatus.INVALID_REQUEST
        )
        return EpsilonConstraintResult(
            instance_digest=instance.instance_digest,
            primary_objective=primary_objective,
            constrained_objectives=con_specs,
            status=status,
            publication_status=ResultPublicationStatus.WITHHELD,
            errors=adm.errors,
        )

    obj_errs, is_unsup = _validate_mo_objectives(registry, instance, all_specs)
    if obj_errs:
        return EpsilonConstraintResult(
            instance_digest=instance.instance_digest,
            primary_objective=primary_objective,
            constrained_objectives=con_specs,
            status=(
                CampaignStatus.UNSUPPORTED_CAPABILITY
                if is_unsup
                else CampaignStatus.INVALID_REQUEST
            ),
            publication_status=ResultPublicationStatus.WITHHELD,
            errors=tuple(obj_errs),
        )

    if not epsilon_grid:
        return EpsilonConstraintResult(
            instance_digest=instance.instance_digest,
            primary_objective=primary_objective,
            constrained_objectives=con_specs,
            status=CampaignStatus.INVALID_REQUEST,
            publication_status=ResultPublicationStatus.WITHHELD,
            errors=("EMPTY_EPSILON_GRID",),
        )
    if len(epsilon_grid) > active_budget.max_epsilon_samples:
        return EpsilonConstraintResult(
            instance_digest=instance.instance_digest,
            primary_objective=primary_objective,
            constrained_objectives=con_specs,
            status=CampaignStatus.INVALID_REQUEST,
            publication_status=ResultPublicationStatus.WITHHELD,
            errors=(
                f"EPSILON_GRID_EXCEEDS_BUDGET:{len(epsilon_grid)}>{active_budget.max_epsilon_samples}",
            ),
        )

    # Validate every epsilon point upfront before solving
    con_by_id = {s.objective_id: s for s in con_specs}
    for idx, pt in enumerate(epsilon_grid):
        if not isinstance(pt, Mapping) or set(pt.keys()) != set(con_by_id.keys()):
            return EpsilonConstraintResult(
                instance_digest=instance.instance_digest,
                primary_objective=primary_objective,
                constrained_objectives=con_specs,
                status=CampaignStatus.INVALID_REQUEST,
                publication_status=ResultPublicationStatus.WITHHELD,
                errors=(f"INVALID_EPSILON_POINT_KEYS:index={idx}",),
            )
        for oid, val in pt.items():
            try:
                _to_exact_or_float(val, f"epsilon[{idx}][{oid}]")
            except ValueError as exc:
                return EpsilonConstraintResult(
                    instance_digest=instance.instance_digest,
                    primary_objective=primary_objective,
                    constrained_objectives=con_specs,
                    status=CampaignStatus.INVALID_REQUEST,
                    publication_status=ResultPublicationStatus.WITHHELD,
                    errors=(f"INVALID_EPSILON_VALUE:index={idx}:{exc}",),
                )

    subproblems: list[SubproblemExecutionRecord] = []
    raw_feasible_items: list[dict[str, Any]] = []
    cands_by_label: dict[str, CandidateSolution] = {}
    limitations: list[str] = [
        "FINITE_EPSILON_SAMPLING_ONLY:"
        "non_dominated_set_is_relative_to_evaluated_samples_not_globally_complete"
    ]
    errors: list[str] = []
    used_sub = 0
    budget_exhausted = False

    for idx, pt in enumerate(epsilon_grid):
        elapsed = time.perf_counter() - t_start
        remaining = active_budget.total_campaign_time_limit_s - elapsed
        if used_sub >= active_budget.max_subproblems or remaining <= 1e-6:
            budget_exhausted = True
            limitations.append(f"CAMPAIGN_BUDGET_EXHAUSTED_BEFORE_SAMPLE:{idx}")
            break

        caps: dict[str, Any] = {}
        floors: dict[str, Any] = {}
        for oid, spec in con_by_id.items():
            if spec.sense == "minimize":
                caps[oid] = pt[oid]
            else:
                floors[oid] = pt[oid]

        sample_tl = min(active_budget.per_solve_time_limit_s, remaining)
        label = f"EPS-{idx + 1}"
        req = OptimizationExecutionRequest(
            app_job_id=f"{app_job_prefix}-{label}",
            instance_digest=instance.instance_digest,
            objective_spec=primary_objective,
            solver_config=SolverConfigurationDescriptor(
                solver_family=solver_family,
                requested_time_limit_s=sample_tl,
                requested_mip_rel_gap=active_budget.requested_mip_rel_gap,
                requested_threads=active_budget.requested_threads,
                requested_seed=active_budget.requested_seed,
            ),
            factory_id=factory_id,
            requested_by=requested_by,
        )
        cur_adapter = sample_adapters.get(idx, adapter) if sample_adapters is not None else adapter
        caps_arg = caps if caps else None
        floors_arg = floors if floors else None

        rec, cand, rep = execute_optimization_request(
            registry,
            req,
            instance,
            objective_caps=caps_arg,
            objective_floors=floors_arg,
            scenario=scenario,
            parent_instance=parent_instance,
            adapter=cur_adapter,
        )
        used_sub += 1
        qual = classify_optimality_qualification(rec, active_budget.requested_mip_rel_gap)
        sp_errs = list(rec.errors)
        sp_vec: dict[str, Any] | None = None

        if rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE and cand is not None:
            ok_all, vec, verrs = _recompute_all_objectives_for_candidate(
                registry,
                instance,
                cand,
                all_specs,
                objective_caps=caps_arg,
                objective_floors=floors_arg,
                scenario=scenario,
                parent_instance=parent_instance,
            )
            if ok_all:
                sp_vec = vec
                cands_by_label[label] = cand
                raw_feasible_items.append(
                    {
                        "candidate_label": label,
                        "candidate_digest": cand.candidate_digest,
                        "subproblem_label": label,
                        "objective_vector": vec,
                        "objective_units": {s.objective_id: s.unit for s in all_specs},
                        "optimality_qualification": qual,
                        "verified_feasible": True,
                    }
                )
            else:
                sp_errs.extend(verrs)
        else:
            limitations.append(f"EPSILON_SAMPLE_NON_FEASIBLE:{label}:{rec.disposition.value}")

        subproblems.append(
            SubproblemExecutionRecord(
                subproblem_label=label,
                objective_id=primary_objective.objective_id,
                objective_sense=primary_objective.sense,
                applied_objective_caps=caps_arg,
                applied_objective_floors=floors_arg,
                applied_time_limit_s=sample_tl,
                receipt=rec,
                optimality_qualification=qual,
                candidate_digest=cand.candidate_digest if cand else None,
                verification_report_digest=rep.report_digest if rep else None,
                recomputed_objectives=sp_vec,
                errors=tuple(sp_errs),
            )
        )

    if raw_feasible_items:
        labeled, frontier = classify_pareto_dominance(
            raw_feasible_items, all_specs, tolerances=tolerances
        )
    else:
        labeled, frontier = (), ()

    ver_rep = verify_multi_objective_result(
        registry,
        instance,
        objective_specs=all_specs,
        evaluated_records=labeled,
        claimed_frontier=frontier,
        candidates_by_label=cands_by_label,
        subproblems=subproblems,
        claimed_lexicographic_optimal=False,
        claimed_globally_complete=False,
        tolerances=tolerances,
        scenario=scenario,
        parent_instance=parent_instance,
    )

    if budget_exhausted:
        final_status = CampaignStatus.PARTIAL_BUDGET_EXHAUSTED
        pub = ResultPublicationStatus.WITHHELD
    elif not raw_feasible_items:
        if all(
            sp.receipt.disposition == ExecutionDisposition.NATIVE_INFEASIBLE for sp in subproblems
        ):
            final_status = CampaignStatus.INFEASIBLE
        elif any(
            sp.receipt.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
            for sp in subproblems
        ):
            final_status = CampaignStatus.UNSUPPORTED_CAPABILITY
        else:
            final_status = CampaignStatus.FAILED
        pub = ResultPublicationStatus.WITHHELD
    elif not ver_rep.verified:
        final_status = CampaignStatus.FAILED
        pub = ResultPublicationStatus.WITHHELD
        errors.extend(ver_rep.errors)
    else:
        final_status = CampaignStatus.COMPLETE
        pub = ResultPublicationStatus.PUBLISHED

    return EpsilonConstraintResult(
        instance_digest=instance.instance_digest,
        primary_objective=primary_objective,
        constrained_objectives=con_specs,
        status=final_status,
        publication_status=pub,
        coverage_claim=ParetoCoverageClaim.EVALUATED_SET_NON_DOMINATED_ONLY,
        is_globally_pareto_complete=False,
        contains_simulated_fault_evidence=any(sp.receipt.is_simulated_fault for sp in subproblems),
        subproblems=tuple(subproblems),
        evaluated_candidates=labeled,
        non_dominated_frontier=frontier,
        verified_candidates_by_label=cands_by_label if cands_by_label else None,
        budget_used_subproblems=used_sub,
        budget_elapsed_s=round(time.perf_counter() - t_start, 6),
        verification_report=ver_rep,
        errors=tuple(errors),
        limitations=tuple(limitations),
    )
