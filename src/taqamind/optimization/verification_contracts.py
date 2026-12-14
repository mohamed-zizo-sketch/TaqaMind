"""Candidate solution and independent mathematical verification contracts (OR-WP03-B).

Hardened for OR-WP03-B closure:
- Enforces internal consistency invariants on IndependentVerificationReport:
  INDEPENDENTLY_FEASIBLE cannot coexist with variable_domain_ok=False, non-empty
  errors, empty constraint_outcomes, any failed ConstraintCheckOutcome, or any
  failed objective claim/cap.
- Validates supplied report_digest during reconstruction (rejects mismatch).
- Overrides model_copy() to revalidate and prohibit direct digest overrides.
- Binds requested_objective_id, requested_objective_caps, and
  constraint_coverage_ledger into report_digest so identical candidates
  evaluated under different cap requests yield distinct digests.
- Note: A content digest establishes integrity, NOT trusted issuer authorization;
  OR-WP04 must invoke verifier functions directly rather than trusting
  caller-constructed reports.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator, model_validator

from .canonical import canonical_sha256, canonicalize, freeze_value
from .contracts import NonEmptyStr, NumericalPolicyId, OptimizationInstance


class VerificationDisposition(StrEnum):
    INDEPENDENTLY_FEASIBLE = "independently_feasible"
    INDEPENDENTLY_INFEASIBLE = "independently_infeasible"
    STRUCTURALLY_INVALID_CANDIDATE = "structurally_invalid_candidate"
    UNSUPPORTED_FORMULATION_CAPABILITY = "unsupported_formulation_capability"
    NUMERICAL_REJECTION = "numerical_rejection"
    INCOMPLETE_VERIFICATION = "incomplete_verification"


class _FrozenVerificationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


class ConstraintCheckOutcome(_FrozenVerificationModel):
    constraint_id: NonEmptyStr
    satisfied: bool
    raw_residual: Any
    tolerance: float
    exact_mode: bool
    detail: str = ""

    @field_validator("raw_residual", mode="before")
    @classmethod
    def _freeze_res(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("raw_residual")
    def _ser_res(self, v: Any) -> Any:
        return canonicalize(v)


class ObjectiveRecomputation(_FrozenVerificationModel):
    objective_id: NonEmptyStr
    recomputed_value: Any
    claimed_value: Any | None = None
    claim_matches: bool | None = None
    cap_value: Any | None = None
    cap_satisfied: bool | None = None
    unit: NonEmptyStr

    @field_validator("recomputed_value", "claimed_value", "cap_value", mode="before")
    @classmethod
    def _freeze_vals(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("recomputed_value", "claimed_value", "cap_value")
    def _ser_vals(self, v: Any) -> Any:
        return canonicalize(v)


class CandidateSolution(_FrozenVerificationModel):
    """Immutable candidate solution bound to a specific OptimizationInstance."""

    candidate_id: NonEmptyStr
    instance_digest: NonEmptyStr
    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    variable_values: Any
    raw_candidate_evidence: Any = None
    claimed_objectives: Any = None
    candidate_digest: str = ""

    @field_validator(
        "variable_values", "raw_candidate_evidence", "claimed_objectives", mode="before"
    )
    @classmethod
    def _freeze_fields(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("variable_values", "raw_candidate_evidence", "claimed_objectives")
    def _ser_fields(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "candidate_id": self.candidate_id,
                "instance_digest": self.instance_digest,
                "formulation_id": self.formulation_id,
                "formulation_version": self.formulation_version,
                "variable_values": self.variable_values,
                "raw_candidate_evidence": self.raw_candidate_evidence,
                "claimed_objectives": self.claimed_objectives,
            }
        )

    @model_validator(mode="after")
    def _seal_digest_after(self) -> Self:
        expected = self.compute_expected_digest()
        if self.candidate_digest and self.candidate_digest != expected:
            raise ValueError("Supplied candidate_digest does not match validated content.")
        object.__setattr__(self, "candidate_digest", expected)
        return self

    def model_copy(
        self, *, update: dict[str, Any] | None = None, deep: bool = False
    ) -> CandidateSolution:
        if not update:
            return self
        if "candidate_digest" in update:
            raise ValueError("Direct candidate_digest override is prohibited.")
        base: dict[str, Any] = {
            "candidate_id": self.candidate_id,
            "instance_digest": self.instance_digest,
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "variable_values": self.variable_values,
            "raw_candidate_evidence": self.raw_candidate_evidence,
            "claimed_objectives": self.claimed_objectives,
        }
        base.update(update)
        return CandidateSolution.model_validate(base)


class IndependentVerificationReport(_FrozenVerificationModel):
    """Authoritative independent mathematical verification outcome."""

    disposition: VerificationDisposition
    instance_digest: NonEmptyStr
    candidate_digest: NonEmptyStr
    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    variable_domain_ok: bool
    constraint_coverage_ledger: tuple[str, ...] = ()
    constraint_outcomes: tuple[ConstraintCheckOutcome, ...] = ()
    objective_recomputations: tuple[ObjectiveRecomputation, ...] = ()
    requested_objective_id: str | None = None
    requested_objective_caps: Any = None
    errors: tuple[str, ...] = ()
    unverified_extensions: tuple[str, ...] = ()
    is_globally_optimal: bool = False
    is_approved_for_execution: bool = False
    report_digest: str = ""

    @field_validator("requested_objective_caps", mode="before")
    @classmethod
    def _freeze_caps(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("requested_objective_caps")
    def _ser_caps(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "disposition": self.disposition.value,
                "instance_digest": self.instance_digest,
                "candidate_digest": self.candidate_digest,
                "formulation_id": self.formulation_id,
                "formulation_version": self.formulation_version,
                "numerical_policy_id": self.numerical_policy_id.value,
                "variable_domain_ok": self.variable_domain_ok,
                "constraint_coverage_ledger": list(self.constraint_coverage_ledger),
                "constraint_outcomes": [
                    {
                        "constraint_id": c.constraint_id,
                        "satisfied": c.satisfied,
                        "raw_residual": c.raw_residual,
                        "tolerance": c.tolerance,
                        "exact_mode": c.exact_mode,
                        "detail": c.detail,
                    }
                    for c in self.constraint_outcomes
                ],
                "objective_recomputations": [
                    {
                        "objective_id": o.objective_id,
                        "recomputed_value": o.recomputed_value,
                        "claimed_value": o.claimed_value,
                        "claim_matches": o.claim_matches,
                        "cap_value": o.cap_value,
                        "cap_satisfied": o.cap_satisfied,
                        "unit": o.unit,
                    }
                    for o in self.objective_recomputations
                ],
                "requested_objective_id": self.requested_objective_id,
                "requested_objective_caps": self.requested_objective_caps,
                "errors": list(self.errors),
                "unverified_extensions": list(self.unverified_extensions),
            }
        )

    @model_validator(mode="after")
    def _seal_report_after(self) -> Self:
        if self.is_globally_optimal:
            raise ValueError("Independent verification never establishes global optimality.")
        if self.is_approved_for_execution:
            raise ValueError("Independent verification never grants operational approval.")
        c_ids = [c.constraint_id for c in self.constraint_outcomes]
        if len(c_ids) != len(set(c_ids)):
            raise ValueError("Duplicate constraint_id in constraint_outcomes.")
        o_ids = [o.objective_id for o in self.objective_recomputations]
        if len(o_ids) != len(set(o_ids)):
            raise ValueError("Duplicate objective_id in objective_recomputations.")
        if self.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE:
            if not self.variable_domain_ok:
                raise ValueError("Feasible report cannot have variable_domain_ok=False.")
            if self.errors:
                raise ValueError("Feasible report cannot contain errors.")
            if self.unverified_extensions:
                raise ValueError("Feasible report cannot have unresolved unverified_extensions.")
            if not self.constraint_outcomes or not self.constraint_coverage_ledger:
                raise ValueError("Feasible report requires evaluated constraint outcomes & ledger.")
            if any(not c.satisfied for c in self.constraint_outcomes):
                raise ValueError("Feasible report cannot contain unsatisfied constraint outcomes.")
            by_obj = {o.objective_id: o for o in self.objective_recomputations}
            if (
                self.requested_objective_id is not None
                and self.requested_objective_id not in by_obj
            ):
                raise ValueError("Feasible report missing requested_objective_id recomputation.")
            if isinstance(self.requested_objective_caps, Mapping):
                for cap_oid in self.requested_objective_caps:
                    if cap_oid not in by_obj or by_obj[cap_oid].cap_satisfied is not True:
                        raise ValueError(f"Feasible report missing satisfied cap for {cap_oid}.")
            for o in self.objective_recomputations:
                if o.claimed_value is not None and o.claim_matches is not True:
                    raise ValueError(f"Feasible report has unsatisfied claim for {o.objective_id}.")
                if o.cap_value is not None and o.cap_satisfied is not True:
                    raise ValueError(f"Feasible report has violated cap for {o.objective_id}.")
        expected = self.compute_expected_digest()
        if self.report_digest and self.report_digest != expected:
            raise ValueError("Supplied report_digest does not match validated report content.")
        object.__setattr__(self, "report_digest", expected)
        return self

    def model_copy(
        self, *, update: dict[str, Any] | None = None, deep: bool = False
    ) -> IndependentVerificationReport:
        if not update:
            return self
        if "report_digest" in update:
            raise ValueError("Direct report_digest override is prohibited.")
        base: dict[str, Any] = {
            "disposition": self.disposition,
            "instance_digest": self.instance_digest,
            "candidate_digest": self.candidate_digest,
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "numerical_policy_id": self.numerical_policy_id,
            "variable_domain_ok": self.variable_domain_ok,
            "constraint_coverage_ledger": self.constraint_coverage_ledger,
            "constraint_outcomes": self.constraint_outcomes,
            "objective_recomputations": self.objective_recomputations,
            "requested_objective_id": self.requested_objective_id,
            "requested_objective_caps": self.requested_objective_caps,
            "errors": self.errors,
            "unverified_extensions": self.unverified_extensions,
            "is_globally_optimal": self.is_globally_optimal,
            "is_approved_for_execution": self.is_approved_for_execution,
        }
        base.update(update)
        return IndependentVerificationReport.model_validate(base)


def failed_verification_report(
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
    """Preserve the same failure evidence for allocation and scheduling."""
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
