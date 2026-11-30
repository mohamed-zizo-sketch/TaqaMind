"""Sequential supervisor for trusted, disposable candidate processes."""

import multiprocessing
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from time import monotonic
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from taqamind.core.automl._candidate_transport import _strict_json_loads
from taqamind.core.automl._candidate_worker import MAX_MESSAGE_BYTES, candidate_worker
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.candidates import ValidationMetric
from taqamind.core.interfaces.execution_policy import SAMPLE_SECONDS
from taqamind.core.interfaces.training import ModelFamily

_GRACE_SECONDS = 0.25


class Completion(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    version: Literal[1]
    run: UUID
    candidate_id: UUID
    status: Literal["succeeded", "failed", "infrastructure_error"]
    bundle_version: Literal[1]
    family: ModelFamily
    profile: str
    preprocessing_version: int
    phases: dict[str, float] = Field(max_length=12)
    native_pools: list[tuple[str, Literal[1]]] = Field(max_length=32)
    reason: Literal["CANDIDATE_TRAINING_FAILED"] | None = None
    error_type: str | None = Field(default=None, max_length=100)
    size: int | None = Field(default=None, gt=0)
    digest: SHA256Digest | None = None
    validation_rows: int | None = Field(default=None, gt=0)
    metrics: list[ValidationMetric] | None = Field(default=None, max_length=8)

    @model_validator(mode="after")
    def validate_completion_phases(self) -> Self:
        if any(not isfinite(val) or val < 0 for val in self.phases.values()):
            raise ValueError("Completion phase durations must be finite and non-negative.")
        return self


@dataclass(slots=True)
class Observation:
    reason: str | None = None
    completion: Completion | None = None
    pid: int | None = None
    peak_rss: int = 0
    monitoring_samples: int = 0
    parent_rss_before: int = 0
    parent_rss_after: int = 0
    phases: dict[str, float] = field(default_factory=dict)
    descendant_count: int = 0
    exit_code: int | None = None
    terminated: bool = False


def require_monitoring():
    try:
        import psutil
        import threadpoolctl
    except ImportError as exc:
        raise ValueError("WP06 requires sampled monitoring and native thread controls") from exc
    return psutil, threadpoolctl


def parse_completion_payload(body: bytes) -> Completion:
    """Strictly parse worker completion JSON rejecting duplicate keys and non-finite numbers."""
    return Completion.model_validate(_strict_json_loads(body))


def _reap(process, descendants, psutil):
    if process.is_alive():
        process.terminate()
    process.join(_GRACE_SECONDS)
    if process.is_alive():
        process.kill()
        process.join(max(_GRACE_SECONDS, 1.0))
    live = [child for child in descendants.values() if child.is_running()]
    for child in live:
        try:
            child.kill()  # psutil checks PID identity before signaling.
        except psutil.NoSuchProcess:
            pass
    _, surviving = psutil.wait_procs(live, timeout=_GRACE_SECONDS)
    if process.is_alive() or process.exitcode is None or surviving:
        raise RuntimeError("Candidate worker cleanup could not be verified")


def supervise(
    folder: Path,
    inputs: Path,
    request: dict,
    deadline: float,
    *,
    worker=None,
) -> Observation:
    psutil, _ = require_monitoring()
    observation = Observation()
    parent = psutil.Process()
    observation.parent_rss_before = parent.memory_info().rss
    process = multiprocessing.get_context("spawn").Process(
        target=worker or candidate_worker,
        args=(folder, inputs, request),
        daemon=True,
    )
    descendants = {}
    started = monotonic()
    ready = False
    try:
        try:
            process.start()
        except (OSError, RuntimeError):
            observation.reason = "WORKER_STARTUP_FAILED"
            return observation
        observation.pid = process.pid
        try:
            root = psutil.Process(process.pid)
        except psutil.NoSuchProcess:
            if process.is_alive():
                observation.reason = "MONITORING_UNAVAILABLE"
            root = None
        except psutil.AccessDenied:
            observation.reason = "MONITORING_UNAVAILABLE"
            root = None
        while observation.reason is None:
            now = monotonic()
            if now >= deadline:
                observation.reason = "CANDIDATE_TIMEOUT"
                break
            if not ready and (folder / "ready").is_file():
                ready = True
                observation.phases["worker_ready"] = now - started
            if not process.is_alive():
                break
            if root is None:
                observation.reason = "MONITORING_UNAVAILABLE"
                break
            try:
                descendants.update({child.pid: child for child in root.children(recursive=True)})
            except psutil.NoSuchProcess:
                if process.is_alive():
                    observation.reason = "MONITORING_UNAVAILABLE"
                    break
                root = None
            except psutil.AccessDenied:
                observation.reason = "MONITORING_UNAVAILABLE"
                break
            if root is None:
                break
            try:
                if not root.is_running():
                    if process.is_alive():
                        observation.reason = "MONITORING_UNAVAILABLE"
                    break
                rss = root.memory_info().rss
            except psutil.NoSuchProcess:
                if process.is_alive():
                    observation.reason = "MONITORING_UNAVAILABLE"
                break
            except psutil.AccessDenied:
                observation.reason = "MONITORING_UNAVAILABLE"
                break
            dead_children = []
            for child_pid, monitored_process in descendants.items():
                try:
                    if monitored_process.is_running():
                        rss += monitored_process.memory_info().rss
                    else:
                        dead_children.append(child_pid)
                except psutil.NoSuchProcess:
                    dead_children.append(child_pid)
                except psutil.AccessDenied:
                    observation.reason = "MONITORING_UNAVAILABLE"
                    break
            for child_pid in dead_children:
                descendants.pop(child_pid, None)
            if observation.reason is not None:
                break
            observation.monitoring_samples += 1
            observation.peak_rss = max(rss, observation.peak_rss)
            if rss > request["limit"]:
                observation.reason = "MEMORY_LIMIT"
                break
            process.join(min(SAMPLE_SECONDS, max(0.0, deadline - monotonic())))
    finally:
        then = monotonic()
        if process.pid is not None:
            observation.terminated = process.is_alive()
            _reap(process, descendants, psutil)
            observation.exit_code = process.exitcode
            observation.descendant_count = len(descendants)
        process.close()
        observation.phases["worker_reap"] = monotonic() - then
        observation.parent_rss_after = parent.memory_info().rss
    if observation.reason is not None:
        return observation
    if observation.exit_code != 0:
        observation.reason = "WORKER_EXIT"
        return observation
    then = monotonic()
    try:
        with (folder / "completion.json").open("rb") as source:
            body = source.read(MAX_MESSAGE_BYTES + 1)
        if not ready and not (folder / "ready").is_file():
            raise ValueError("Worker did not signal readiness")
        if len(body) > MAX_MESSAGE_BYTES or (folder / "completion.tmp").exists():
            raise ValueError("Oversized or duplicate completion")
        completion = parse_completion_payload(body)
        if (
            str(completion.run) != request["run"]
            or str(completion.candidate_id) != request["candidate_id"]
        ):
            raise ValueError("Worker completion identity mismatch")
        observation.completion = completion
    except (OSError, ValidationError, ValueError):
        observation.reason = "WORKER_PROTOCOL_ERROR"
    observation.phases["completion_read"] = monotonic() - then
    return observation
