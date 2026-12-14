"""Read-only Bakery scenario. No ledger, approval, model write or execution authority."""

import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from .contracts import Contract

Number = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,5})(\.[0-9]{1,6})?$", max_length=13)]


class Rates(Contract):
    material: Number
    current: Number


class Cost(Contract):
    prediction: UUID
    kg: Decimal
    material: Decimal
    handling: Decimal
    total: Decimal


class Options(Rates):
    alternative: Number
    capacity: Number
    residual: Number
    expense: Number
    action: Literal["weigh", "changeover", "handling"]
    hypothetical: Literal[True]


class Inputs(Contract):
    reference: UUID
    factory: UUID
    prediction: UUID
    issued: datetime
    kg: Decimal
    output: Decimal
    options: Options
    actor: UUID


class Decision(Contract):
    prediction: UUID
    kg: Decimal
    prevention_effect: Decimal
    routing_effect: Decimal
    baseline: Decimal
    proposed: Decimal
    saving: Decimal
    alternative_kg: Decimal
    normal_kg: Decimal
    dependency: str
    comparison: str
    status: Literal["review_only"] = "review_only"


def solve(x: Inputs):
    from taqamind.analytics.numeric import quantize_currency_amount
    from taqamind.analytics.scenario import (
        CostScenarioBaseline,
        ScenarioAssumptionInput,
        evaluate_counterfactual_scenario,
    )
    from taqamind.core.interfaces.model_registry import ModelScope
    from taqamind.integration.contracts import Outcome
    from taqamind.integration.planning import (
        OptimizationPlanningWorkflow,
        PlanningEvidence,
        PlanningOrigin,
        PlanningRequest,
        ScopedPlan,
        SingleObjective,
    )
    from taqamind.optimization import (
        ConstraintConfiguration,
        NumericalPolicyId,
        ObjectiveSpecification,
        OptimizationConsumerService,
        OptimizationInstance,
        SolverConfigurationDescriptor,
        build_default_six_formulation_registry,
        canonical_sha256,
    )

    from .bakery_profile import TASK_ID

    o = x.options
    normal, alt, cap, q, expense = map(
        Decimal, (o.current, o.alternative, o.capacity, o.residual, o.expense)
    )
    material = Decimal(o.material)
    if min(normal, q, cap, x.output, x.kg) <= 0:
        raise ValueError("Invalid quantity")
    # Only explicitly supplied hypothetical residuals enter the solver.
    scope = ModelScope(
        factory_id=x.factory, domain="food_beverage", process="bakery", task_id=TASK_ID
    )

    # Exact CUR objectives require integral values. Price both routes in the
    # same power-of-ten subdivision of EGP and invert only after verification.
    def places(value):
        return max(0, -value.normalize().as_tuple().exponent)

    scale = Decimal(10) ** (max(places(normal), places(alt)) + max(places(q), places(cap)))
    if max(normal, alt) * scale * max(q, Decimal(1)) > Decimal("1e15"):
        raise ValueError("Scenario exceeds exact coefficient budget")
    policy = {
        "objective_units_per_egp": str(scale),
        "version": "bakery-handling-v1",
        "factory": str(x.factory),
        "formulation": "FB-OR01",
        "purpose": "hypothetical-only",
        "unit": "kg",
        "currency": "EGP",
        "operational": False,
    }
    digest = canonical_sha256(o.model_dump(mode="json"))
    a = ("waste", "normal")
    b = ("waste", "alternative")
    # Split the non-transferable excess before solving. This avoids binary subtraction
    # of decimal masses in the native solver without relaxing exact verification.
    flexible = min(q, cap)
    fixed = q - flexible
    excess = ("overflow", "reserved")
    demand = {"waste": flexible}
    supply = {"normal": flexible, "alternative": flexible}
    prices = {a: normal * scale, b: alt * scale}
    if fixed:
        demand["overflow"] = fixed
        supply["reserved"] = fixed
        prices[excess] = normal * scale
    problem = OptimizationInstance(
        instance_id=digest,
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "fixed_charge")
        ),
        parameters={
            "demands": demand,
            "lots_available": supply,
            "eligible_arcs": set(prices),
            "unit_costs": prices,
            "fixed_cost": {arc: Decimal(0) for arc in prices},
        },
        provenance=(),
    )
    plan = ScopedPlan(
        scope=scope,
        contract_version="1.0.0",
        reference=digest,
        evidence=(
            PlanningEvidence(
                origin=PlanningOrigin.OWNER_AUTHORIZED_POLICY,
                reference=policy["version"],
                sha256=canonical_sha256(policy),
            ),
            PlanningEvidence(
                origin=PlanningOrigin.HYPOTHETICAL_PLANNING, reference=digest, sha256=digest
            ),
        ),
        operation=SingleObjective(
            problem,
            ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
            SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        ),
    )
    registry = build_default_six_formulation_registry()

    class Capture(OptimizationConsumerService):
        def run_single_objective(self, *args, **kwargs):
            result = super().run_single_objective(*args, **kwargs)
            self.solution = result[2]
            return result

    consumer = Capture(registry, authorized_factories=[str(x.factory)])
    workflow = OptimizationPlanningWorkflow(
        consumer=consumer,
        registry=registry,
        authorize=lambda actor, s: actor == str(x.actor) and s == scope,
        resolve_plan=lambda req: plan if req.plan_ref == digest and req.scope == scope else None,
    )
    res = workflow.execute(
        str(x.actor),
        PlanningRequest(
            scope=scope,
            contract_version=plan.contract_version,
            request_id=x.reference,
            as_of=x.issued,
            plan_ref=digest,
        ),
    )
    c = res.candidate
    if (
        res.stage.status != Outcome.COMPLETED
        or not c
        or not c.operation_attestation
        or not c.payload["verified_feasible"]
        or not res.human_approval_required
    ):
        raise ValueError(str(res.stage))
    if [s.value for s in c.native_termination_statuses] != [
        "native_optimal"
    ] or c.candidate_digests != (consumer.solution.candidate_digest,):
        raise ValueError("Missing optimal attested solution")
    alloc = consumer.solution.variable_values["allocations"]
    n = alloc.get(a, Decimal(0)) + alloc.get(excess, Decimal(0))
    h = alloc.get(b, Decimal(0))
    cost = c.payload["recomputed_objective"] / scale
    if n < 0 or not 0 <= h <= cap or n + h != q or cost != n * normal + h * alt:
        raise ValueError("Inconsistent plan")
    shared = dict(
        factory_id=x.factory,
        sector="food_beverage",
        process="bakery",
        currency="EGP",
        period_start=x.issued,
        period_end=x.issued + timedelta(days=1),
        baseline_id=str(x.prediction),
        production_basis_quantity=x.output,
        source_provenance=(str(x.prediction), str(x.actor), digest, res.dependency_sha256),
    )
    estimate = evaluate_counterfactual_scenario(
        baseline=CostScenarioBaseline(
            **shared,
            production_basis_unit="kg",
            energy_kwh=Decimal(0),
            energy_rate_per_kwh=Decimal(0),
            material_cost_amount=x.kg * (normal + material),
        ),
        scenario=ScenarioAssumptionInput(
            **shared,
            scenario_id=digest,
            material_cost_override=cost + q * material,
            incremental_operating_cost=expense,
            assumptions_description="Handling cost only. Operator assumption: " + o.action,
            limitations=(
                "Forecast and hypothetical treatment costs only. No operational authority.",
            ),
        ),
    )
    return Decision(
        prediction=x.prediction,
        kg=x.kg,
        prevention_effect=quantize_currency_amount((x.kg - q) * (material + normal), "EGP"),
        routing_effect=quantize_currency_amount(q * normal - cost, "EGP"),
        baseline=estimate.comparable_baseline_cost.amount,
        proposed=estimate.comparable_scenario_cost.amount,
        saving=estimate.potential_savings.amount,
        normal_kg=n,
        alternative_kg=h,
        dependency=res.dependency_sha256,
        comparison=estimate.content_sha256,
    )


