from datetime import UTC, datetime, timedelta
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest

from taqamind.backend.worker import (
    DurableWorkerAuthority,
    JobLease,
    LeaseCheckUnavailable,
    ScientificExecutionFailed,
    VerifiedStagedResult,
    execute_next,
)


@pytest.fixture
def worker_io():
    authority = Mock(spec=DurableWorkerAuthority)
    lease = JobLease(
        uuid4(), "worker", "fence", datetime.now(UTC) + timedelta(seconds=30), "prediction", uuid4()
    )
    authority.claim.return_value = lease
    authority.verify_or_renew.return_value = True
    staged = VerifiedStagedResult(uuid4())
    supervisor = Mock(return_value=staged)
    return authority, lease, supervisor, staged


def test_empty_claim_stops_before_supervision(worker_io):
    authority, _, supervisor, _ = worker_io
    authority.claim.return_value = None
    assert not execute_next(authority, "worker", supervisor)
    supervisor.assert_not_called()


def test_expired_lease_never_starts_supervision(worker_io):
    authority, lease, supervisor, _ = worker_io
    authority.claim.return_value = JobLease(
        lease.job_id,
        lease.worker_id,
        lease.fence,
        datetime.now(UTC) - timedelta(seconds=1),
        lease.operation,
        lease.input_reference,
    )
    assert execute_next(authority, "worker", supervisor)
    supervisor.assert_not_called()
    authority.verify_or_renew.assert_not_called()
    authority.publish.assert_not_called()
    authority.fail.assert_not_called()


@pytest.mark.parametrize("loss_at", ["before_execution", "during_execution", "before_publication"])
def test_lease_loss_stops_publication(worker_io, loss_at):
    authority, lease, supervisor, staged = worker_io

    def run(claimed, *, deadline, checkpoint):
        assert claimed == lease
        assert 0 < deadline - monotonic() <= 30
        if loss_at == "during_execution":
            checkpoint()
        return staged

    supervisor.side_effect = run
    authority.verify_or_renew.side_effect = (
        [False] if loss_at == "before_execution" else [True, False]
    )
    assert execute_next(authority, "worker", supervisor)
    assert supervisor.called == (loss_at != "before_execution")
    authority.publish.assert_not_called()
    authority.fail.assert_not_called()


def test_unavailable_lease_check_is_not_reported_as_engine_failure(worker_io):
    authority, _, supervisor, _ = worker_io
    authority.verify_or_renew.side_effect = ConnectionError()
    with pytest.raises(LeaseCheckUnavailable):
        execute_next(authority, "worker", supervisor)
    supervisor.assert_not_called()
    authority.fail.assert_not_called()
    authority.publish.assert_not_called()


def test_rejected_publication_does_not_retry_or_overwrite_state(worker_io):
    authority, lease, supervisor, staged = worker_io
    authority.publish.return_value = False
    assert execute_next(authority, "worker", supervisor)
    authority.publish.assert_called_once_with(lease, staged)
    authority.fail.assert_not_called()


def test_ambiguous_publication_escapes_for_authoritative_reconciliation(worker_io):
    authority, lease, supervisor, staged = worker_io
    authority.publish.side_effect = TimeoutError("outcome unavailable")
    with pytest.raises(TimeoutError):
        execute_next(authority, "worker", supervisor)
    authority.publish.assert_called_once_with(lease, staged)
    authority.fail.assert_not_called()


def test_only_confirmed_engine_failure_requests_failed_transition(worker_io):
    authority, lease, supervisor, _ = worker_io
    supervisor.side_effect = ScientificExecutionFailed()
    assert execute_next(authority, "worker", supervisor)
    authority.fail.assert_called_once_with(lease, "SCIENTIFIC_EXECUTION_FAILED")
    authority.publish.assert_not_called()

    authority.fail.reset_mock()
    supervisor.side_effect = TimeoutError("unverified cleanup")
    with pytest.raises(TimeoutError):
        execute_next(authority, "worker", supervisor)
    authority.fail.assert_not_called()
