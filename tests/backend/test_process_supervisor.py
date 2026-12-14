import sys
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import uuid4

import pytest

from taqamind.backend.process_supervisor import ProcessJobSupervisor
from taqamind.backend.worker import JobLease, LeaseLost, ScientificExecutionFailed


def lease():
    return JobLease(
        uuid4(), "worker", "lease", datetime.now(UTC) + timedelta(seconds=5), "prediction", uuid4()
    )


def supervisor(tmp_path, script):
    return ProcessJobSupervisor(
        lambda _lease, _directory: [sys.executable, "-c", script],
        scratch_root=tmp_path,
        max_rss_bytes=150 * 1024 * 1024,
        checkpoint_interval=0.1,
    )


def test_real_child_returns_only_staged_reference_and_no_database_credentials(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DB_WORKER_PASSWORD", "synthetic-secret-evidence")
    reference = uuid4()
    script = (
        "import json,os; from pathlib import Path; "
        "assert 'DB_WORKER_PASSWORD' not in os.environ; "
        f"Path('staged-reference.json').write_text(json.dumps({{'reference':'{reference}'}}))"
    )
    assert (
        supervisor(tmp_path, script)(
            lease(), deadline=monotonic() + 4, checkpoint=lambda: None
        ).reference
        == reference
    )


def test_hard_timeout_kills_child_that_never_checks_in(tmp_path):
    started = monotonic()
    with pytest.raises(LeaseLost):
        supervisor(tmp_path, "import time; time.sleep(60)")(
            lease(),
            deadline=started + 0.5,
            checkpoint=lambda: None,
        )
    assert monotonic() - started < 5
    assert not list(tmp_path.iterdir())


def test_parent_lease_loss_stops_active_child(tmp_path):
    def cancelled():
        raise LeaseLost

    with pytest.raises(LeaseLost):
        supervisor(tmp_path, "import time; time.sleep(60)")(
            lease(),
            deadline=monotonic() + 4,
            checkpoint=cancelled,
        )
    assert not list(tmp_path.iterdir())


def test_untrusted_child_output_has_no_publication_reference(tmp_path):
    bad = "from pathlib import Path; Path('staged-reference.json').write_text('x'*2048)"
    with pytest.raises(ScientificExecutionFailed, match="invalid staged"):
        supervisor(tmp_path, bad)(lease(), deadline=monotonic() + 4, checkpoint=lambda: None)


def test_worker_failure_memory_and_tree_cleanup(tmp_path):
    import os
    import time

    import psutil

    pid_file = tmp_path / "pid"
    script = (
        "import subprocess,sys,time; from pathlib import Path; "
        "p=subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"Path({str(pid_file)!r}).write_text(str(p.pid)); "
        "time.sleep(.1); raise SystemExit(3)"
    )
    with pytest.raises(ScientificExecutionFailed, match="exited unsuccessfully"):
        supervisor(tmp_path, script)(lease(), deadline=monotonic() + 6, checkpoint=lambda: None)
    pid = int(pid_file.read_text())
    end = monotonic() + 3
    while psutil.pid_exists(pid) and monotonic() < end:
        if os.name != "nt":
            try:
                if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.NoSuchProcess:
                break
        time.sleep(0.04)
    else:
        assert not psutil.pid_exists(pid)
    assert list(tmp_path.iterdir()) == [pid_file]

    bounded = ProcessJobSupervisor(
        lambda _lease, _directory: [
            sys.executable,
            "-c",
            "import time; allocation=bytearray(96*1024**2); time.sleep(20)",
        ],
        scratch_root=tmp_path,
        max_rss_bytes=64 * 1024**2,
    )
    with pytest.raises(ScientificExecutionFailed, match="memory bound"):
        bounded(lease(), deadline=monotonic() + 6, checkpoint=lambda: None)


def test_graceful_shutdown_rejects_additional_local_compute(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from taqamind.backend.worker import LeaseCheckUnavailable

    started = Event()
    runner = supervisor(tmp_path, "import time; time.sleep(20)")
    with ThreadPoolExecutor(max_workers=1) as execution:
        active = execution.submit(runner, lease(), deadline=monotonic() + 6, checkpoint=started.set)
        assert started.wait(3)
        with pytest.raises(LeaseCheckUnavailable, match="busy"):
            runner(lease(), deadline=monotonic() + 3, checkpoint=lambda: None)
        runner.close()
        with pytest.raises(LeaseLost):
            active.result(timeout=5)
    assert not list(tmp_path.iterdir())
    with pytest.raises(LeaseLost):
        runner(lease(), deadline=monotonic() + 3, checkpoint=lambda: None)
