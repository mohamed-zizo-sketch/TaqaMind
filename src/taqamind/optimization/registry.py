"""Controlled non-global-mutable Problem & Formulation Registry (OR-WP02-B).

Adopted into src/taqamind/optimization/registry.py.
"""

from __future__ import annotations

from .contracts import (
    MathFamily,
    NumericalPolicyDescriptor,
    NumericalPolicyId,
    OptimizationFormulationDefinition,
    OptimizationProblemDefinition,
    SolverCapability,
)


class RegistryConflictError(ValueError):
    """Raised on conflicting or inconsistent problem/formulation registration."""


class OptimizationRegistry:
    """Explicitly instantiated, conflict- and consistency-enforcing registry."""

    def __init__(self) -> None:
        self._problems: dict[str, OptimizationProblemDefinition] = {}
        self._formulations: dict[tuple[str, str], OptimizationFormulationDefinition] = {}
        self._policies: dict[NumericalPolicyId, NumericalPolicyDescriptor] = {}

    def register_policy(self, policy: NumericalPolicyDescriptor) -> None:
        if policy.policy_id in self._policies:
            if self._policies[policy.policy_id] != policy:
                raise RegistryConflictError(f"Conflicting policy registration: {policy.policy_id}")
            return
        self._policies[policy.policy_id] = policy

    def register_problem(self, problem: OptimizationProblemDefinition) -> None:
        if problem.problem_id in self._problems:
            if self._problems[problem.problem_id] != problem:
                raise RegistryConflictError(
                    f"Conflicting problem registration: {problem.problem_id}"
                )
            return
        self._problems[problem.problem_id] = problem

    def register_formulation(self, form: OptimizationFormulationDefinition) -> None:
        parent = self._problems.get(form.problem_id)
        if parent is None:
            msg = f"Unknown problem {form.problem_id} for formulation {form.formulation_id}"
            raise RegistryConflictError(msg)
        if parent.family != form.family:
            msg = (
                f"Family mismatch for {form.formulation_id}: "
                f"form={form.family} != parent={parent.family}"
            )
            raise RegistryConflictError(msg)
        if not form.supported_numerical_policies:
            raise RegistryConflictError(
                f"Formulation {form.formulation_id} must declare >= 1 numerical policy."
            )
        for pol_id in form.supported_numerical_policies:
            if pol_id not in self._policies:
                raise RegistryConflictError(
                    f"Unregistered numerical policy {pol_id} in {form.formulation_id}"
                )
        key = (form.formulation_id, form.formulation_version)
        if key in self._formulations:
            if self._formulations[key] != form:
                raise RegistryConflictError(f"Conflicting formulation registration: {key}")
            return
        self._formulations[key] = form

    def get_problem(self, problem_id: str) -> OptimizationProblemDefinition | None:
        return self._problems.get(problem_id)

    def get_formulation(
        self, formulation_id: str, formulation_version: str
    ) -> OptimizationFormulationDefinition | None:
        return self._formulations.get((formulation_id, formulation_version))

    def get_policy(self, policy_id: NumericalPolicyId) -> NumericalPolicyDescriptor | None:
        return self._policies.get(policy_id)

    def list_formulations(self) -> tuple[OptimizationFormulationDefinition, ...]:
        return tuple(self._formulations[k] for k in sorted(self._formulations))

    def list_problems(self) -> tuple[OptimizationProblemDefinition, ...]:
        return tuple(self._problems[k] for k in sorted(self._problems))


