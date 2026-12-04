"""Controlled Optimization Execution Authority (OR-WP04 integrity closure).

Closes OR-WP04-F01 through F03 & bounded extraction/normalization checks:
- F01: Validates native solver objective & bound claims (with sign
  normalization for maximize) against independently recomputed objectives.
  Contradictory native claims return NATIVE_OBJECTIVE_CLAIM_MISMATCH + WITHHELD
  while preserving is_independently_verified_feasible=True when feasible.
- F02: Contains adapter RuntimeError/Exception failures into typed WITHHELD
  SOLVER_EXECUTION_FAILURE receipts without swallowing BaseException signals.
- F03: Revalidates OptimizationExecutionRequest & SolverConfigurationDescriptor
  at entry (catching model_copy bypasses) and rejects unsupported solver_family.
- Structured variable identity extraction (alloc_vars, act_vars, start_vars)
  immune to colons or special characters in entity IDs.
- Exact Decimal conversion via Decimal(str(raw_val)) without arbitrary 12-digit
  truncation.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from .allocation_verifier import verify_allocation_candidate
from .attestation import build_effective_solver_policy
from .compiler import CompilationError, compile_allocation_instance, compile_scheduling_instance
from .contracts import (
    CandidateExtractionStatus,
    IndependentVerificationStatus,
    MathFamily,
    NativeTerminationStatus,
    NumericalPolicyDescriptor,
    NumericalPolicyId,
    OptimizationExecutionRequest,
    OptimizationInstance,
    ResultPublicationStatus,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
)
from .cpsat_adapter import CpSatSchedulingAdapter, OptionalSolverUnavailableError
from .cpsat_compiler import compile_scheduling_cpsat_model
from .execution_contracts import (
    CompiledLinearModel,
    CompiledSchedulingIntervalModel,
    ExecutionDisposition,
    ExecutionTimingMetrics,
    OptimizationExecutionReceipt,
    RawNativeOutcome,
)
from .highs_adapter import SciPyHiGHSAdapter, SolverAdapter
from .numerical import NumericalValidationError, extract_integer_candidate, validate_integer_tick
from .registry import OptimizationRegistry
from .scheduling_verifier import verify_scheduling_candidate
from .verification_contracts import (
    CandidateSolution,
    IndependentVerificationReport,
    VerificationDisposition,
)

_EXACT_ALLOC_POLICIES = {
    NumericalPolicyId.DEC_1E12_1E18_EXACT,
    NumericalPolicyId.IRON_KL_EXACT,
}
_SUPPORTED_HIGHS_FAMILIES = frozenset({"SciPy_HiGHS", "HiGHS_LP", "HiGHS_MILP"})
_SUPPORTED_CPSAT_FAMILIES = frozenset({"OR_Tools_CP_SAT", "CP_SAT"})
_ALL_SUPPORTED_FAMILIES = _SUPPORTED_HIGHS_FAMILIES | _SUPPORTED_CPSAT_FAMILIES


class CandidateExtractionError(ValueError):
    """Raised when a native vector fails strict candidate extraction."""


def _float_to_exact_decimal(raw_val: float, int_tol: float) -> Decimal:
    """Convert finite native float to Decimal without arbitrary 12-digit rounding."""
    if not math.isfinite(raw_val):
        raise CandidateExtractionError(f"Non-finite native value: {raw_val!r}")
    if abs(raw_val) <= int_tol:
        return Decimal(0)
    nearest = round(raw_val)
    if abs(raw_val - nearest) <= int_tol:
        return Decimal(int(nearest))
    return Decimal(str(raw_val))


def extract_candidate_from_native(
    instance: OptimizationInstance,
    compiled: CompiledLinearModel,
    raw_outcome: RawNativeOutcome,
    policy: NumericalPolicyDescriptor,
) -> CandidateSolution:
    """Reconstruct CandidateSolution using structured source-to-native index maps."""
    if raw_outcome.raw_x is None:
        raise CandidateExtractionError("MISSING_NATIVE_INCUMBENT_VECTOR")
    raw_x = raw_outcome.raw_x
    if len(raw_x) != len(compiled.variable_names):
        raise CandidateExtractionError(
            f"NATIVE_VECTOR_LENGTH_MISMATCH:{len(raw_x)}!={len(compiled.variable_names)}"
        )
    for idx, v in enumerate(raw_x):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise CandidateExtractionError(f"NONFINITE_NATIVE_VALUE:{compiled.variable_names[idx]}")

    meta = compiled.metadata
    family = meta["family"]
    raw_evidence = {
        "solver_name": raw_outcome.solver_name,
        "solver_version": raw_outcome.solver_version,
        "raw_status_code": raw_outcome.raw_status_code,
        "raw_vector": {
            compiled.variable_names[i]: float(raw_x[i]) for i in range(len(compiled.variable_names))
        },
        "native_objective": raw_outcome.native_objective,
        "native_bound": raw_outcome.native_bound,
    }

    if family == "allocation":
        exact = instance.numerical_policy_id in _EXACT_ALLOC_POLICIES
        allocs: dict[tuple[str, str], Decimal | float] = {}
        acts: dict[tuple[str, str], int] = {}

        for col_idx, order_id, res_id in meta["alloc_vars"]:
            idx = int(col_idx)
            arc = (str(order_id), str(res_id))
            vkind = compiled.variable_kinds[idx]
            val = float(raw_x[idx])
            if vkind == "integer":
                try:
                    ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
                except NumericalValidationError as exc:
                    raise CandidateExtractionError(str(exc)) from exc
                if not ext.accepted or ext.extracted_int is None:
                    raise CandidateExtractionError(
                        f"FRACTIONAL_INTEGER_VAR:{compiled.variable_names[idx]}:{val}"
                    )
                allocs[arc] = Decimal(ext.extracted_int) if exact else float(ext.extracted_int)
            elif exact:
                allocs[arc] = _float_to_exact_decimal(val, policy.int_extraction_tol)
            else:
                allocs[arc] = 0.0 if abs(val) <= policy.feasibility_tol else val

        if meta["has_activations"]:
            for col_idx, order_id, res_id in meta["act_vars"]:
                idx = int(col_idx)
                arc = (str(order_id), str(res_id))
                val = float(raw_x[idx])
                try:
                    ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
                except NumericalValidationError as exc:
                    raise CandidateExtractionError(str(exc)) from exc
                if not ext.accepted or ext.extracted_int not in (0, 1):
                    raise CandidateExtractionError(
                        f"FRACTIONAL_BINARY_VAR:{compiled.variable_names[idx]}:{val}"
                    )
                acts[arc] = ext.extracted_int

        var_values: dict[str, Any] = {"allocations": allocs}
        if meta["has_activations"]:
            var_values["activations"] = acts
        if meta.get("has_shortage"):
            shorts: dict[str, Decimal | float] = {}
            for col_idx, ord_id in meta["shortage_vars"]:
                val = float(raw_x[int(col_idx)])
                if exact:
                    shorts[str(ord_id)] = _float_to_exact_decimal(val, policy.int_extraction_tol)
                else:
                    shorts[str(ord_id)] = 0.0 if abs(val) <= policy.feasibility_tol else val
            var_values["shortages"] = shorts
        if meta.get("has_beams"):
            bms: dict[tuple[str, str], int] = {}
            for col_idx, order_id, res_id in meta["beam_vars"]:
                idx = int(col_idx)
                val = float(raw_x[idx])
                try:
                    ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
                except NumericalValidationError as exc:
                    raise CandidateExtractionError(str(exc)) from exc
                if not ext.accepted or ext.extracted_int is None or ext.extracted_int < 0:
                    raise CandidateExtractionError(
                        f"FRACTIONAL_BEAM_VAR:{compiled.variable_names[idx]}:{val}"
                    )
                bms[(str(order_id), str(res_id))] = ext.extracted_int
            var_values["beams"] = bms
    else:
        m = str(meta["machine"])
        proc_map = meta["proc_ticks"]
        assigns: dict[str, str] = {}
        starts: dict[str, int] = {}
        ends: dict[str, int] = {}
        for col_idx, job_id in meta["start_vars"]:
            idx = int(col_idx)
            j = str(job_id)
            val = float(raw_x[idx])
            try:
                ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
            except NumericalValidationError as exc:
                raise CandidateExtractionError(str(exc)) from exc
            if not ext.accepted or ext.extracted_int is None:
                raise CandidateExtractionError(f"FRACTIONAL_START_TICK:{j}:{val}")
            assigns[j] = m
            starts[j] = ext.extracted_int
            ends[j] = ext.extracted_int + int(proc_map[j])
        var_values = {"assignments": assigns, "start_ticks": starts, "end_ticks": ends}

    return CandidateSolution(
        candidate_id=f"CAND-{instance.instance_id}",
        instance_digest=instance.instance_digest,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        variable_values=var_values,
        raw_candidate_evidence=raw_evidence,
    )


def extract_candidate_from_cpsat(
    instance: OptimizationInstance,
    compiled: CompiledSchedulingIntervalModel,
    raw_outcome: RawNativeOutcome,
) -> CandidateSolution:
    """Extract and strictly validate a scheduling CandidateSolution from CP-SAT."""
    payload = raw_outcome.raw_solution_payload
    if not isinstance(payload, Mapping):
        raise CandidateExtractionError("CP_SAT_MISSING_SOLUTION_PAYLOAD")

    for req_k in ("assignments", "start_ticks", "end_ticks", "setup_start_ticks", "predecessors"):
        if req_k not in payload or not isinstance(payload[req_k], Mapping):
            raise CandidateExtractionError(f"CP_SAT_MISSING_PAYLOAD_FIELD:{req_k}")

    raw_assign = payload["assignments"]
    raw_starts = payload["start_ticks"]
    raw_ends = payload["end_ticks"]
    raw_setup_starts = payload["setup_start_ticks"]
    raw_preds = payload["predecessors"]

    assigns: dict[str, str] = {}
    starts: dict[str, int] = {}
    ends: dict[str, int] = {}
    setup_starts: dict[str, int] = {}
    preds: dict[str, str | None] = {}

    for j in compiled.jobs:
        if j not in raw_assign or not isinstance(raw_assign[j], str):
            raise CandidateExtractionError(f"CP_SAT_MISSING_ASSIGNMENT:{j}")
        if j not in raw_starts or j not in raw_ends or j not in raw_setup_starts:
            raise CandidateExtractionError(f"CP_SAT_MISSING_TIMING_FIELD:{j}")
        if j not in raw_preds:
            raise CandidateExtractionError(f"CP_SAT_MISSING_PREDECESSOR:{j}")
        try:
            s_val = validate_integer_tick(raw_starts[j], field_name=f"start_ticks[{j}]")
            e_val = validate_integer_tick(raw_ends[j], field_name=f"end_ticks[{j}]")
            ss_val = validate_integer_tick(
                raw_setup_starts[j], field_name=f"setup_start_ticks[{j}]"
            )
        except NumericalValidationError as exc:
            raise CandidateExtractionError(str(exc)) from exc
        pv = raw_preds[j]
        if pv is not None and not isinstance(pv, str):
            raise CandidateExtractionError(f"CP_SAT_INVALID_PREDECESSOR:{j}:{pv!r}")
        assigns[j] = raw_assign[j]
        starts[j] = s_val
        ends[j] = e_val
        setup_starts[j] = ss_val
        preds[j] = pv

    var_values = {
        "assignments": assigns,
        "start_ticks": starts,
        "end_ticks": ends,
        "setup_start_ticks": setup_starts,
        "predecessors": preds,
    }
    return CandidateSolution(
        candidate_id=f"CAND-{instance.instance_id}",
        instance_digest=instance.instance_digest,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        variable_values=var_values,
        raw_candidate_evidence={
            "solver_name": raw_outcome.solver_name,
            "raw_status_code": raw_outcome.raw_status_code,
        },
    )


def _check_native_objective_and_bound(
    raw_outcome: RawNativeOutcome,
    recomp_obj: Any,
    sense: str,
    policy: NumericalPolicyDescriptor,
    *,
    requires_milp: bool,
    requested_mip_rel_gap: float,
    negate_on_maximize: bool = True,
) -> tuple[float | None, float | None, bool, list[str]]:
    """Normalize native objective/bound & validate optimality evidence (F01 & F05)."""
    errs: list[str] = []
    sign = 1.0 if (sense == "minimize" or not negate_on_maximize) else -1.0

    raw_obj = raw_outcome.native_objective
    if raw_obj is None or isinstance(raw_obj, bool) or not math.isfinite(float(raw_obj)):
        errs.append("MISSING_OR_NONFINITE_NATIVE_OBJECTIVE")
        return None, None, False, errs

    norm_obj = sign * float(raw_obj)
    raw_bnd = raw_outcome.native_bound
    norm_bnd: float | None = None
    if raw_bnd is not None:
        if isinstance(raw_bnd, bool) or not math.isfinite(float(raw_bnd)):
            errs.append("NONFINITE_NATIVE_BOUND")
            return norm_obj, None, False, errs
        norm_bnd = sign * float(raw_bnd)

    # F05: Validate finite nonnegative mip_rel_gap when supplied
    raw_gap = raw_outcome.mip_rel_gap
    if raw_gap is not None:
        if isinstance(raw_gap, bool) or not math.isfinite(float(raw_gap)) or float(raw_gap) < 0.0:
            errs.append(f"INVALID_NEGATIVE_OR_NONFINITE_MIP_GAP:{raw_gap!r}")
            return norm_obj, norm_bnd, False, errs

    if recomp_obj is None:
        errs.append("MISSING_RECOMPUTED_OBJECTIVE")
        return norm_obj, norm_bnd, False, errs

    recomp_f = float(recomp_obj)
    tol = max(1e-6, policy.feasibility_tol, 1e-7 * max(1.0, abs(recomp_f)))

    if abs(norm_obj - recomp_f) > tol:
        errs.append(f"NATIVE_OBJECTIVE_CLAIM_MISMATCH:native={norm_obj}:recomputed={recomp_f}")
        return norm_obj, norm_bnd, False, errs

    if norm_bnd is not None:
        if sense == "minimize" and norm_bnd > recomp_f + tol:
            errs.append(f"CONTRADICTORY_LOWER_BOUND:bound={norm_bnd}:recomputed={recomp_f}")
            return norm_obj, norm_bnd, False, errs
        if sense == "maximize" and norm_bnd < recomp_f - tol:
            errs.append(f"CONTRADICTORY_UPPER_BOUND:bound={norm_bnd}:recomputed={recomp_f}")
            return norm_obj, norm_bnd, False, errs

    # F05: Verify MILP optimal termination consistency with gap and bound
    if raw_outcome.native_status == NativeTerminationStatus.NATIVE_OPTIMAL and requires_milp:
        gap_tol = max(requested_mip_rel_gap, 1e-6) + 1e-6
        if raw_gap is not None and float(raw_gap) > gap_tol:
            errs.append(f"OPTIMAL_STATUS_EXCEEDS_REQUESTED_GAP:{raw_gap}>{requested_mip_rel_gap}")
            return norm_obj, norm_bnd, False, errs
        if norm_bnd is not None:
            implied_gap = abs(norm_obj - norm_bnd) / max(1.0, abs(norm_obj))
            if implied_gap > gap_tol:
                errs.append(
                    f"OPTIMAL_STATUS_BOUND_GAP_MISMATCH:implied={implied_gap:.6g}>tol={gap_tol:.6g}"
                )
                return norm_obj, norm_bnd, False, errs

    return norm_obj, norm_bnd, True, []


def execute_optimization_request(
    registry: OptimizationRegistry,
    request: OptimizationExecutionRequest,
    instance: OptimizationInstance,
    *,
    objective_caps: Mapping[str, Any] | None = None,
    objective_floors: Mapping[str, Any] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
    adapter: SolverAdapter | None = None,
) -> tuple[
    OptimizationExecutionReceipt, CandidateSolution | None, IndependentVerificationReport | None
]:
    """Execute a controlled native solve followed by mandatory independent verification."""
    t_total_0 = time.perf_counter()
    req_family_raw = getattr(request.solver_config, "solver_family", "SciPy_HiGHS")
    default_adapter: Any = (
        CpSatSchedulingAdapter()
        if req_family_raw in _SUPPORTED_CPSAT_FAMILIES
        else SciPyHiGHSAdapter()
    )
    active_adapter: Any = adapter if adapter is not None else default_adapter

    # F03: Revalidate request & solver_config at trusted execution boundary
    try:
        validated_req = OptimizationExecutionRequest.model_validate(request.model_dump())
        validated_cfg = SolverConfigurationDescriptor.model_validate(
            validated_req.solver_config.model_dump()
        )
    except (ValidationError, ValueError) as exc:
        rec = OptimizationExecutionReceipt(
            request_id=request.request_id,
            instance_digest=instance.instance_digest,
            solver_family=active_adapter.solver_family,
            solver_version=active_adapter.solver_version,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.INVALID_REQUEST,
            errors=(f"INVALID_EXECUTION_REQUEST:{exc}",),
        )
        return rec, None, None

    req_family = validated_cfg.solver_family
    allowed_families = (
        _ALL_SUPPORTED_FAMILIES
        if adapter is None
        else (_ALL_SUPPORTED_FAMILIES | {active_adapter.solver_family})
    )
    if req_family not in allowed_families:
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            solver_family=req_family,
            requested_solver_family=req_family,
            applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
            solver_version=active_adapter.solver_version,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.UNSUPPORTED_CAPABILITY,
            errors=(f"UNSUPPORTED_SOLVER_FAMILY:{req_family}",),
        )
        return rec, None, None

    is_cpsat = req_family in _SUPPORTED_CPSAT_FAMILIES
    if adapter is None:
        active_adapter = CpSatSchedulingAdapter() if is_cpsat else SciPyHiGHSAdapter()

    if validated_req.instance_digest != instance.instance_digest:
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=req_family,
            applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
            solver_version=active_adapter.solver_version,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.INVALID_REQUEST,
            errors=("REQUEST_INSTANCE_DIGEST_MISMATCH",),
        )
        return rec, None, None

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    policy = registry.get_policy(instance.numerical_policy_id)
    if form is None or policy is None:
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=req_family,
            applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
            solver_version=active_adapter.solver_version,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.UNSUPPORTED_CAPABILITY,
            errors=("UNREGISTERED_FORMULATION_OR_POLICY",),
        )
        return rec, None, None

    # Enforce solver family vs problem family capability BEFORE compilation/invocation
    if is_cpsat and form.family != MathFamily.SCHEDULING:
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=req_family,
            applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
            solver_version=active_adapter.solver_version,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.UNSUPPORTED_CAPABILITY,
            errors=("SOLVER_CAPABILITY_MISMATCH:CP_SAT_NOT_AUTHORIZED_FOR_ALLOCATION",),
        )
        return rec, None, None

    # 2. Deterministic compilation (distinct LP/MILP vs CP-SAT interval compilation)
    t_comp_0 = time.perf_counter()
    compiled_lin: CompiledLinearModel | None = None
    compiled_cpsat: CompiledSchedulingIntervalModel | None = None
    try:
        if is_cpsat:
            compiled_cpsat = compile_scheduling_cpsat_model(
                registry,
                instance,
                validated_req.objective_spec,
                objective_caps=objective_caps,
                objective_floors=objective_floors,
                scenario=scenario,
                parent_instance=parent_instance,
            )
        elif form.family == MathFamily.ALLOCATION:
            compiled_lin = compile_allocation_instance(
                registry,
                instance,
                validated_req.objective_spec,
                objective_caps=objective_caps,
                objective_floors=objective_floors,
                scenario=scenario,
                parent_instance=parent_instance,
            )
        else:
            if objective_floors:
                raise CompilationError(
                    "UNSUPPORTED_CAPABILITY",
                    "Scheduling objective floors require OR_Tools_CP_SAT backend.",
                )
            compiled_lin = compile_scheduling_instance(
                registry,
                instance,
                validated_req.objective_spec,
                objective_caps=objective_caps,
                scenario=scenario,
                parent_instance=parent_instance,
            )
    except (CompilationError, ValidationError, ValueError) as exc:
        code = exc.code if isinstance(exc, CompilationError) else "INVALID_REQUEST"
        disp = (
            ExecutionDisposition.UNSUPPORTED_CAPABILITY
            if code == "UNSUPPORTED_CAPABILITY"
            else ExecutionDisposition.INVALID_REQUEST
        )
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=req_family,
            applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
            solver_version=active_adapter.solver_version,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=disp,
            errors=(str(exc),),
        )
        return rec, None, None
    compile_dt = time.perf_counter() - t_comp_0

    compiled_digest = (
        compiled_cpsat.compiled_model_digest
        if compiled_cpsat is not None
        else compiled_lin.compiled_model_digest  # type: ignore[union-attr]
    )

    if compiled_lin is not None:
        n_bin = sum(1 for k in compiled_lin.variable_kinds if k == "binary")
        n_int = sum(1 for k in compiled_lin.variable_kinds if k == "integer")
        requires_milp = compiled_lin.requires_milp

        # F04: Enforce explicit solver capability compatibility BEFORE native invocation
        if req_family == "HiGHS_LP" and compiled_lin.requires_milp:
            rec = OptimizationExecutionReceipt(
                request_id=validated_req.request_id,
                instance_digest=instance.instance_digest,
                compiled_model_digest=compiled_digest,
                solver_family=active_adapter.solver_family,
                requested_solver_family=req_family,
                applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
                solver_version=active_adapter.solver_version,
                native_status=NativeTerminationStatus.EXECUTION_FAILURE,
                extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
                verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
                publication_status=ResultPublicationStatus.WITHHELD,
                disposition=ExecutionDisposition.UNSUPPORTED_CAPABILITY,
                errors=("SOLVER_CAPABILITY_MISMATCH:HiGHS_LP_CANNOT_SOLVE_MILP",),
            )
            return rec, None, None
        if req_family == "HiGHS_MILP" and not compiled_lin.requires_milp:
            rec = OptimizationExecutionReceipt(
                request_id=validated_req.request_id,
                instance_digest=instance.instance_digest,
                compiled_model_digest=compiled_digest,
                solver_family=active_adapter.solver_family,
                requested_solver_family=req_family,
                applied_solver_capability="NONE_REJECTED_BEFORE_SOLVE",
                solver_version=active_adapter.solver_version,
                native_status=NativeTerminationStatus.EXECUTION_FAILURE,
                extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
                verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
                publication_status=ResultPublicationStatus.WITHHELD,
                disposition=ExecutionDisposition.UNSUPPORTED_CAPABILITY,
                errors=("SOLVER_CAPABILITY_MISMATCH:HiGHS_MILP_REQUESTED_FOR_CONTINUOUS_LP",),
            )
            return rec, None, None

        applied_cap = (
            f"{active_adapter.solver_family}_MILP"
            if compiled_lin.requires_milp
            else f"{active_adapter.solver_family}_LP"
        )
    else:
        n_bin = 0
        n_int = 0
        requires_milp = True
        applied_cap = active_adapter.solver_family

    compiled_payload: Any = compiled_cpsat if compiled_cpsat is not None else compiled_lin

    # 3. F02: Contained native solver execution (does not swallow BaseException signals)
    t_solve_0 = time.perf_counter()
    try:
        raw_outcome = active_adapter.solve(compiled_payload, validated_cfg)
    except OptionalSolverUnavailableError as exc:
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            compiled_model_digest=compiled_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=req_family,
            applied_solver_capability="NONE_OPTIONAL_DEPENDENCY_MISSING",
            solver_version="unavailable",
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.UNSUPPORTED_CAPABILITY,
            errors=(str(exc),),
        )
        return rec, None, None
    except Exception as exc:
        solve_dt = time.perf_counter() - t_solve_0
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            compiled_model_digest=compiled_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=req_family,
            applied_solver_capability=applied_cap,
            solver_version=active_adapter.solver_version,
            requested_solver_config=validated_cfg,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.SOLVER_EXECUTION_FAILURE,
            timing=ExecutionTimingMetrics(
                compile_duration_s=compile_dt,
                solve_duration_s=solve_dt,
                extract_duration_s=0.0,
                verify_duration_s=0.0,
                total_duration_s=time.perf_counter() - t_total_0,
                num_variables=len(compiled_lin.variable_names) if compiled_lin else 0,
                num_binary_vars=n_bin,
                num_integer_vars=n_int,
                num_constraints=len(compiled_lin.constraint_names) if compiled_lin else 0,
                num_nonzeros=len(compiled_lin.a_triplets) if compiled_lin else 0,
                num_intervals=0,
            ),
            errors=(f"ADAPTER_EXECUTION_EXCEPTION:{type(exc).__name__}:{exc}",),
        )
        return rec, None, None

    def _timing(ext_dt: float, ver_dt: float) -> ExecutionTimingMetrics:
        if compiled_lin is not None:
            return ExecutionTimingMetrics(
                compile_duration_s=compile_dt,
                solve_duration_s=raw_outcome.solve_duration_s,
                extract_duration_s=ext_dt,
                verify_duration_s=ver_dt,
                total_duration_s=time.perf_counter() - t_total_0,
                num_variables=len(compiled_lin.variable_names),
                num_binary_vars=n_bin,
                num_integer_vars=n_int,
                num_constraints=len(compiled_lin.constraint_names),
                num_nonzeros=len(compiled_lin.a_triplets),
                num_intervals=0,
            )
        ms = raw_outcome.model_stats if isinstance(raw_outcome.model_stats, Mapping) else {}
        return ExecutionTimingMetrics(
            compile_duration_s=compile_dt,
            solve_duration_s=raw_outcome.solve_duration_s,
            extract_duration_s=ext_dt,
            verify_duration_s=ver_dt,
            total_duration_s=time.perf_counter() - t_total_0,
            num_variables=int(ms.get("num_variables", 0)),
            num_binary_vars=int(ms.get("num_binary_vars", 0)),
            num_integer_vars=int(ms.get("num_integer_vars", 0)),
            num_constraints=int(ms.get("num_constraints", 0)),
            num_nonzeros=int(ms.get("num_nonzeros", 0)),
            num_intervals=int(ms.get("num_intervals", 0)),
        )

    eff_policy = build_effective_solver_policy(
        requested_config=validated_cfg,
        effective_solver_family=raw_outcome.solver_name,
        applied_solver_capability=applied_cap,
        solver_version=raw_outcome.solver_version,
        requires_milp=requires_milp,
        applied_options=raw_outcome.applied_options,
        is_simulated_fault=raw_outcome.is_simulated_fault,
    )

    if raw_outcome.native_status in {
        NativeTerminationStatus.INFEASIBLE,
        NativeTerminationStatus.UNBOUNDED,
        NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE,
        NativeTerminationStatus.CANCELLED,
        NativeTerminationStatus.EXECUTION_FAILURE,
    }:
        disp_map = {
            NativeTerminationStatus.INFEASIBLE: ExecutionDisposition.NATIVE_INFEASIBLE,
            NativeTerminationStatus.UNBOUNDED: ExecutionDisposition.NATIVE_UNBOUNDED,
            NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE: (
                ExecutionDisposition.LIMIT_REACHED_WITHOUT_INCUMBENT
            ),
            NativeTerminationStatus.CANCELLED: ExecutionDisposition.SOLVER_EXECUTION_FAILURE,
            NativeTerminationStatus.EXECUTION_FAILURE: (
                ExecutionDisposition.SOLVER_EXECUTION_FAILURE
            ),
        }
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            compiled_model_digest=compiled_digest,
            solver_family=raw_outcome.solver_name,
            requested_solver_family=req_family,
            applied_solver_capability=applied_cap,
            solver_version=raw_outcome.solver_version,
            requested_solver_config=validated_cfg,
            applied_solver_config=raw_outcome.applied_options,
            effective_solver_policy=eff_policy,
            native_status=raw_outcome.native_status,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=disp_map[raw_outcome.native_status],
            is_simulated_fault=raw_outcome.is_simulated_fault,
            objective_id=validated_req.objective_spec.objective_id,
            objective_unit=validated_req.objective_spec.unit,
            numerical_policy_id=instance.numerical_policy_id,
            timing=_timing(0.0, 0.0),
            errors=(raw_outcome.raw_message,),
        )
        return rec, None, None

    # 4. Raw candidate extraction
    t_ext_0 = time.perf_counter()
    try:
        if compiled_cpsat is not None:
            candidate = extract_candidate_from_cpsat(instance, compiled_cpsat, raw_outcome)
        else:
            candidate = extract_candidate_from_native(
                instance,
                compiled_lin,  # type: ignore[arg-type]
                raw_outcome,
                policy,
            )
    except (CandidateExtractionError, ValidationError, ValueError) as exc:
        ext_dt = time.perf_counter() - t_ext_0
        rec = OptimizationExecutionReceipt(
            request_id=validated_req.request_id,
            instance_digest=instance.instance_digest,
            compiled_model_digest=compiled_digest,
            solver_family=raw_outcome.solver_name,
            requested_solver_family=req_family,
            applied_solver_capability=applied_cap,
            solver_version=raw_outcome.solver_version,
            requested_solver_config=validated_cfg,
            applied_solver_config=raw_outcome.applied_options,
            effective_solver_policy=eff_policy,
            native_status=raw_outcome.native_status,
            extraction_status=CandidateExtractionStatus.NUMERICAL_REJECTION,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.NUMERICAL_EXTRACTION_FAILURE,
            native_objective=raw_outcome.native_objective,
            is_simulated_fault=raw_outcome.is_simulated_fault,
            objective_id=validated_req.objective_spec.objective_id,
            objective_unit=validated_req.objective_spec.unit,
            numerical_policy_id=instance.numerical_policy_id,
            timing=_timing(ext_dt, 0.0),
            errors=(str(exc),),
        )
        return rec, None, None
    ext_dt = time.perf_counter() - t_ext_0

    # 5. Mandatory direct independent mathematical verification
    t_ver_0 = time.perf_counter()
    if form.family == MathFamily.ALLOCATION:
        ver_report = verify_allocation_candidate(
            registry,
            instance,
            candidate,
            objective_spec=validated_req.objective_spec,
            objective_caps=objective_caps,
            objective_floors=objective_floors,
            scenario=scenario,
            parent_instance=parent_instance,
        )
    else:
        ver_report = verify_scheduling_candidate(
            registry,
            instance,
            candidate,
            objective_spec=validated_req.objective_spec,
            objective_caps=objective_caps,
            objective_floors=objective_floors,
            scenario=scenario,
            parent_instance=parent_instance,
        )
    ver_dt = time.perf_counter() - t_ver_0

    recomp_obj = None
    for o in ver_report.objective_recomputations:
        if o.objective_id == validated_req.objective_spec.objective_id:
            recomp_obj = o.recomputed_value
            break

    is_feasible = ver_report.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    norm_obj, norm_bnd, obj_claim_ok, obj_claim_errs = _check_native_objective_and_bound(
        raw_outcome,
        recomp_obj,
        validated_req.objective_spec.sense,
        policy,
        requires_milp=requires_milp,
        requested_mip_rel_gap=validated_cfg.requested_mip_rel_gap,
        negate_on_maximize=not is_cpsat,
    )

    policy_violation = (not eff_policy.policy_consistent) and (
        not raw_outcome.is_simulated_fault or raw_outcome.applied_options is not None
    )

    if not is_feasible:
        final_disp = ExecutionDisposition.CANDIDATE_REJECTED_BY_VERIFIER
        final_pub = ResultPublicationStatus.WITHHELD
        final_errs = list(ver_report.errors) + obj_claim_errs
        solver_opt = False
    elif not obj_claim_ok:
        # F01: Candidate is feasible, but contradictory native objective claim is WITHHELD
        final_disp = ExecutionDisposition.NATIVE_OBJECTIVE_CLAIM_MISMATCH
        final_pub = ResultPublicationStatus.WITHHELD
        final_errs = obj_claim_errs
        solver_opt = False
    elif policy_violation:
        final_disp = ExecutionDisposition.SOLVER_EXECUTION_FAILURE
        final_pub = ResultPublicationStatus.WITHHELD
        final_errs = [
            f"SOLVER_POLICY_SUBSTITUTION_DETECTED:{';'.join(eff_policy.policy_mismatch_reasons)}"
        ]
        solver_opt = False
    else:
        final_disp = ExecutionDisposition.VERIFIED_FEASIBLE
        final_pub = ResultPublicationStatus.PUBLISHED
        final_errs = []
        solver_opt = raw_outcome.native_status == NativeTerminationStatus.NATIVE_OPTIMAL

    lims: list[str] = [
        "Independent feasibility verification does not constitute a global optimality proof.",
        "Execution receipt does not constitute operational approval.",
    ]
    if raw_outcome.is_simulated_fault:
        lims.append("Produced by controlled fault-injection test double, not a native solver.")

    rec = OptimizationExecutionReceipt(
        request_id=validated_req.request_id,
        instance_digest=instance.instance_digest,
        compiled_model_digest=compiled_digest,
        solver_family=raw_outcome.solver_name,
        requested_solver_family=req_family,
        applied_solver_capability=applied_cap,
        solver_version=raw_outcome.solver_version,
        requested_solver_config=validated_cfg,
        applied_solver_config=raw_outcome.applied_options,
        effective_solver_policy=eff_policy,
        native_status=raw_outcome.native_status,
        extraction_status=CandidateExtractionStatus.EXTRACTED,
        verification_status=(
            IndependentVerificationStatus.VERIFIED_FEASIBLE
            if is_feasible
            else IndependentVerificationStatus.CANDIDATE_REJECTED
        ),
        publication_status=final_pub,
        disposition=final_disp,
        candidate_digest=candidate.candidate_digest,
        verification_report_digest=ver_report.report_digest,
        native_objective=raw_outcome.native_objective,
        normalized_native_objective=norm_obj,
        recomputed_objective=recomp_obj,
        available_bound=raw_outcome.native_bound,
        normalized_native_bound=norm_bnd,
        available_mip_rel_gap=raw_outcome.mip_rel_gap,
        native_objective_claim_valid=obj_claim_ok,
        solver_claimed_optimal=solver_opt,
        is_independently_verified_feasible=is_feasible,
        is_simulated_fault=raw_outcome.is_simulated_fault,
        objective_id=validated_req.objective_spec.objective_id,
        objective_unit=validated_req.objective_spec.unit,
        numerical_policy_id=instance.numerical_policy_id,
        timing=_timing(ext_dt, ver_dt),
        errors=tuple(final_errs),
        limitations=tuple(lims),
    )
    return rec, candidate, ver_report
