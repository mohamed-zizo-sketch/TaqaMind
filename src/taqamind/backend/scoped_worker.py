"""Run scoped scientific work outside PostgreSQL transactions."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import hashlib
import sys
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from time import monotonic, perf_counter_ns
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError

from taqamind.backend.cei_execution import CEIInput, CEIOutput, SyntheticPlanningAuthority
from taqamind.backend.financial_execution import (
    SyntheticEconomicAuthority,
    ValuationInput,
    ValuationOutput,
)
from taqamind.backend.ml_preparation import LineageSnapshot, TrainingInput, TrainingOutput
from taqamind.backend.model_evidence import EVIDENCE_FIELD, ModelEvidence
from taqamind.backend.optimization_execution import OptimizationInput, OptimizationOutput
from taqamind.backend.prediction_execution import PredictionInput, PredictionOutput
from taqamind.backend.process_supervisor import ProcessJobSupervisor
from taqamind.backend.readiness_execution import ReadinessInput, ReadinessOutput
from taqamind.backend.scientific_custody import (
    MAX_CUSTODY_BYTES,
    LocalScientificCustody,
    read_bounded,
)
from taqamind.backend.worker import JobLease, LeaseLost, ScientificExecutionFailed
from taqamind.core.interfaces.training import TrainingConfiguration
from taqamind.core.persistence import Database, DatabaseRole, MLRepository
from taqamind.core.persistence.analytics_repository import AnalyticsRepository
from taqamind.core.persistence.exceptions import (
    DatabaseAuthorizationError,
    DatabaseConnectionError,
    DatabaseIntegrityError,
    DatabaseTransactionError,
)
from taqamind.core.persistence.industrial_repository import IndustrialDataRepository
from taqamind.core.persistence.integration_repository import IntegrationRepository
from taqamind.core.persistence.models import SolverPolicyRecord
from taqamind.core.persistence.optimization_repository import OptimizationRepository
from taqamind.core.persistence.scientific_publication import (
    scientific_manifest_entry,
    scientific_manifest_sha256,
)
from taqamind.core.persistence.scientific_worker_repository import (
    ScientificWorkerInputs,
    ScientificWorkerLease,
    ScientificWorkerRepository,
)
from taqamind.core.workflow import MappingApproval
from taqamind.domains.food_beverage.processes.bakery import TASK_ID

READINESS_KIND = "dataset_validation_readiness"
OPTIMIZATION_KIND = "optimization_result"
TRAINING_KIND = "model_version"
PREDICTION_KIND = "prediction_execution"
VALUATION_KIND = "indicative_financial_outcome"
CEI_KIND = "integrated_decision_evidence"
CEI_FILES = {
    PREDICTION_KIND: "prediction-output.json",
    VALUATION_KIND: "valuation-output.json",
    OPTIMIZATION_KIND: "optimization-output.json",
    CEI_KIND: "decision-output.json",
}
SOURCE_PATH = str(Path(__file__).resolve().parents[2])
ENTRYPOINT = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); "
    "from importlib import import_module; import_module(sys.argv.pop(1)).main()"
)
TRANSPORT = (DatabaseConnectionError, DatabaseTransactionError, SQLAlchemyError)
INACTIVE = (DatabaseAuthorizationError, DatabaseIntegrityError)


class ScopedScientificWorker:
    def __init__(
        self,
        database: Database,
        custody: LocalScientificCustody,
        scratch: Path,
        *,
        observe_phase: Callable[[str, int], None] | None = None,
    ) -> None:
        if (database.config.role, database.config.username, database.config.host) != (
            DatabaseRole.WORKER,
            "taqamind_worker",
            "127.0.0.1",
        ):
            raise ValueError("Expected a local dedicated PostgreSQL worker role")
        self.database = database
        self.custody = custody
        self.scratch = scratch.resolve()
        if any(
            self.scratch.is_relative_to(root) or root.is_relative_to(self.scratch)
            for root in (custody.store.root_dir, custody.spool)
        ):
            raise ValueError("Separate worker scratch from trusted custody and scanner files")
        self.scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._supervisor: ProcessJobSupervisor | None = None
        self._stopped = False
        self._observe = observe_phase

    @contextmanager
    def _phase(self, name: str):
        start = perf_counter_ns()
        try:
            yield
        finally:
            if self._observe is not None:
                try:
                    self._observe(name, perf_counter_ns() - start)
                except Exception:
                    pass

    def close(self) -> None:
        self._stopped = True
        if self._supervisor is not None:
            self._supervisor.close()

    def execute_once(self) -> bool:
        if self._stopped:
            return False
        with self._phase("claim"), self.database.transaction() as conn:
            lease = ScientificWorkerRepository.claim(conn)
        if lease is None:
            return False
        try:
            with self._phase("resolve_inputs"), self.database.transaction() as conn:
                inputs = ScientificWorkerRepository.resolve_inputs(conn, lease=lease)
            self._execute(lease, inputs)
        except (LeaseLost, *INACTIVE):
            # A lost scope or fence cannot authorize any new state transition.
            pass
        except (ValueError, ScientificExecutionFailed):
            self._fail(lease, "SCIENTIFIC_EXECUTION_FAILED", retryable=False)
        except OSError:
            self._fail(lease, "SCIENTIFIC_CUSTODY_UNAVAILABLE", retryable=True)
        return True

    def _fail(self, lease: ScientificWorkerLease, code: str, *, retryable: bool) -> None:
        try:
            with self.database.transaction() as conn:
                ScientificWorkerRepository.fail(
                    conn, lease=lease, retryable=retryable, failure_code=code
                )
        except INACTIVE:
            # Delay, cancellation and reclaim can invalidate this fence before failure recording.
            pass

    def _prepare_readiness(self, lease, inputs, reference):
        dataset = inputs.dataset
        if (
            dataset is None
            or dataset.is_synthetic_reference == bp.lab()
            or dataset.parent_revision_id is not None
            or inputs.binding.task_id not in {None, TASK_ID}
            or inputs.mapping is None
        ):
            raise ValueError("This local profile requires a declared raw Bakery input for the configured profile")
        (artifact,) = inputs.artifacts
        if artifact.role != "raw_dataset" or artifact.artifact_id != dataset.artifact_id:
            raise ValueError("Worker did not resolve the declared raw input")
        request = ReadinessInput(
            synthetic=dataset.is_synthetic_reference,confirmed_at=inputs.payload.get("target_confirmed_at"),
            reference=reference,
            factory_id=lease.factory_id,
            revision_id=dataset.revision_id,
            contract_sha256=dataset.contract_sha256,
            mapping=bp.unpack(inputs.mapping.mapping_spec_jsonb,dataset.is_synthetic_reference,training=True),
        )
        if request.mapping.source_units != inputs.mapping.unit_conversions_jsonb:
            raise ValueError("Invalid approved mapping units")
        return (
            request,
            {"dataset.csv": artifact},
            "taqamind.backend.readiness_execution",
            ReadinessOutput,
            dataset.revision_id,
            READINESS_KIND,
        )

    def _prepare_optimization(self, lease, inputs, reference):
        if (
            inputs.scenario is None
            or inputs.optimization_request is None
            or inputs.solver_policy is None
            or inputs.optimization_request.operation_type not in {"allocation", "scheduling"}
            or inputs.optimization_request.task_id != TASK_ID
        ):
            raise ValueError("The approved Bakery optimization references are unavailable")
        artifacts = {artifact.role: artifact for artifact in inputs.artifacts}
        if set(artifacts) != {"optimization_request", "optimization_scenario"}:
            raise ValueError("Unexpected optimization input roles")
        request = OptimizationInput(
            reference=reference,
            factory_id=lease.factory_id,
            scenario_id=inputs.scenario.scenario_id,
            problem_sha256=inputs.scenario.problem_digest_sha256,
            operation_type=inputs.optimization_request.operation_type,
            policy=SolverPolicyRecord.model_validate(inputs.solver_policy),
        )
        return (
            request,
            {
                "request.json": artifacts["optimization_request"],
                "scenario.json": artifacts["optimization_scenario"],
            },
            "taqamind.backend.optimization_execution",
            OptimizationOutput,
            inputs.scenario.scenario_id,
            OPTIMIZATION_KIND,
        )

    def _prepare_training(self, lease, inputs, reference):
        training = inputs.training
        if (
            training is None
            or inputs.dataset is None
            or inputs.source_dataset is None
            or inputs.mapping is None
            or inputs.dataset.is_synthetic_reference == bp.lab()
            or inputs.source_dataset.is_synthetic_reference!=inputs.dataset.is_synthetic_reference
            or inputs.binding.task_id != TASK_ID
        ):
            raise ValueError("No qualified Bakery training prerequisites were resolved")
        artifacts = {artifact.role: artifact for artifact in inputs.artifacts}
        if not {"source_dataset", "raw_dataset", "split_manifest"} <= set(artifacts):
            raise ValueError("Training input roles are incomplete")
        request = TrainingInput(
            synthetic=inputs.dataset.is_synthetic_reference,
            reference=reference,
            factory_id=lease.factory_id,
            training_run_id=training.training_run_id,
            contract_sha256=inputs.dataset.contract_sha256,
            preparation_sha256=training.preparation_semantic_sha256,
            engineered_sha256=inputs.dataset.canonical_content_sha256,
            mapping=bp.unpack(inputs.mapping.mapping_spec_jsonb,inputs.dataset.is_synthetic_reference,training=True),
            candidate_config=TrainingConfiguration.model_validate(training.candidate_config_jsonb),
            lineage_snapshot=LineageSnapshot.decode(inputs.payload.get("lineage_snapshot_zlib")),
        )
        if request.mapping.source_units != inputs.mapping.unit_conversions_jsonb:
            raise ValueError("Invalid training mapping units")
        return (
            request,
            {
                "dataset.csv": artifacts["source_dataset"],
                "engineered.csv": artifacts["raw_dataset"],
                "split.json": artifacts["split_manifest"],
            },
            "taqamind.backend.ml_preparation",
            TrainingOutput,
            training.training_run_id,
            TRAINING_KIND,
        )

    def _prepare_prediction(self, lease, inputs, reference, *, extra_roles=()):
        if (
            inputs.dataset is None
            or inputs.engineered is None
            or inputs.model is None
            or inputs.mapping is None
            or inputs.dataset.is_synthetic_reference == bp.lab()
            or inputs.dataset.is_synthetic_reference != inputs.engineered.is_synthetic_reference
            or inputs.engineered.parent_revision_id != inputs.dataset.revision_id
            or inputs.binding.task_id != TASK_ID
        ):
            raise ValueError("No qualified Bakery prediction inputs")
        artifact = {row.role: row for row in inputs.artifacts}
        if set(artifact) != {"raw_dataset", "engineered_dataset", "model", *extra_roles}:
            raise ValueError("Unexpected prediction artifact roles")
        evidence = ModelEvidence.decode(inputs.payload.get("model_evidence"))
        version = evidence.entry.version
        if (
            (evidence.profile=="synthetic_bakery_initial")!=inputs.dataset.is_synthetic_reference
            or version.contract_sha256 != inputs.model.contract_sha256
            or version.implementation_sha256 != inputs.model.implementation_sha256
            or version.preparation_semantic_sha256 != inputs.model.preparation_semantic_sha256
            or version.artifact.content_sha256 != artifact["model"].content_sha256
            or version.scope.factory_id != lease.factory_id
        ):
            raise ValueError("Authorized prediction model evidence changed")
        request = PredictionInput(
            reference=reference,
            factory_id=lease.factory_id,
            source_revision_id=inputs.dataset.revision_id,
            scope_time=inputs.payload.get("execution_scope_time"),
            execution_id=UUID(str(inputs.payload.get("execution_id"))),
            model_id=inputs.model.model_version_id,
            mapping=bp.unpack(inputs.mapping.mapping_spec_jsonb,inputs.dataset.is_synthetic_reference,training=False),
            model_evidence=evidence.encode(),
            engineered_sha256=inputs.engineered.canonical_content_sha256,
            observation_proof=inputs.payload.get("observation_proof"),
        )
        if request.mapping.source_units != inputs.mapping.unit_conversions_jsonb:
            raise ValueError("Invalid prediction mapping units")
        return (
            request,
            {
                "dataset.csv": artifact["raw_dataset"],
                "engineered.csv": artifact["engineered_dataset"],
                "model.bin": artifact["model"],
            },
            "taqamind.backend.prediction_execution",
            PredictionOutput,
            inputs.dataset.revision_id,
            PREDICTION_KIND,
        )

    def _prepare_valuation(self, lease, inputs, reference):
        if inputs.price is None or inputs.prediction is None:
            raise ValueError("Missing scoped valuation inputs")
        price = inputs.price
        prediction = inputs.prediction
        payload = inputs.payload
        authority = SyntheticEconomicAuthority.model_validate(payload.get("authority"))
        expected_price = authority.price
        if (
            authority.factory_id != lease.factory_id
            or str(authority.database_price_id) != str(price["price_id"])
            or authority.price_sha256 != price["content_sha256"]
            or expected_price.currency != price["currency_code"]
            or expected_price.denominator_unit != price["unit_code"]
            or expected_price.material_or_scrap_code != price["material_code"]
            or expected_price.policy_version != price["policy_version"]
            or expected_price.unit_price != Decimal(price["unit_price"])
            or price["price_kind"] != "disposal_cost"
            or payload.get("payload_sha256") != prediction["payload_sha256"]
        ):
            raise ValueError("Qualified economic or issuance authority changed")
        (artifact,) = inputs.artifacts
        if artifact.role != "prediction" or artifact.content_sha256 != prediction["payload_sha256"]:
            raise ValueError("Unrelated prediction artifact for valuation")
        prediction_id = UUID(str(prediction["prediction_id"]))
        request = ValuationInput(
            reference=reference,
            database_prediction_id=prediction_id,
            receipt_sha256=payload.get("receipt_sha256"),
            payload_sha256=artifact.content_sha256,
            model_evidence=payload.get("model_evidence"),
            observation_proof=payload.get("observation_proof"),
            authority=authority,
        )
        return (
            request,
            {"prediction.json": artifact},
            "taqamind.backend.financial_execution",
            ValuationOutput,
            prediction_id,
            VALUATION_KIND,
        )

    def _prepare_cei(self, lease, inputs, reference):
        if inputs.workflow is None or inputs.price is None or inputs.scenario is None:
            raise ValueError("Incomplete qualified CEI binding")
        roles = ("optimization_request", "optimization_scenario")
        prediction, artifacts, *_ = self._prepare_prediction(
            lease, inputs, reference, extra_roles=roles
        )
        if inputs.optimization_request is None or inputs.solver_policy is None:
            raise ValueError("No authorized Bakery optimization request or policy")
        economics = SyntheticEconomicAuthority.model_validate(inputs.payload.get("authority"))
        planning = SyntheticPlanningAuthority.model_validate(inputs.payload.get("planning"))
        if (
            economics.factory_id != lease.factory_id
            or planning.factory_id != lease.factory_id
            or planning.scenario_id != inputs.scenario.scenario_id
            or str(economics.database_price_id) != str(inputs.price["price_id"])
            or economics.price_sha256 != inputs.price["content_sha256"]
            or economics.price.unit_price != Decimal(inputs.price["unit_price"])
            or inputs.price["price_kind"] != "disposal_cost"
        ):
            raise ValueError("Qualified CEI economic or planning authority differed")
        workflow_id = UUID(str(inputs.workflow["workflow_id"]))
        if UUID(str(inputs.payload.get("request_id"))) != UUID(str(inputs.workflow["request_id"])):
            raise ValueError("Qualified CEI workflow identity differed")
        bound = {row.role: row for row in inputs.artifacts}
        return (
            CEIInput(
                reference=reference,
                request_id=UUID(str(inputs.payload.get("request_id"))),
                workflow_id=workflow_id,
                committed_prediction_id=self._result_id(lease, PREDICTION_KIND),
                prediction=prediction,
                economics=economics,
                planning=planning,
                optimization=OptimizationInput(
                    reference=reference,
                    factory_id=lease.factory_id,
                    scenario_id=inputs.scenario.scenario_id,
                    problem_sha256=inputs.scenario.problem_digest_sha256,
                    operation_type="allocation",
                    policy=SolverPolicyRecord.model_validate(inputs.solver_policy),
                ),
            ),
            artifacts
            | {
                "request.json": bound["optimization_request"],
                "scenario.json": bound["optimization_scenario"],
            },
            "taqamind.backend.cei_execution",
            CEIOutput,
            workflow_id,
            CEI_KIND,
        )

    @staticmethod
    def _result_id(lease, kind):
        # The qualified publication functions derive each atomic result key identically.
        ident = f"taqamind.pub.v1:{lease.organization_id}:{lease.job_id}:{kind}"
        return UUID(hex=hashlib.md5(ident.encode(), usedforsecurity=False).hexdigest())

    def _execute(self, lease: ScientificWorkerLease, inputs: ScientificWorkerInputs) -> None:
        reference = uuid4()
        if bp.lab() and lease.job_type not in {"dataset_validation","ml_train","ml_predict"}:
            raise ValueError("Job not enabled on this worker")
        match lease.job_type:
            case "dataset_validation":
                prepared = self._prepare_readiness(lease, inputs, reference)
            case "or_solve":
                prepared = self._prepare_optimization(lease, inputs, reference)
            case "ml_train":
                prepared = self._prepare_training(lease, inputs, reference)
            case "ml_predict":
                prepared = self._prepare_prediction(lease, inputs, reference)
            case "financial_valuation":
                prepared = self._prepare_valuation(lease, inputs, reference)
            case "integrated_cei":
                prepared = self._prepare_cei(lease, inputs, reference)
            case _:
                self._fail(lease, "SCIENTIFIC_OPERATION_UNAVAILABLE", retryable=False)
                return
        request, artifacts, module, output_schema, subject, kind = prepared
        deadline = monotonic() + (inputs.deadline_at - datetime.now(UTC)).total_seconds()
        renewal_due = 0.0

        def checkpoint() -> None:
            nonlocal renewal_due
            if self._stopped or monotonic() >= deadline:
                raise LeaseLost
            if monotonic() < renewal_due:
                return
            with self._phase("heartbeat"), self.database.transaction() as conn:
                renewed = ScientificWorkerRepository.renew(conn, lease=lease)
            if not renewed.extended or renewed.cancel_requested:
                raise LeaseLost
            renewal_due = monotonic() + 3.0

        def command(_, directory: Path) -> tuple[str, ...]:
            (directory / "input.json").write_text(request.model_dump_json(), encoding="utf-8")
            for filename, artifact in artifacts.items():
                (directory / filename).write_bytes(self.custody.read_input(artifact))
            return (sys.executable, "-I", "-B", "-c", ENTRYPOINT, SOURCE_PATH, module)

        output = None

        def consume(directory: Path, staged) -> None:
            nonlocal output
            result = output_schema.model_validate_json(
                read_bounded(directory / "outcome.json", 64 * 1024)
            )
            if isinstance(result, ReadinessOutput):
                identity = result.revision_id
            elif isinstance(result, PredictionOutput):
                identity = result.source_revision_id
            elif isinstance(result, CEIOutput):
                identity = result.workflow_id
            elif isinstance(result, ValuationOutput):
                identity = result.database_prediction_id
            elif isinstance(result, OptimizationOutput):
                identity = result.scenario_id
            else:
                identity = result.training_run_id
            if (staged.reference, result.reference, identity) != (reference, reference, subject):
                raise ScientificExecutionFailed("Scientific output has an unrelated identity")
            if isinstance(result, CEIOutput):
                output = (
                    result,
                    {
                        kind: read_bounded(directory / path, MAX_CUSTODY_BYTES)
                        for kind, path in CEI_FILES.items()
                    },
                )
                return
            filename = "evidence.bin" if isinstance(result, TrainingOutput) else "evidence.json"
            output = (result, read_bounded(directory / filename, MAX_CUSTODY_BYTES))

        # The supervisor may only accept one subprocess at a time.
        self._supervisor = ProcessJobSupervisor(
            command,
            scratch_root=self.scratch,
            max_rss_bytes=1024**3,
            consume=consume,
        )
        try:
            checkpoint()
            with self._phase("supervised_compute_and_input_copy"):
                self._supervisor(
                    JobLease(
                        reference,
                        lease.worker_id,
                        "",
                        inputs.deadline_at,
                        lease.job_type,
                        reference,
                    ),
                    deadline=deadline,
                    checkpoint=checkpoint,
                )
        finally:
            self._supervisor = None
        if output is None:
            raise ScientificExecutionFailed("No confirmed scientific output")
        summary, content = output
        checkpoint()
        if isinstance(summary, CEIOutput):
            self._publish_cei(lease, inputs, summary, content, checkpoint)
            return
        digest = hashlib.sha256(content).hexdigest()
        if isinstance(summary, TrainingOutput) and summary.artifact_sha256 != digest:
            raise ScientificExecutionFailed("The model bytes do not match the trained artifact")
        if isinstance(summary, PredictionOutput) and summary.payload_sha256 != digest:
            raise ScientificExecutionFailed("The prediction payload does not match the issuance")
        admitted = self._stage_and_scan(lease, kind, content, checkpoint)
        if admitted is None:
            return
        handle, digest = admitted
        if isinstance(summary, ReadinessOutput):
            entry, publish = self._readiness_publication(inputs, summary, handle, digest)
        elif isinstance(summary, OptimizationOutput):
            entry, publish = self._optimization_publication(inputs, summary, handle, digest)
        elif isinstance(summary, TrainingOutput):
            entry, publish = self._training_publication(inputs, summary, handle)
        elif isinstance(summary, ValuationOutput):
            entry, publish = self._valuation_publication(inputs, summary, handle, digest)
        else:
            entry, publish = self._prediction_publication(inputs, summary, handle)
        entries = entry if isinstance(entry, tuple) else (entry,)
        self._commit(lease, entries, publish)

    def _stage_and_scan(self, lease, kind, content, checkpoint):
        checkpoint()
        digest = hashlib.sha256(content).hexdigest()
        media = "application/octet-stream" if kind == TRAINING_KIND else "application/json"
        with self._phase("stage_output"), self.database.transaction() as conn:
            handle = ScientificWorkerRepository.stage_output(
                conn,
                lease=lease,
                kind=kind,
                content_sha256=digest,
                byte_size=len(content),
                media_type=media,
            )
        with self._phase("storage_write"):
            receipt = self.custody.stage(handle, content)
        with self._phase("scanner_wait"):
            scanned = self.custody.await_scan(receipt, checkpoint)
        if not scanned:
            self._fail(lease, "SCIENTIFIC_SCANNER_REJECTED", retryable=False)
            return
        checkpoint()
        return handle, digest

    def _publish_cei(self, lease, inputs, summary, contents, checkpoint):
        if (
            hashlib.sha256(contents[PREDICTION_KIND]).hexdigest()
            != summary.prediction.payload_sha256
        ):
            raise ScientificExecutionFailed("The CEI prediction issuance did not match its payload")
        staged = {}
        for kind, content in contents.items():
            admitted = self._stage_and_scan(lease, kind, content, checkpoint)
            if admitted is None:
                return
            staged[kind] = admitted
        pred_handle, _ = staged[PREDICTION_KIND]
        pred_entries, publish_prediction = self._prediction_publication(
            inputs, summary.prediction, pred_handle
        )
        financial_handle, financial_digest = staged[VALUATION_KIND]
        pred_id = self._result_id(lease, PREDICTION_KIND)
        finance_entry, publish_finance = self._valuation_publication(
            inputs, summary.valuation, financial_handle, financial_digest, prediction_id=pred_id
        )
        opt_handle, opt_digest = staged[OPTIMIZATION_KIND]
        opt_entry, publish_optimization = self._optimization_publication(
            inputs, summary.optimization, opt_handle, opt_digest
        )
        cei_handle, cei_digest = staged[CEI_KIND]
        evidence = {
            "workflow_id": summary.workflow_id,
            "dependency_binding_sha256": summary.dependency_sha256,
            "projection_sha256": summary.projection_sha256,
            "economics_sha256": financial_digest,
            "evidence_sha256": cei_digest,
            "issuance_receipt_sha256": summary.prediction.receipt_sha256,
            "canonical_evidence_artifact_id": cei_handle.artifact_id,
        }
        finance_id = self._result_id(lease, VALUATION_KIND)
        optimization_id = self._result_id(lease, OPTIMIZATION_KIND)
        cei_entry = scientific_manifest_entry(
            CEI_KIND,
            evidence
            | {
                "non_execution_attestation": True,
                "prediction_id": pred_id,
                "indicative_outcome_id": finance_id,
                "opt_result_id": optimization_id,
            },
        )

        def publish(conn, active):
            if publish_prediction(conn, active) != pred_id:
                raise ScientificExecutionFailed("Unexpected committed CEI prediction identity")
            if publish_finance(conn, active) != finance_id:
                raise ScientificExecutionFailed("Unexpected committed CEI financial identity")
            if publish_optimization(conn, active) != optimization_id:
                raise ScientificExecutionFailed("Unexpected committed CEI optimization identity")
            IntegrationRepository.publish_integrated_decision_evidence(
                conn, **active.publication_arguments(), **evidence
            )

        checkpoint()
        self._commit(lease, (*pred_entries, finance_entry, opt_entry, cei_entry), publish)

    def _commit(self, lease, entries, publish):
        manifest_sha = scientific_manifest_sha256(
            organization_id=lease.organization_id,
            factory_id=lease.factory_id,
            job_id=lease.job_id,
            canonical_request_sha256=lease.canonical_request_sha256,
            entries=entries,
        )
        try:
            with self._phase("publication"), self.database.transaction() as conn:
                handle = ScientificWorkerRepository.begin_publication(
                    conn, lease=lease, entries=entries
                )
                if handle.manifest_sha256 != manifest_sha:
                    raise ValueError("Canonical publication digest differed")
                publish(conn, lease)
                ScientificWorkerRepository.commit_publication(conn, lease=lease)
        except TRANSPORT:
            # A failed reconciliation leaves the attempt to the authoritative lease/reclaim path.
            with self.database.read_transaction() as conn:
                ScientificWorkerRepository.reconcile_publication(
                    conn, lease=lease, manifest_sha256=manifest_sha
                )

    @staticmethod
    def _readiness_publication(inputs, summary, handle, digest):
        dataset = inputs.dataset
        assert dataset is not None and inputs.mapping is not None
        arguments = {
            "revision_id": dataset.revision_id,
            "readiness_status": summary.readiness_status,
            "blocking_issue_count": summary.blocking_issue_count,
            "warning_count": summary.warning_count,
            "evidence_artifact_id": handle.artifact_id,
        }
        profile = {
            "rows": dataset.row_count,
            "synthetic_reference": dataset.is_synthetic_reference,
            "approval_id":str(inputs.mapping.approval_id),
            "contract_sha256": dataset.contract_sha256,
            "approved_mapping_sha256": inputs.mapping.spec_sha256,
            "engineered_sha256": summary.engineered_sha256,
        }
        entry = scientific_manifest_entry(
            READINESS_KIND,
            arguments | {"profile_summary_jsonb": profile, "evidence_artifact_sha256": digest},
        )

        def publish(conn, lease):
            return IndustrialDataRepository.publish_validation_readiness(
                conn,
                **lease.publication_arguments(),
                **arguments,
                profile_summary=profile,
                evidence_sha256=digest,
            )

        return entry, publish

    @staticmethod
    def _optimization_publication(inputs, summary, handle, digest):
        scenario = inputs.scenario
        request = inputs.optimization_request
        assert scenario is not None and request is not None and inputs.solver_policy is not None
        policy = SolverPolicyRecord.model_validate(inputs.solver_policy)
        arguments = {
            "opt_request_id": request.opt_request_id,
            "scenario_id": scenario.scenario_id,
            "solver_status": summary.solver_status,
            "objective_value": summary.objective_value,
            "effective_policy_consistent": True,
            "operation_digest_sha256": summary.operation_digest,
            "attestation_digest_sha256": summary.attestation_digest,
            "canonical_attestation_artifact_id": handle.artifact_id,
        }
        requested_policy = policy.model_dump(
            exclude={"organization_id", "solver_policy_id", "created_at", "is_active"}
        )
        entry = scientific_manifest_entry(
            OPTIMIZATION_KIND,
            arguments
            | {
                "is_approved_operational_decision": False,
                "attestation_artifact_sha256": digest,
                "request_payload_sha256": request.request_payload_sha256,
                "operation_type": request.operation_type,
                "problem_digest_sha256": scenario.problem_digest_sha256,
                "solver_policy_id": policy.solver_policy_id,
                "requested_policy": requested_policy,
            },
        )

        def publish(conn, lease):
            return OptimizationRepository.publish_optimization_result(
                conn, **lease.publication_arguments(), **arguments
            )

        return entry, publish

    @staticmethod
    def _training_publication(inputs, summary, handle):
        training = inputs.training
        dataset = inputs.dataset
        assert training is not None and dataset is not None
        arguments = {
            "training_run_id": training.training_run_id,
            "model_artifact_id": handle.artifact_id,
            "contract_sha256": summary.contract_sha256,
            "implementation_sha256": summary.implementation_sha256,
            "preparation_semantic_sha256": summary.preparation_sha256,
            "primary_metric_name": "mae",
            "primary_metric_value": summary.primary_mae,
        }
        entry = scientific_manifest_entry(
            TRAINING_KIND,
            arguments
            | {
                "training_dataset_revision_id": dataset.revision_id,
                "split_id": training.split_id,
                "metrics_jsonb": {
                    "mae": summary.primary_mae,
                    EVIDENCE_FIELD: summary.model_evidence,
                },
                "previous_model_version_id": None,
            },
        )

        def publish(conn, lease):
            return MLRepository.publish_model_version(
                conn,
                **lease.publication_arguments(),
                **arguments,
                metrics={"mae": float(summary.primary_mae), EVIDENCE_FIELD: summary.model_evidence},
            )

        return entry, publish

    @staticmethod
    def _prediction_publication(inputs, summary, handle):
        assert (
            inputs.model is not None
            and inputs.dataset is not None
            and inputs.engineered is not None
        )
        if summary.model_id != inputs.model.model_version_id:
            raise ScientificExecutionFailed("Prediction output does not match the admitted model")
        arguments = {
            "model_version_id": summary.model_id,
            "request_revision_id": inputs.dataset.revision_id,
            "engineered_revision_id": inputs.engineered.revision_id,
            "receipt_sha256": summary.receipt_sha256,
            "payload_sha256": summary.payload_sha256,
            "canonical_payload_artifact_id": handle.artifact_id,
            "is_synthetic_reference": inputs.dataset.is_synthetic_reference,
        }
        entries = (
            scientific_manifest_entry(
                PREDICTION_KIND, arguments | {"row_count": len(summary.rows)}
            ),
            *(
                scientific_manifest_entry(
                    "prediction_row", row.model_dump() | {"drift_score": None}
                )
                for row in summary.rows
            ),
        )

        def publish(conn, lease):
            return MLRepository.publish_prediction_execution(
                conn,
                **lease.publication_arguments(),
                **arguments,
                rows=[row.model_dump(mode="json") for row in summary.rows],
            )

        return entries, publish

    @staticmethod
    def _valuation_publication(inputs, summary, handle, digest, *, prediction_id=None):
        assert inputs.price is not None
        if prediction_id is None:
            assert inputs.prediction is not None
            prediction_id = inputs.prediction["prediction_id"]
        if (
            str(summary.database_prediction_id) != str(prediction_id)
            or str(summary.database_price_id) != str(inputs.price["price_id"])
            or summary.price_sha256 != inputs.price["content_sha256"]
            or summary.currency != inputs.price["currency_code"]
        ):
            raise ScientificExecutionFailed("Valuation output disagrees with the bound inputs")
        arguments = {
            "prediction_id": summary.database_prediction_id,
            "platform_module": "waste",
            "accounting_scope": summary.accounting_scope,
            "price_id": summary.database_price_id,
            "tariff_id": None,
            "currency_code": summary.currency,
            "indicative_amount": summary.amount,
            "is_synthetic_reference": True,
            "canonical_evidence_artifact_id": handle.artifact_id,
            "evidence_sha256": digest,
            "as_of": summary.as_of,
        }

        def publish(conn, lease):
            return AnalyticsRepository.publish_indicative_financial_outcome(
                conn, **lease.publication_arguments(), **arguments
            )

        return scientific_manifest_entry(
            VALUATION_KIND, arguments | {"is_realized_savings": False}
        ), publish
