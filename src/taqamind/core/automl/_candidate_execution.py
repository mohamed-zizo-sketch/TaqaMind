"""Coordinator-only completion verification and authoritative candidate publication."""

from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from taqamind.core.automl._candidate_supervisor import Observation, supervise
from taqamind.core.automl.candidate_preprocessing import preprocessing_identity
from taqamind.core.interfaces.candidates import (
    CandidateExecutionEvidence,
    CandidateModelReference,
    CandidateResult,
    CandidateStatus,
)
from taqamind.core.interfaces.results import ExecutionError, StageTiming
from taqamind.core.interfaces.training import ModelFamily, ModelParameter

_MESSAGES = {
    "RUN_BUDGET_EXHAUSTED": "Remaining training budget cannot admit a candidate.",
    "OPTIONAL_DEPENDENCY_UNAVAILABLE": "Optional XGBoost dependency is absent.",
    "CANDIDATE_TIMEOUT": "Candidate exceeded its execution deadline.",
    "MEMORY_LIMIT": "Sampled worker tree RSS exceeded the memory threshold.",
    "MONITORING_UNAVAILABLE": "Required sampled worker monitoring failed while worker was alive.",
    "WORKER_STARTUP_FAILED": "Candidate process could not start.",
    "WORKER_EXIT": "Candidate worker exited unexpectedly.",
    "WORKER_PROTOCOL_ERROR": "Candidate completion could not be verified.",
    "CANDIDATE_TRAINING_FAILED": "Candidate training failed.",
}


