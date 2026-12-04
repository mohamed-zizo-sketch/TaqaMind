"""Host-Controlled Authoritative Evidence Store (OR-WP08 Hardened).

Provides an explicit, in-process host-controlled trust boundary for:
1. Minting and verifying `TrustedScenarioReferenceEvidence` from genuine
   host-executed `OptimizationExecutionReceipt` + `CandidateSolution` +
   `IndependentVerificationReport` records (OR-WP07 F03/R04).
2. Storing, sealing, and factory-scoped non-disclosing retrieval of
   `TrustedOptimizationConsumerResult` envelopes (OR-WP07/OR-WP08 consumer authority).

OR-WP08 Security Hardening (Section 6 Assurance):
- Host-controlled issuance: signing (`_seal_digest`), reference minting
  (`_mint_scenario_reference_evidence`), and consumer registration
  (`_register_consumer_result`) are host-internal methods gated by an
  unforgeable per-store `_host_capability` secret token; arbitrary callers
  cannot invoke public signing/registration methods on the store.
- Authorization before result existence disclosure: consumer results are stored
  under `(factory_id, result_id)` keys so cross-factory lookups return `None`
  identically to non-existent IDs (zero existence or owner disclosure).
- Replay identity conflict protection: rejects re-registration of an existing
  `result_id` with different content (`REPLAY_IDENTITY_CONFLICT`).
- Capacity bounds & thread safety: guarded by `threading.RLock` with explicit
  `max_reference_records` and `max_consumer_results` limits.

Explicit Trust-Boundary Limitations:
- In-process ephemeral 256-bit HMAC-SHA256 secret (`secrets.token_bytes(32)`).
- An HMAC proves integrity relative to its in-process trusted signing host;
  it does NOT independently prove external issuer authentication, durable KMS,
  distributed evidence security, or mathematical correctness without the
  independent verification pipeline.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from typing import Any

from .campaign_contracts import (
    OptimalityQualification,
    TrustedScenarioReferenceEvidence,
)
from .contracts import (
    ObjectiveSpecification,
    OptimizationInstance,
    ResultPublicationStatus,
    ScenarioDefinition,
)
from .execution_contracts import ExecutionDisposition, OptimizationExecutionReceipt
from .verification_contracts import (
    CandidateSolution,
    IndependentVerificationReport,
    VerificationDisposition,
)

DEFAULT_MAX_REFERENCE_RECORDS = 10_000
DEFAULT_MAX_CONSUMER_RESULTS = 10_000


class AuthoritativeEvidenceError(ValueError):
    """Raised when evidence fails host-controlled authority verification."""


class AuthoritativeEvidenceStore:
    """Thread-safe, bounded, in-process host-controlled HMAC-SHA256 evidence store."""

    def __init__(
        self,
        *,
        store_id: str | None = None,
        max_reference_records: int = DEFAULT_MAX_REFERENCE_RECORDS,
        max_consumer_results: int = DEFAULT_MAX_CONSUMER_RESULTS,
    ) -> None:
        if isinstance(max_reference_records, bool) or max_reference_records < 1:
            raise ValueError("max_reference_records must be an integer >= 1.")
        if isinstance(max_consumer_results, bool) or max_consumer_results < 1:
            raise ValueError("max_consumer_results must be an integer >= 1.")
        self._store_id = store_id or f"HOST-STORE-{secrets.token_hex(8)}"
        self._hmac_key = secrets.token_bytes(32)
        self._host_capability = secrets.token_bytes(32)
        self._max_reference_records = int(max_reference_records)
        self._max_consumer_results = int(max_consumer_results)
        self._lock = threading.RLock()
        self._reference_records: dict[str, TrustedScenarioReferenceEvidence] = {}
        self._consumer_results_by_scope: dict[tuple[str, str], Any] = {}
        self._consumer_result_ids: dict[
            str, str
        ] = {}  # result_id -> result_digest (conflict guard)

    @property
    def store_id(self) -> str:
        return self._store_id

    @property
    def max_reference_records(self) -> int:
        return self._max_reference_records

    @property
    def max_consumer_results(self) -> int:
        return self._max_consumer_results

    def _require_host_capability(self, capability: bytes) -> None:
        if not isinstance(capability, bytes) or not hmac.compare_digest(
            self._host_capability, capability
        ):
            raise PermissionError("UNTRUSTED_CALLER_HOST_CAPABILITY_REQUIRED")

    def _seal_digest(self, namespace: str, digest: str, *, capability: bytes) -> str:
        """Host-internal HMAC-SHA256 seal for a content digest."""
        self._require_host_capability(capability)
        msg = f"{self._store_id}:{namespace}:{digest}".encode()
        return hmac.new(self._hmac_key, msg, hashlib.sha256).hexdigest()

    def verify_seal(self, namespace: str, digest: str, seal: str) -> bool:
        """Constant-time verification of a host-issued HMAC-SHA256 seal."""
        if not isinstance(seal, str) or not seal:
            return False
        msg = f"{self._store_id}:{namespace}:{digest}".encode()
        expected = hmac.new(self._hmac_key, msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, seal)

    def _mint_scenario_reference_evidence(
        self,
        *,
        capability: bytes,
        scenario_id: str,
        scenario_instance: OptimizationInstance,
        objective_spec: ObjectiveSpecification,
        receipt: OptimizationExecutionReceipt,
        candidate: CandidateSolution | None,
        verification_report: IndependentVerificationReport | None,
        optimality_qualification: OptimalityQualification,
        scenario_definition: ScenarioDefinition | None = None,
        parent_instance: OptimizationInstance | None = None,
    ) -> TrustedScenarioReferenceEvidence:
        """Host-internal minting of verified scenario reference optimum evidence."""
        self._require_host_capability(capability)
        errors: list[str] = []
        if receipt.disposition != ExecutionDisposition.VERIFIED_FEASIBLE:
            errors.append(f"RECEIPT_NOT_VERIFIED_FEASIBLE:{receipt.disposition.value}")
        if receipt.publication_status != ResultPublicationStatus.PUBLISHED:
            errors.append(f"RECEIPT_NOT_PUBLISHED:{receipt.publication_status.value}")
        if receipt.is_simulated_fault:
            errors.append("SIMULATED_FAULT_RECEIPT_CANNOT_BE_TRUSTED_REFERENCE")
        if receipt.instance_digest != scenario_instance.instance_digest:
            errors.append("RECEIPT_INSTANCE_DIGEST_MISMATCH")
        if receipt.objective_id != objective_spec.objective_id:
            errors.append("RECEIPT_OBJECTIVE_ID_MISMATCH")
        if receipt.objective_unit != objective_spec.unit:
            errors.append("RECEIPT_OBJECTIVE_UNIT_MISMATCH")
        if receipt.numerical_policy_id != scenario_instance.numerical_policy_id:
            errors.append("RECEIPT_NUMERICAL_POLICY_MISMATCH")
        if candidate is None or verification_report is None:
            errors.append("MISSING_CANDIDATE_OR_VERIFICATION_REPORT")
        else:
            if candidate.instance_digest != scenario_instance.instance_digest:
                errors.append("CANDIDATE_INSTANCE_DIGEST_MISMATCH")
            if receipt.candidate_digest != candidate.candidate_digest:
                errors.append("RECEIPT_CANDIDATE_DIGEST_MISMATCH")
            if verification_report.instance_digest != scenario_instance.instance_digest:
                errors.append("VERIFICATION_INSTANCE_DIGEST_MISMATCH")
            if verification_report.candidate_digest != candidate.candidate_digest:
                errors.append("VERIFICATION_CANDIDATE_DIGEST_MISMATCH")
            if receipt.verification_report_digest != verification_report.report_digest:
                errors.append("RECEIPT_VERIFICATION_DIGEST_MISMATCH")
            if verification_report.disposition != VerificationDisposition.INDEPENDENTLY_FEASIBLE:
                errors.append(f"VERIFICATION_NOT_FEASIBLE:{verification_report.disposition.value}")
        if scenario_definition is not None:
            if scenario_instance.scenario_id != scenario_definition.scenario_id:
                errors.append("SCENARIO_DEFINITION_ID_MISMATCH")
            if parent_instance is not None and (
                scenario_definition.parent_instance_digest != parent_instance.instance_digest
            ):
                errors.append("SCENARIO_PARENT_DIGEST_MISMATCH")
        if receipt.recomputed_objective is None:
            errors.append("MISSING_RECOMPUTED_REFERENCE_OBJECTIVE")

        if errors:
            raise AuthoritativeEvidenceError(";".join(errors))
        if candidate is None or verification_report is None:
            raise AuthoritativeEvidenceError("MISSING_CANDIDATE_OR_VERIFICATION_REPORT")

        usable_exact = optimality_qualification == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
        unsealed = TrustedScenarioReferenceEvidence(
            scenario_id=scenario_id,
            scenario_instance_digest=scenario_instance.instance_digest,
            parent_instance_digest=(
                parent_instance.instance_digest
                if parent_instance is not None
                else scenario_instance.parent_instance_digest
            ),
            scenario_definition_digest=(
                scenario_definition.scenario_digest if scenario_definition is not None else None
            ),
            objective_id=objective_spec.objective_id,
            objective_sense=objective_spec.sense,
            objective_unit=objective_spec.unit,
            numerical_policy_id=scenario_instance.numerical_policy_id,
            candidate_digest=candidate.candidate_digest,
            execution_receipt_digest=receipt.receipt_digest,
            verification_report_digest=verification_report.report_digest,
            native_termination_status=receipt.native_status,
            optimality_qualification=optimality_qualification,
            reference_primal_value=receipt.recomputed_objective,
            reference_dual_bound=receipt.available_bound,
            available_mip_rel_gap=receipt.available_mip_rel_gap,
            is_simulated_fault=receipt.is_simulated_fault,
            usable_for_exact_regret=usable_exact,
            authority_store_id=self._store_id,
        )
        seal = self._seal_digest(
            "scenario_reference", unsealed.evidence_digest, capability=capability
        )
        sealed = unsealed.model_copy(update={"host_authority_seal": seal})
        with self._lock:
            existing = self._reference_records.get(sealed.evidence_digest)
            if existing is not None:
                if existing != sealed:
                    raise AuthoritativeEvidenceError("REFERENCE_EVIDENCE_CONFLICT")
                return existing
            if len(self._reference_records) >= self._max_reference_records:
                raise AuthoritativeEvidenceError("EVIDENCE_STORE_CAPACITY_EXCEEDED:references")
            self._reference_records[sealed.evidence_digest] = sealed
        return sealed

    def verify_scenario_reference_evidence(
        self,
        evidence: TrustedScenarioReferenceEvidence,
        *,
        expected_scenario_id: str,
        expected_instance: OptimizationInstance,
        expected_objective_spec: ObjectiveSpecification,
        expected_scenario_definition: ScenarioDefinition | None = None,
        expected_parent_instance: OptimizationInstance | None = None,
    ) -> tuple[bool, list[str]]:
        """Verify host seal, store membership, and exact scenario/objective bindings."""
        errs: list[str] = []
        if evidence.authority_store_id != self._store_id:
            errs.append("REFERENCE_EVIDENCE_STORE_MISMATCH")
        with self._lock:
            stored = self._reference_records.get(evidence.evidence_digest)
        if stored is None:
            errs.append("UNTRUSTED_OR_FORGED_REFERENCE_EVIDENCE")
        elif not self.verify_seal(
            "scenario_reference", evidence.evidence_digest, evidence.host_authority_seal
        ):
            errs.append("INVALID_REFERENCE_AUTHORITY_SEAL")
        elif stored != evidence:
            errs.append("TAMPERED_REFERENCE_EVIDENCE")

        if evidence.is_simulated_fault:
            errs.append("SIMULATED_FAULT_REFERENCE_EVIDENCE_REJECTED")
        if evidence.scenario_id != expected_scenario_id:
            errs.append("REFERENCE_SCENARIO_ID_MISMATCH")
        if evidence.scenario_instance_digest != expected_instance.instance_digest:
            errs.append("REFERENCE_INSTANCE_DIGEST_MISMATCH")
        if evidence.objective_id != expected_objective_spec.objective_id:
            errs.append("REFERENCE_OBJECTIVE_ID_MISMATCH")
        if evidence.objective_sense != expected_objective_spec.sense:
            errs.append("REFERENCE_OBJECTIVE_SENSE_MISMATCH")
        if evidence.objective_unit != expected_objective_spec.unit:
            errs.append("REFERENCE_OBJECTIVE_UNIT_MISMATCH")
        if evidence.numerical_policy_id != expected_instance.numerical_policy_id:
            errs.append("REFERENCE_NUMERICAL_POLICY_MISMATCH")
        if expected_scenario_definition is not None:
            if evidence.scenario_definition_digest != expected_scenario_definition.scenario_digest:
                errs.append("REFERENCE_SCENARIO_DEFINITION_DIGEST_MISMATCH")
        if expected_parent_instance is not None:
            if evidence.parent_instance_digest != expected_parent_instance.instance_digest:
                errs.append("REFERENCE_PARENT_INSTANCE_DIGEST_MISMATCH")

        return (len(errs) == 0), errs

    def _register_consumer_result(
        self,
        *,
        capability: bytes,
        factory_id: str,
        result_id: str,
        envelope: Any,
    ) -> None:
        """Host-internal factory-scoped consumer result registration with conflict guard."""
        self._require_host_capability(capability)
        scope_key = (factory_id, result_id)
        with self._lock:
            prev_digest = self._consumer_result_ids.get(result_id)
            if prev_digest is not None:
                if prev_digest != envelope.result_digest or (
                    scope_key not in self._consumer_results_by_scope
                ):
                    raise AuthoritativeEvidenceError(f"REPLAY_IDENTITY_CONFLICT:{result_id}")
                return
            if len(self._consumer_results_by_scope) >= self._max_consumer_results:
                raise AuthoritativeEvidenceError(
                    "EVIDENCE_STORE_CAPACITY_EXCEEDED:consumer_results"
                )
            self._consumer_results_by_scope[scope_key] = envelope
            self._consumer_result_ids[result_id] = envelope.result_digest

    def get_scoped_consumer_result(self, *, factory_id: str, result_id: str) -> Any | None:
        """Non-disclosing factory-scoped lookup: returns None if missing OR other factory."""
        with self._lock:
            return self._consumer_results_by_scope.get((factory_id, result_id))
