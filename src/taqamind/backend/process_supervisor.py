"""Bounded subprocess execution for trusted Backend scientific workloads."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Timer
from time import monotonic, sleep
from uuid import UUID

import psutil

from taqamind.backend.process_tree import ProcessTree
from taqamind.backend.worker import (
    JobLease,
    LeaseCheckUnavailable,
    LeaseLost,
    ScientificExecutionFailed,
    VerifiedStagedResult,
)

# Child inputs are explicit staged files. Database credentials stay in the parent.
PASSTHROUGH = ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "LANG", "LC_ALL")
STAGED_REFERENCE_LIMIT = 512

type CommandBuilder = Callable[[JobLease, Path], Sequence[str]]


class ProcessJobSupervisor:
    """Enforce the deadline independently of the parent's lease checkpoint."""

    def __init__(
        self,
        command: CommandBuilder,
        *,
        scratch_root: Path,
        max_rss_bytes: int,
        checkpoint_interval: float = 3.0,
        poll_seconds: float = 0.05,
        consume: Callable[[Path, VerifiedStagedResult], None] | None = None,
    ) -> None:
        if max_rss_bytes <= 0 or checkpoint_interval <= 0 or poll_seconds <= 0:
            raise ValueError("Supervisor resource and polling bounds must be positive")
        self._command = command
        self._scratch_root = scratch_root
        self._max_rss_bytes = max_rss_bytes
        self._checkpoint_interval = checkpoint_interval
        self._poll_seconds = poll_seconds
        self._consume = consume
        self._active = BoundedSemaphore(1)
        self._shutdown = Event()

    def close(self) -> None:
        """Stop admitting local compute and request cancellation of an active child."""
        self._shutdown.set()

    def __call__(
        self, lease: JobLease, *, deadline: float, checkpoint: Callable[[], None]
    ) -> VerifiedStagedResult:
        self._require_active_lease(deadline)
        if not self._active.acquire(blocking=False):
            raise LeaseCheckUnavailable("Scientific supervisor is busy")
        try:
            root = self._scratch_root.resolve()
            temporary = TemporaryDirectory(prefix="scientific-", dir=root)
            directory = Path(temporary.name)
            try:
                command = self._command(lease, directory)
                self._require_active_lease(deadline)
                result = self._execute(command, directory, deadline, checkpoint)
                if self._consume is not None:
                    self._consume(directory, result)
                return result
            finally:
                if directory.resolve().parent != root:
                    raise RuntimeError("Scientific scratch directory could not be verified")
                self._cleanup_scratch(temporary)
        finally:
            self._active.release()

    @staticmethod
    def _cleanup_scratch(temporary: TemporaryDirectory) -> None:
        remaining = monotonic() + 2
        while True:
            try:
                temporary.cleanup()
                return
            except PermissionError as exc:
                # Windows can briefly retain a directory handle after all job processes exit.
                if getattr(exc, "winerror", None) not in {5, 32} or monotonic() >= remaining:
                    raise
                sleep(0.05)

    def _require_active_lease(self, deadline: float) -> None:
        if self._shutdown.is_set() or monotonic() >= deadline:
            raise LeaseLost

    def _execute(
        self,
        command: Sequence[str],
        directory: Path,
        deadline: float,
        checkpoint: Callable[[], None],
    ) -> VerifiedStagedResult:
        environment = {key: os.environ[key] for key in PASSTHROUGH if key in os.environ}
        environment.update(
            PYTHONDONTWRITEBYTECODE="1",
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
        )
        tracked: dict[int, psutil.Process] = {}
        expired = Event()
        with ProcessTree.start(command, directory, environment) as tree:

            def expire() -> None:
                expired.set()
                tree.terminate()

            timer = Timer(max(0.0, deadline - monotonic()), expire)
            timer.daemon = True
            timer.start()
            process = tree.process
            try:
                self._poll(process, tracked, deadline, checkpoint)
                self._require_active_lease(deadline)
                if expired.is_set():
                    raise LeaseLost
                if process.returncode != 0:
                    raise ScientificExecutionFailed("Scientific child exited unsuccessfully")
            finally:
                timer.cancel()
                timer.join()
        self._require_active_lease(deadline)
        return self._read_result(directory)

    def _poll(
        self,
        process: subprocess.Popen,
        tracked: dict[int, psutil.Process],
        deadline: float,
        checkpoint: Callable[[], None],
    ) -> None:
        next_checkpoint = monotonic() + self._checkpoint_interval
        while process.poll() is None:
            now = monotonic()
            self._require_active_lease(deadline)
            if now >= next_checkpoint:
                checkpoint()
                next_checkpoint = monotonic() + self._checkpoint_interval
            try:
                root = psutil.Process(process.pid)
                tracked.update((child.pid, child) for child in root.children(recursive=True))
                active = [child for child in tracked.values() if child.is_running()]
                rss = root.memory_info().rss + sum(self._rss(child) for child in active)
                if rss > self._max_rss_bytes:
                    raise ScientificExecutionFailed("Scientific child exceeded its memory bound")
            except psutil.NoSuchProcess:
                if process.poll() is None and monotonic() < deadline:
                    continue
            try:
                process.wait(timeout=min(self._poll_seconds, max(0.0, deadline - monotonic())))
            except subprocess.TimeoutExpired:
                continue

    @staticmethod
    def _rss(process: psutil.Process) -> int:
        try:
            return process.memory_info().rss
        except psutil.NoSuchProcess:
            return 0

    @staticmethod
    def _read_result(directory: Path) -> VerifiedStagedResult:
        try:
            result_path = directory / "staged-reference.json"
            if result_path.is_symlink() or not result_path.is_file():
                raise ValueError
            with result_path.open("rb") as stream:
                raw = stream.read(STAGED_REFERENCE_LIMIT + 1)
            if len(raw) > STAGED_REFERENCE_LIMIT:
                raise ValueError
            result = json.loads(raw)
            if not isinstance(result, dict) or result.keys() != {"reference"}:
                raise ValueError
            return VerifiedStagedResult(UUID(result["reference"]))
        except (OSError, ValueError, AttributeError, TypeError):
            raise ScientificExecutionFailed(
                "Scientific child returned an invalid staged reference"
            ) from None