def execute_trial(
    planned,
    position,
    *,
    workspace: Path,
    request: dict,
    context,
    execution_deadline: float,
    run_deadline: float,
    xgboost: bool,
    model_storage,
    supervisor=supervise,
) -> CandidateResult:
    started_at, started = datetime.now(UTC), monotonic()
    candidate = planned.requested
    publication = None
    validated_candidate_result: CandidateResult | None = None
    metrics = ()
    observation = Observation()
    try:
        if started >= execution_deadline:
            reason = "RUN_BUDGET_EXHAUSTED"
        elif candidate.family == ModelFamily.XGBOOST and not xgboost:
            reason = "OPTIONAL_DEPENDENCY_UNAVAILABLE"
        else:
            with TemporaryDirectory(prefix="trial-", dir=workspace) as temporary:
                folder = Path(temporary)
                effective_config = candidate.model_copy(
                    update={
                        "parameters": tuple(
                            ModelParameter(name=name, value=value)
                            for name, value in planned.parameters
                        ),
                    }
                )
                observation = supervisor(
                    folder,
                    workspace,
                    {
                        **request,
                        "candidate": effective_config.model_dump_json(),
                        "candidate_id": str(candidate.candidate_id),
                    },
                    execution_deadline,
                )
                reason = observation.reason
                completion = observation.completion
                if reason is None and monotonic() >= execution_deadline:
                    reason = "CANDIDATE_TIMEOUT"
                if reason is None:
                    then = monotonic()
                    profile = preprocessing_identity()
                    matches = (
                        completion is not None
                        and completion.profile == profile["profiles"][candidate.family.value]
                        and completion.preprocessing_version == profile["version"]
                        and completion.family == candidate.family
                        and completion.bundle_version == 1
                        and all(duration >= 0 for duration in completion.phases.values())
                    )
                    if (
                        matches
                        and completion.status == "infrastructure_error"
                        and (
                            completion.error_type == "ImportError"
                            and completion.reason is None
                            and all(
                                value is None
                                for value in (
                                    completion.size,
                                    completion.digest,
                                    completion.metrics,
                                    completion.validation_rows,
                                )
                            )
                        )
                    ):
                        raise ImportError(
                            "Candidate worker dependency or estimator initialization failed"
                        )
                    coherent_failure = (
                        matches
                        and completion.reason == "CANDIDATE_TRAINING_FAILED"
                        and completion.error_type is not None
                        and all(
                            value is None
                            for value in (
                                completion.size,
                                completion.digest,
                                completion.metrics,
                                completion.validation_rows,
                            )
                        )
                        and not (folder / "bundle").exists()
                    )
                    if coherent_failure and completion.status == "failed":
                        reason = completion.reason
                    elif (
                        not matches
                        or completion.status != "succeeded"
                        or completion.reason
                        or completion.error_type is not None
                        or completion.size is None
                        or completion.size > request["limit"]
                        or not completion.digest
                        or completion.validation_rows != request["validation_rows"]
                        or completion.metrics is None
                        or sorted(metric.metric.value for metric in completion.metrics)
                        != sorted(request["metrics"])
                    ):
                        reason = "WORKER_PROTOCOL_ERROR"
                    else:
                        try:
                            stream = (folder / "bundle").open("rb")
                        except FileNotFoundError:
                            reason = "WORKER_PROTOCOL_ERROR"
                        else:
                            with stream:
                                stream.seek(0, 2)
                                if stream.tell() != completion.size:
                                    reason = "WORKER_PROTOCOL_ERROR"
                                else:
                                    stream.seek(0)
                                    if (
                                        file_digest(stream, "sha256").hexdigest()
                                        != completion.digest
                                    ):
                                        reason = "WORKER_PROTOCOL_ERROR"
                                observation.phases["bundle_verify"] = monotonic() - then
                                if reason is None and monotonic() >= execution_deadline:
                                    reason = "CANDIDATE_TIMEOUT"
                                if reason is None:
                                    reference = CandidateModelReference(
                                        artifact_id=uuid4(),
                                        factory_id=context.factory_id,
                                        execution_id=context.execution_id,
                                        candidate_id=candidate.candidate_id,
                                        content_sha256=completion.digest,
                                        size_bytes=completion.size,
                                    )
                                    candidate_metrics = tuple(completion.metrics)
                                    try:
                                        # R01: Validate CandidateResult invariants BEFORE put().
                                        validated_candidate_result = CandidateResult(
                                            candidate_id=candidate.candidate_id,
                                            status=CandidateStatus.SUCCEEDED,
                                            timing=StageTiming(
                                                started_at=started_at,
                                                finished_at=max(started_at, datetime.now(UTC)),
                                            ),
                                            validation_metrics=candidate_metrics,
                                            evaluated_row_count=request["validation_rows"],
                                            model_reference=reference,
                                            execution=CandidateExecutionEvidence(
                                                schedule_position=position,
                                                effective_parameters=dict(planned.parameters),
                                                elapsed_seconds=monotonic() - started,
                                                reason=None,
                                                phases={
                                                    **(completion.phases if completion else {}),
                                                    **observation.phases,
                                                },
                                                native_pools=completion.native_pools
                                                if completion
                                                else (),
                                                worker_pid=observation.pid,
                                                peak_worker_rss=observation.peak_rss,
                                                monitoring_samples=observation.monitoring_samples,
                                                descendant_count=observation.descendant_count,
                                                worker_exit_code=observation.exit_code,
                                                termination_requested=observation.terminated,
                                                parent_rss_before=observation.parent_rss_before,
                                                parent_rss_after=observation.parent_rss_after,
                                                unreferenced_artifact=None,
                                            ),
                                        )
                                    except ValidationError:
                                        reason = "WORKER_PROTOCOL_ERROR"
                                    else:
                                        stream.seek(0)
                                        then = monotonic()
                                        try:
                                            model_storage.put(
                                                factory_id=context.factory_id,
                                                reference=reference,
                                                stream=stream,
                                            )
                                        except BaseException as exc:
                                            exc.add_note(
                                                f"Verify publication ownership for artifact "
                                                f"{reference.artifact_id} in execution "
                                                f"{reference.execution_id} before reconciliation."
                                            )
                                            raise
                                        observation.phases["publication"] = monotonic() - then
                                        publication = reference
                                        metrics = candidate_metrics
                                        if monotonic() >= execution_deadline:
                                            reason = "CANDIDATE_TIMEOUT"
                cleaning = monotonic()
            observation.phases["scratch_cleanup"] = monotonic() - cleaning
            if reason is None and monotonic() >= run_deadline:
                reason = "CANDIDATE_TIMEOUT"

        success = reason is None
        skipped = reason in {"RUN_BUDGET_EXHAUSTED", "OPTIONAL_DEPENDENCY_UNAVAILABLE"}
        status = (
            CandidateStatus.SUCCEEDED
            if success
            else CandidateStatus.SKIPPED
            if skipped
            else CandidateStatus.FAILED
        )
        completion = observation.completion
        message = _MESSAGES.get(reason)
        if (
            reason == "CANDIDATE_TRAINING_FAILED"
            and completion is not None
            and completion.error_type == "PreprocessingAllocation"
        ):
            message = "Candidate preprocessing allocation estimate exceeds the configured limit."
        if success and validated_candidate_result is not None:
            return validated_candidate_result.model_copy(
                update={
                    "timing": StageTiming(
                        started_at=started_at, finished_at=max(started_at, datetime.now(UTC))
                    ),
                    "execution": validated_candidate_result.execution.model_copy(
                        update={
                            "elapsed_seconds": monotonic() - started,
                            "phases": {
                                **(completion.phases if completion else {}),
                                **observation.phases,
                            },
                        }
                    ),
                }
            )
        return CandidateResult(
            candidate_id=candidate.candidate_id,
            status=status,
            timing=StageTiming(
                started_at=started_at, finished_at=max(started_at, datetime.now(UTC))
            ),
            validation_metrics=metrics if success else (),
            evaluated_row_count=request["validation_rows"] if success else None,
            model_reference=publication if success else None,
            skip_reason=_MESSAGES[reason] if skipped else None,
            error=ExecutionError(code=reason, message=message)
            if not success and not skipped
            else None,
            execution=CandidateExecutionEvidence(
                schedule_position=position,
                effective_parameters=dict(planned.parameters),
                elapsed_seconds=monotonic() - started,
                reason=reason,
                phases={**(completion.phases if completion else {}), **observation.phases},
                native_pools=completion.native_pools if completion else (),
                worker_pid=observation.pid,
                peak_worker_rss=observation.peak_rss,
                monitoring_samples=observation.monitoring_samples,
                descendant_count=observation.descendant_count,
                worker_exit_code=observation.exit_code,
                termination_requested=observation.terminated,
                parent_rss_before=observation.parent_rss_before,
                parent_rss_after=observation.parent_rss_after,
                unreferenced_artifact=publication if not success else None,
            ),
        )
    except BaseException as exc:
        if publication is not None:
            exc.add_note(
                f"Verify publication ownership for artifact "
                f"{publication.artifact_id} in execution "
                f"{context.execution_id} candidate "
                f"{candidate.candidate_id} before reconciliation."
            )
        raise
