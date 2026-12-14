"""Entry points for separately deployed local worker and scanner processes."""

from __future__ import annotations

import argparse
import logging
import os
import signal
from pathlib import Path
from threading import Event

from taqamind.backend.scientific_custody import LocalScientificCustody, LocalScientificScanner
from taqamind.backend.scoped_worker import ScopedScientificWorker
from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole
from taqamind.core.persistence.exceptions import PersistenceError
from taqamind.core.persistence.industrial_repository import LocalIsolatedArtifactStore

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("worker", "scanner"))
    args = parser.parse_args()
    if os.environ.get("TAQAMIND_BACKEND_ENVIRONMENT") != "local_database_verification":
        parser.error("Scientific runtime requires explicit local database verification mode")
    required = ("TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT", "TAQAMIND_BACKEND_LOCAL_SCANNER_SPOOL")
    if any(not os.environ.get(name) for name in required):
        parser.error("Configure deployment-owned local custody and scanner spool directories")
    root, spool = (Path(os.environ[name]) for name in required)
    storage = LocalScientificCustody(LocalIsolatedArtifactStore(root), spool)
    role = DatabaseRole.WORKER if args.service == "worker" else DatabaseRole.SCANNER
    env_file = os.environ.get("TAQAMIND_BACKEND_DATABASE_ENV_FILE")
    stop = Event()
    with Database(DatabaseConfig.from_env(role=role, env_file=env_file)) as database:
        if args.service == "worker":
            scratch = os.environ.get("TAQAMIND_BACKEND_LOCAL_WORKER_SCRATCH")
            if not scratch:
                parser.error("Configure separate local worker scratch storage")
            worker = ScopedScientificWorker(database, storage, Path(scratch))
            operation = worker.execute_once
        else:
            worker = None
            operation = LocalScientificScanner(storage, database).scan_once

        def halt(*_) -> None:
            stop.set()
            if worker is not None:
                worker.close()

        signal.signal(signal.SIGINT, halt)
        signal.signal(signal.SIGTERM, halt)
        while not stop.is_set():
            try:
                if operation():
                    continue
            except PersistenceError:
                logger.warning(
                    "Scientific runtime database unavailable", extra={"service": args.service}
                )
            stop.wait(0.25)


if __name__ == "__main__":
    main()