def build_default_six_formulation_registry() -> OptimizationRegistry:
    """Build a fresh registry populated with the 6 accepted sector formulations."""
    reg = OptimizationRegistry()

    reg.register_policy(
        NumericalPolicyDescriptor(
            policy_id=NumericalPolicyId.IRON_KL_EXACT,
            arithmetic_mode="exact_kl_lcm_int64_quarter_cap",
            feasibility_tol=0.0,
            int_extraction_tol=1e-6,
            max_scaled_qty=(2**63 - 1) // 4,
            max_scaled_obj=(2**63 - 1) // 4,
            sector_restriction_note="Iron OR01.B1 K/L LCM exact scaling capped at int64/4.",
        )
    )
    reg.register_policy(
        NumericalPolicyDescriptor(
            policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
            arithmetic_mode="exact_decimal_scaled",
            feasibility_tol=0.0,
            int_extraction_tol=1e-6,
            max_scaled_qty=10**12,
            max_scaled_obj=10**18,
            sector_restriction_note="Food & Textile exact Decimal; float input prohibited.",
        )
    )
    reg.register_policy(
        NumericalPolicyDescriptor(
            policy_id=NumericalPolicyId.DEC_LP_1E7_TOL,
            arithmetic_mode="float64_lp_tolerance",
            feasibility_tol=1e-7,
            int_extraction_tol=1e-6,
            min_supported_demand=1e-6,
            sector_restriction_note="Rejects unfulfilled mandatory demand & demand < 1e-6.",
        )
    )
    reg.register_policy(
        NumericalPolicyDescriptor(
            policy_id=NumericalPolicyId.INT_TICKS_V1,
            arithmetic_mode="strict_integer_ticks",
            feasibility_tol=0.0,
            int_extraction_tol=1e-6,
            sector_restriction_note="Exact integer ticks for Iron, Food & Textile scheduling.",
        )
    )

    # 1. Iron OR01.B1
    reg.register_problem(
        OptimizationProblemDefinition(
            problem_id="OR01.B1",
            sector="iron_manufacturing",
            family=MathFamily.ALLOCATION,
            quantity_basis="mass_kg",
            supported_objectives=("OBJ-IRON-TRANSFER-COST", "OBJ-IRON-SHORTAGE"),
            description="Iron released scrap-to-order allocation.",
        )
    )
    reg.register_formulation(
        OptimizationFormulationDefinition(
            formulation_id="OR01.B1",
            problem_id="OR01.B1",
            formulation_version="v1.0",
            family=MathFamily.ALLOCATION,
            variant="MANDATORY_OR_FIXED_CHARGE",
            supported_numerical_policies=(
                NumericalPolicyId.IRON_KL_EXACT,
                NumericalPolicyId.DEC_LP_1E7_TOL,
            ),
            mandatory_capabilities=(),
            alternative_capability_groups=(
                (
                    SolverCapability.CONTINUOUS_LP,
                    SolverCapability.FIXED_CHARGE_MILP,
                    SolverCapability.EXACT_MIN_COST_FLOW,
                ),
            ),
            required_payload_keys=("orders_demand", "lots_supply", "eligible_arcs", "unit_costs"),
            mandatory_constraints=("demand", "capacity", "compatibility"),
            optional_supported_constraints=(
                "fixed_charge",
                "qa_release",
                "integer_lots",
                "weighted_blending",
                "authorized_shortage",
            ),
            sector_extensions=("iron_qa_release", "iron_authorized_shortage", "iron_blending"),
        )
    )

    # 2. Iron OR02.B1
    reg.register_problem(
        OptimizationProblemDefinition(
            problem_id="OR02.B1",
            sector="iron_manufacturing",
            family=MathFamily.SCHEDULING,
            quantity_basis="integer_ticks",
            supported_objectives=("OBJ-IRON-TARDINESS", "OBJ-IRON-SETUP"),
            description="Iron nonpreemptive single-operation rolling lot scheduling.",
        )
    )
    reg.register_formulation(
        OptimizationFormulationDefinition(
            formulation_id="OR02.B1",
            problem_id="OR02.B1",
            formulation_version="v1.0",
            family=MathFamily.SCHEDULING,
            variant="UNRELATED_LINES_CIRCUIT_OR_PATH",
            supported_numerical_policies=(NumericalPolicyId.INT_TICKS_V1,),
            mandatory_capabilities=(SolverCapability.INTEGER_TICK_SCHEDULING,),
            alternative_capability_groups=(),
            required_payload_keys=(
                "jobs",
                "machines",
                "eligible_machines",
                "proc_ticks",
                "release_ticks",
                "due_ticks",
                "horizon_ticks",
            ),
            mandatory_constraints=("nonpreemptive", "eligibility", "release", "horizon"),
            optional_supported_constraints=(
                "setup",
                "hard_deadlines",
                "outage_windows",
                "prohibited_transitions",
                "frozen_commitments",
            ),
            sector_extensions=("iron_frozen_commitments", "iron_hard_deadlines"),
        )
    )

    # 3. Food FB-OR01
    reg.register_problem(
        OptimizationProblemDefinition(
            problem_id="FB-OR01",
            sector="food_beverage",
            family=MathFamily.ALLOCATION,
            quantity_basis="mass_kg_or_volume_L",
            supported_objectives=("OBJ-FOOD-ALLOC-COST", "OBJ-FOOD-ACTIVE-ARCS"),
            description="Food & Beverage ingredient lot allocation.",
        )
    )
    reg.register_formulation(
        OptimizationFormulationDefinition(
            formulation_id="FB-OR01",
            problem_id="FB-OR01",
            formulation_version="v1.0",
            family=MathFamily.ALLOCATION,
            variant="LOT_ALLOCATION_WITH_MAX_LOTS",
            supported_numerical_policies=(
                NumericalPolicyId.DEC_1E12_1E18_EXACT,
                NumericalPolicyId.DEC_LP_1E7_TOL,
            ),
            mandatory_capabilities=(),
            alternative_capability_groups=(
                (
                    SolverCapability.CONTINUOUS_LP,
                    SolverCapability.FIXED_CHARGE_MILP,
                    SolverCapability.EXACT_MIN_COST_FLOW,
                ),
            ),
            required_payload_keys=("demands", "lots_available", "eligible_arcs", "unit_costs"),
            mandatory_constraints=("demand", "capacity", "compatibility"),
            optional_supported_constraints=(
                "fixed_charge",
                "quarantine_expiry",
                "max_lots",
                "integer_lots",
                "fefo_hard_exhaustion",
            ),
            sector_extensions=("food_expiry_fefo", "food_quarantine", "food_max_lots"),
        )
    )

    # 4. Food FB-OR02
    reg.register_problem(
        OptimizationProblemDefinition(
            problem_id="FB-OR02",
            sector="food_beverage",
            family=MathFamily.SCHEDULING,
            quantity_basis="integer_ticks",
            supported_objectives=("OBJ-FOOD-TARDINESS", "OBJ-FOOD-MAKESPAN", "OBJ-FOOD-SETUP"),
            description="Food & Beverage multi-line production and shared-CIP scheduling.",
        )
    )
    reg.register_formulation(
        OptimizationFormulationDefinition(
            formulation_id="FB-OR02",
            problem_id="FB-OR02",
            formulation_version="v1.0",
            family=MathFamily.SCHEDULING,
            variant="MULTI_LINE_SHARED_CIP",
            supported_numerical_policies=(NumericalPolicyId.INT_TICKS_V1,),
            mandatory_capabilities=(
                SolverCapability.INTEGER_TICK_SCHEDULING,
                SolverCapability.SHARED_CUMULATIVE_RESOURCE,
            ),
            alternative_capability_groups=(),
            required_payload_keys=(
                "batches",
                "lines",
                "eligible_lines",
                "proc_ticks",
                "release_ticks",
                "due_ticks",
                "horizon_ticks",
            ),
            mandatory_constraints=(
                "nonpreemptive",
                "eligibility",
                "release",
                "horizon",
                "shared_cip_capacity",
            ),
            optional_supported_constraints=(
                "setup",
                "hard_deadlines",
                "outage_windows",
                "prohibited_transitions",
                "frozen_commitments",
            ),
            sector_extensions=("food_directional_cip", "food_shared_cip_capacity"),
        )
    )

    # 5. Textile TX-OR-P01
    reg.register_problem(
        OptimizationProblemDefinition(
            problem_id="TX-OR-P01",
            sector="textile",
            family=MathFamily.ALLOCATION,
            quantity_basis="weaving_length_or_knitting_mass",
            supported_objectives=("OBJ-P01-COST", "OBJ-P01-ACTIVE-Y"),
            description="Textile production allocation and product-machine assignment.",
        )
    )
    reg.register_formulation(
        OptimizationFormulationDefinition(
            formulation_id="TX-OR-P01",
            problem_id="TX-OR-P01",
            formulation_version="v1.0",
            family=MathFamily.ALLOCATION,
            variant="CONT_FC_OR_DISC_BEAMS",
            supported_numerical_policies=(
                NumericalPolicyId.DEC_1E12_1E18_EXACT,
                NumericalPolicyId.DEC_LP_1E7_TOL,
            ),
            mandatory_capabilities=(),
            alternative_capability_groups=(
                (
                    SolverCapability.CONTINUOUS_LP,
                    SolverCapability.FIXED_CHARGE_MILP,
                    SolverCapability.DISCRETE_LOT_MILP,
                ),
            ),
            required_payload_keys=(
                "orders_demand",
                "machines_capacity_h",
                "eligible_arcs",
                "proc_h_per_unit",
                "var_cost_per_unit",
            ),
            mandatory_constraints=("demand", "capacity", "compatibility"),
            optional_supported_constraints=(
                "fixed_charge",
                "integer_lots",
                "yarn_bom",
                "warp_beams",
                "length_mass_non_pooling",
            ),
            sector_extensions=("textile_length_mass_non_pooling", "textile_warp_beams_yarn_bom"),
        )
    )

    # 6. Textile TX-OR-P02
    reg.register_problem(
        OptimizationProblemDefinition(
            problem_id="TX-OR-P02",
            sector="textile",
            family=MathFamily.SCHEDULING,
            quantity_basis="integer_ticks",
            supported_objectives=("OBJ-P02-TARD", "OBJ-P02-SETUP", "OBJ-P02-MAKESPAN"),
            description="Textile changeover- and due-date-aware production scheduling.",
        )
    )
    reg.register_formulation(
        OptimizationFormulationDefinition(
            formulation_id="TX-OR-P02",
            problem_id="TX-OR-P02",
            formulation_version="v1.0",
            family=MathFamily.SCHEDULING,
            variant="NONPREEMPTIVE_SETUP_AND_PRECEDENCE",
            supported_numerical_policies=(NumericalPolicyId.INT_TICKS_V1,),
            mandatory_capabilities=(SolverCapability.INTEGER_TICK_SCHEDULING,),
            alternative_capability_groups=(),
            required_payload_keys=(
                "jobs",
                "machines",
                "eligible_machines",
                "proc_ticks",
                "release_ticks",
                "due_ticks",
                "initial_setup_ticks",
                "horizon_ticks",
            ),
            mandatory_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup"),
            optional_supported_constraints=(
                "precedence",
                "outage_windows",
                "prohibited_transitions",
            ),
            sector_extensions=("textile_setup_release_mode", "textile_precedence_and_outages"),
        )
    )

    return reg
