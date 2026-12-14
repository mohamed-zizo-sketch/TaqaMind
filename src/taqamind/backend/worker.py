"""Single-lease execution shared by separately started worker processes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class JobLease:
    job_id: UUID
    worker_id: str
    fence: str = field(repr=False)
    deadline: datetime
    operation: str
    input_reference: UUID


@dataclass(frozen=True, slots=True)
class VerifiedStagedResult:
    """An opaque trusted staged-output reference to be verified by the publisher."""

    reference: UUID


class LeaseLost(Exception):
    """A stale or cancelled worker must hand publication authority back to the database."""


class LeaseCheckUnavailable(Exception):
    """The authority could not confirm the current lease."""


class ScientificExecutionFailed(Exception):
    """A confirmed engine failure after the supervisor has reaped its child."""


class ScientificJobSupervisor(Protocol):
    """Run a disposable scientific subprocess and confirm it has stopped before returning.

    The parent enforces the monotonic deadline and resource limits independently of the
    child. During polling, a bounded parent-side checkpoint may revoke execution.
    Stop and reap the process tree before propagating cancellation or lease errors.
    Accept only a verified, bounded staged reference from the child.
    """

    def __call__(
        self,
        lease: JobLease,
        *,
        deadline: float,
        checkpoint: Callable[[], None],
    ) -> VerifiedStagedResult: ...


class DurableWorkerAuthority(Protocol):
    """Bind to accepted PostgreSQL jobs and their existing recovery/publication protocol."""

    def claim(self, worker_id: str) -> JobLease | None: ...

    def verify_or_renew(self, lease: JobLease) -> bool: ...

    def publish(self, lease: JobLease, staged: VerifiedStagedResult) -> bool:
        """Verify the current fence and publish atomically, including the terminal job state."""

    def fail(self, lease: JobLease, failure_code: str) -> bool:
        """Fail the job only if the same fence remains eligible to transition it."""


def execute_next(
    authority: DurableWorkerAuthority, worker_id: str, supervise: ScientificJobSupervisor
) -> bool:
    """Handle one claimed lease using the trusted process supervisor and database authority."""
    lease = authority.claim(worker_id)
    if lease is None:
        return False

    deadline = monotonic() + (lease.deadline - datetime.now(UTC)).total_seconds()

    def checkpoint() -> None:
        if monotonic() >= deadline:
            raise LeaseLost
        try:
            valid = authority.verify_or_renew(lease)
        except Exception as exc:
            raise LeaseCheckUnavailable from exc
        if not valid:
            raise LeaseLost

    try:
        checkpoint()
        try:
            result = supervise(lease, deadline=deadline, checkpoint=checkpoint)
        except ScientificExecutionFailed:
            checkpoint()
            authority.fail(lease, "SCIENTIFIC_EXECUTION_FAILED")
        else:
            checkpoint()
            # A rejected fence completes this local attempt without a state overwrite.
            # Ambiguous transport errors escape for authoritative reconciliation.
            authority.publish(lease, result)
    except LeaseLost:
        pass
    return True