def main():
    x = Inputs.model_validate_json(Path("input.json").read_bytes())
    Path("outcome.json").write_text(solve(x).model_dump_json(), encoding="utf8")
    Path("staged-reference.json").write_text(
        json.dumps({"reference": str(x.reference)}), encoding="utf8"
    )


def inspect(authority, call, credential):
    import sys
    from time import monotonic
    from uuid import uuid4

    from sqlalchemy import text

    from . import bakery_workspace
    from .postgres_training import SOURCE
    from .process_supervisor import ProcessJobSupervisor
    from .scientific_custody import read_bounded
    from .services import BackendError
    from .worker import JobLease, LeaseLost, ScientificExecutionFailed

    def checked():
        with authority._scoped(call, credential) as scope:
            for cap in (
                "analytics:create",
                "optimization:execute",
                "integration:execute",
                "ml:execute",
                "job:read",
            ):
                scope.require_factory(call, cap)
            summary, detail = bakery_workspace.read(scope, call)
            if (
                not summary.can_run
                or not detail
                or not any(v.active and v.id == call.resource_id for v in summary.versions)
            ):
                raise BackendError(404)
            if summary.prediction != call.report_id or summary.selected != call.resource_id:
                raise BackendError(404)
            kg, count = scope.conn.execute(
                text("""
                SELECT sum(predicted_value),count(*) FROM ml.prediction_rows_and_drift
                WHERE organization_id=:o AND factory_id=:f AND prediction_id=:p
                AND prediction_status='issued' AND predicted_value>=0
            """),
                dict(o=call.organization_id, f=call.factory_id, p=call.report_id),
            ).one()
            run = next(r for r in summary.runs if r.id == call.report_id)
            if count != run.count or not kg or kg <= 0:
                raise BackendError(409)
            return detail, kg, scope.claims.user_id, run.issued

    detail, kg, user, issued = checked()
    if type(call.scenario) is Rates:
        from taqamind.analytics.numeric import quantize_currency_amount

        material = kg * Decimal(call.scenario.material)
        handling = kg * Decimal(call.scenario.current)
        if handling <= 0:
            raise BackendError(422)
        return Cost(
            prediction=call.report_id,
            kg=kg,
            material=quantize_currency_amount(material, "EGP"),
            handling=quantize_currency_amount(handling, "EGP"),
            total=quantize_currency_amount(material + handling, "EGP"),
        )
    try:
        rows = bakery_workspace.compare(authority.training.custody, detail)
        if any(not r.planned or r.planned <= 0 or r.estimate is None for r in rows):
            raise BackendError(409)
        x = Inputs(
            reference=uuid4(),
            prediction=call.report_id,
            factory=call.factory_id,
            issued=issued,
            kg=kg,
            output=sum(Decimal(str(r.planned)) for r in rows),
            options=call.scenario,
            actor=user,
        )
        if (
            min(map(Decimal, (x.options.current, x.options.capacity, x.options.residual))) <= 0
            or Decimal(x.options.residual) > x.output
        ):
            raise BackendError(422)

        def command(_, directory):
            (directory / "input.json").write_text(x.model_dump_json(), encoding="utf8")
            return (
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;sys.path.insert(0,sys.argv.pop(1));"
                "from taqamind.backend.bakery_decision import main;main()",
                SOURCE,
            )

        result = None

        def consume(directory, staged):
            nonlocal result
            result = Decision.model_validate_json(read_bounded(directory / "outcome.json", 16384))
            if (
                staged.reference != x.reference
                or result.prediction != x.prediction
                or result.kg != kg
            ):
                raise BackendError(409)

        supervisor = ProcessJobSupervisor(
            command, scratch_root=authority.training.scratch, max_rss_bytes=1024**3, consume=consume
        )
        supervisor(
            JobLease(x.reference, "local-preparation", "", issued, "bakery_scenario", x.prediction),
            deadline=monotonic() + 30,
            checkpoint=lambda: None,
        )
        if result is None or checked()[1:] != (kg, user, issued):
            raise BackendError(409)
        return result
    except (ScientificExecutionFailed, LeaseLost, OSError, ValueError, KeyError):
        raise BackendError(409) from None
