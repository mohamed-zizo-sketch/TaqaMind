"""Live tests for scientific completion and read-only reconciliation."""

from time import sleep
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence import (
    DatabaseAuthorizationError,
    DatabaseIntegrityError,
    OperationsRepository,
)
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    live_hardening_env as live_hardening_env,
)
from tests.core.persistence.test_wp03a_publication_and_authentication import lineage as lineage
from tests.core.persistence.test_wp03a_publication_and_authentication import (
    pytestmark as pytestmark,
)
from tests.core.persistence.test_wp03b_scientific_publication import _lineage_request


def _publish(conn, attempt, binding, source, expected, rows):
    handle = OperationsRepository.begin_scientific_publication_v2(
        conn, **binding, expected=expected
    )
    OperationsRepository.publish_lineage_batch_v2(conn, **attempt, **source, rows=rows)
    committed = OperationsRepository.commit_job_finalization(conn, **attempt)
    return {**binding, "manifest_sha256": handle.manifest_sha256}, committed


def test_read_only_reconciliation_ignores_quota_lock_and_revalidates_scope(lineage):
    env, _, attempt, binding, source, expected, rows = _lineage_request(lineage)
    with env["worker"].transaction() as conn:
        receipt_args, committed = _publish(conn, attempt, binding, source, expected, rows)
    with env["migrator"].transaction() as contender:
        contender.exec_driver_sql("SET LOCAL ROLE taqamind_job_broker")
        contender.execute(
            text(
                "SELECT 1 FROM operations.tenant_resource_quotas "
                "WHERE organization_id=:org FOR UPDATE"
            ),
            {"org": binding["organization_id"]},
        )
        with env["worker"].read_transaction() as conn:
            conn.exec_driver_sql("SET LOCAL lock_timeout = '100ms'")
            assert (
                conn.exec_driver_sql("SELECT pg_current_xact_id_if_assigned()").scalar_one() is None
            )
            replay = OperationsRepository.reconcile_scientific_publication_v2(conn, **receipt_args)
            assert (
                conn.exec_driver_sql("SELECT pg_current_xact_id_if_assigned()").scalar_one() is None
            )
    assert replay.published_set_sha256 == committed.published_set_sha256
    with pytest.raises(DatabaseAuthorizationError), env["worker"].read_transaction() as conn:
        OperationsRepository.reconcile_scientific_publication_v2(
            conn, **{**receipt_args, "factory_id": uuid4()}
        )
    with pytest.raises(DatabaseIntegrityError) as error, env["worker"].read_transaction() as conn:
        OperationsRepository.reconcile_scientific_publication_v2(
            conn, **{**receipt_args, "manifest_sha256": "f" * 64}
        )
    assert error.value.sqlstate == "23505"


@pytest.mark.parametrize("lineage", [(3600, 5)], indirect=True, ids=["lease"])
def test_completion_keeps_account_active_until_outer_commit(lineage):
    env, _, attempt, binding, source, expected, rows = _lineage_request(lineage)
    with env["worker"].transaction() as worker:
        actor = OperationsRepository.get_job_request_binding(worker, **attempt).requested_by_user_id
        receipt_args, committed = _publish(worker, attempt, binding, source, expected, rows)
        with env["auth"].engine.begin() as profile:
            profile.exec_driver_sql("SET LOCAL lock_timeout = '100ms'")
            profile.execute(
                text(
                    "UPDATE identity.users SET display_name='Synthetic profile' WHERE user_id=:id"
                ),
                {"id": actor},
            )
        with pytest.raises(DBAPIError) as conflict, env["auth"].engine.begin() as auth:
            auth.exec_driver_sql("SET LOCAL lock_timeout = '100ms'")
            auth.execute(
                text("UPDATE identity.users SET account_status='disabled' WHERE user_id=:actor"),
                {"actor": actor},
            )
        assert conflict.value.orig.sqlstate == "55P03"
        sleep(5.05)
    with env["worker"].read_transaction() as conn:
        replay = OperationsRepository.reconcile_scientific_publication_v2(conn, **receipt_args)
        assert replay.published_set_sha256 == committed.published_set_sha256
    with env["auth"].transaction() as auth:
        auth.execute(
            text("UPDATE identity.users SET account_status='disabled' WHERE user_id=:actor"),
            {"actor": actor},
        )
    with pytest.raises(DatabaseAuthorizationError), env["worker"].read_transaction() as conn:
        OperationsRepository.reconcile_scientific_publication_v2(conn, **receipt_args)


def test_reconciliation_cannot_see_provisional_completion(lineage):
    env, _, attempt, binding, source, expected, rows = _lineage_request(lineage)
    with env["worker"].engine.connect() as writer:
        pending = writer.begin()
        receipt_args, _ = _publish(writer, attempt, binding, source, expected, rows)
        with pytest.raises(DatabaseIntegrityError) as pending_receipt:
            with env["worker"].read_transaction() as reader:
                OperationsRepository.reconcile_scientific_publication_v2(reader, **receipt_args)
        assert pending_receipt.value.sqlstate == "55000"
        pending.rollback()
    with pytest.raises(DatabaseIntegrityError) as rolled_back:
        with env["worker"].read_transaction() as reader:
            OperationsRepository.reconcile_scientific_publication_v2(reader, **receipt_args)
    assert rolled_back.value.sqlstate == "55000"
