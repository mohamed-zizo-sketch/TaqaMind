"""Drop an actual TCP exchange on the isolated PostgreSQL loopback connection."""

from contextlib import contextmanager, suppress
from socket import SHUT_RDWR, create_connection, socket
from threading import Event, Thread

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence import DatabaseIntegrityError, OperationsRepository
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    live_hardening_env as live_hardening_env,
)
from tests.core.persistence.test_wp03a_publication_and_authentication import lineage as lineage
from tests.core.persistence.test_wp03a_publication_and_authentication import (
    pytestmark as pytestmark,
)
from tests.core.persistence.test_wp03b_scientific_publication import _lineage_request
from tests.core.persistence.test_wp04_publication_boundaries import _publish


@contextmanager
def _commit_cut_proxy(target_port, *, completed):
    armed = Event()
    cut = Event()
    with socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(10)

        def relay():
            accepted, _ = listener.accept()
            with (
                accepted as client,
                create_connection(("127.0.0.1", target_port), timeout=10) as db,
            ):

                def cut_connection():
                    cut.set()
                    for connection in (client, db):
                        with suppress(OSError):
                            connection.shutdown(SHUT_RDWR)

                def upstream():
                    with client.makefile("rb") as source, suppress(OSError):
                        startup = source.read(4)
                        if not startup:
                            return
                        db.sendall(startup + source.read(int.from_bytes(startup, "big") - 4))
                        forward(source, db, b"Q", b"COMMIT", not completed)

                def forward(source, destination, marker, tag, target_direction):
                    while header := source.read(5):
                        if len(header) != 5:
                            return
                        payload = source.read(int.from_bytes(header[1:], "big") - 4)
                        if (
                            target_direction
                            and armed.is_set()
                            and header[:1] == marker
                            and payload.rstrip(b"\x00;").upper() == tag
                        ):
                            cut_connection()
                            return
                        destination.sendall(header + payload)

                thread = Thread(target=upstream, daemon=True)
                thread.start()
                with db.makefile("rb") as source, suppress(OSError):
                    forward(source, client, b"C", b"COMMIT", completed)
                thread.join(timeout=10)

        proxy = Thread(target=relay, daemon=True)
        proxy.start()
        try:
            yield listener.getsockname()[1], armed, cut
        finally:
            proxy.join(timeout=12)


@pytest.mark.parametrize("completed", [False, True], ids=["before_commit", "commit_reply"])
def test_reconcile_after_real_commit_transport_loss(lineage, completed):
    env, _, attempt, binding, source, expected, rows = _lineage_request(lineage)
    config = env["worker"].config
    assert config.host == "127.0.0.1" and config.database == "taqamind"
    with _commit_cut_proxy(config.port, completed=completed) as (port, armed, cut):
        url = (
            config.to_url()
            .set(port=port)
            .update_query_dict({"sslmode": "disable", "gssencmode": "disable"})
        )
        engine = create_engine(url, hide_parameters=True)
        try:
            with pytest.raises(DBAPIError) as lost, engine.begin() as conn:
                receipt_args, committed = _publish(conn, attempt, binding, source, expected, rows)
                armed.set()
            assert lost.value.connection_invalidated and cut.is_set()
        finally:
            engine.dispose()

    if completed:
        with env["worker"].read_transaction() as conn:
            receipt = OperationsRepository.reconcile_scientific_publication_v2(conn, **receipt_args)
        assert receipt.published_set_sha256 == committed.published_set_sha256
    else:
        with (
            pytest.raises(DatabaseIntegrityError) as missing,
            env["worker"].read_transaction() as conn,
        ):
            OperationsRepository.reconcile_scientific_publication_v2(conn, **receipt_args)
        assert missing.value.sqlstate == "55000"
        with env["worker"].transaction() as conn:
            _, retried = _publish(conn, attempt, binding, source, expected, rows)
        assert retried.published_set_sha256 == committed.published_set_sha256
