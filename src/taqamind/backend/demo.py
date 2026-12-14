"""Explicit loopback-only, read-only host for the synthetic demonstration."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from taqamind.backend.app import create_app
from taqamind.backend.contracts import Login, Page
from taqamind.backend.demo_science import DemoSnapshot, execute_demo
from taqamind.backend.services import BackendError, BackendService, Call, Operation
from taqamind.backend.settings import BackendSettings


class DemoReadAdapter:
    def __init__(self, snapshot: DemoSnapshot) -> None:
        self.snapshot = snapshot

    async def login(self, data: Login) -> None:
        raise BackendError(503)

    async def upload(
        self, call: Call, filename: str, task_id: str, data: AsyncIterator[bytes]
    ) -> None:
        raise BackendError(503)

    async def execute(self, call: Call) -> object:
        snapshot = self.snapshot
        if call.operation in {
            Operation.SESSION,
            Operation.JOB,
            Operation.CANCEL_JOB,
            Operation.SUBMIT_JOB,
            Operation.LOGOUT,
        }:
            raise BackendError(503)
        if call.cursor is not None and call.operation != Operation.PREDICTION:
            raise BackendError(422)
        if call.operation == Operation.LIST_ORGANIZATIONS:
            return Page(items=(snapshot.organization,), next_cursor=None)
        if call.organization_id != snapshot.organization.organization_id:
            raise BackendError(404)
        if call.operation == Operation.LIST_FACTORIES:
            return Page(items=(snapshot.factory,), next_cursor=None)
        if call.factory_id != snapshot.factory.factory_id:
            raise BackendError(404)
        if call.operation == Operation.LIST_DATASETS:
            return Page(items=(snapshot.dataset,), next_cursor=None)

        records = {
            Operation.DATASET: (snapshot.dataset.dataset_id, snapshot.dataset),
            Operation.LIST_REVISIONS: (
                snapshot.dataset.dataset_id,
                Page(items=(snapshot.revision,), next_cursor=None),
            ),
            Operation.READINESS: (snapshot.revision.revision_id, snapshot.readiness),
            Operation.MODEL: (snapshot.model.model_id, snapshot.model),
            Operation.PREDICTION: (snapshot.prediction.prediction_id, snapshot.prediction),
            Operation.FINANCIAL: (snapshot.prediction.prediction_id, snapshot.financial),
            Operation.OPTIMIZATION: (snapshot.optimization.result_id, snapshot.optimization),
            Operation.INTEGRATED: (snapshot.integrated.result_id, snapshot.integrated),
        }
        if call.operation not in records:
            raise BackendError(503)
        key, record = records[call.operation]
        if call.resource_id != key:
            raise BackendError(404)
        if call.operation == Operation.PREDICTION:
            rows = snapshot.prediction.rows
            positions = {str(row.observation_id): index for index, row in enumerate(rows)}
            if call.cursor is not None and call.cursor not in positions:
                raise BackendError(422)
            offset = positions[call.cursor] + 1 if call.cursor is not None else 0
            page = rows[offset : offset + call.limit]
            cursor = str(page[-1].observation_id) if offset + len(page) < len(rows) else None
            return snapshot.prediction.model_copy(update={"rows": page, "next_cursor": cursor})
        return record


def require_demo_environment() -> None:
    if os.environ.get("TAQAMIND_BACKEND_ENVIRONMENT") != "local_academic_demo":
        raise SystemExit("Set TAQAMIND_BACKEND_ENVIRONMENT=local_academic_demo explicitly.")


def build_demo_app(snapshot: DemoSnapshot):
    require_demo_environment()

    async def ready() -> bool:
        return True

    @asynccontextmanager
    async def readiness():
        yield ready

    return create_app(
        BackendSettings(),
        readiness_provider=readiness,
        backend_service=BackendService(DemoReadAdapter(snapshot), academic_demo=True),
    )


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--snapshot", action="store_true", help="Execute engines and output JSON")
    options = args.parse_args()
    require_demo_environment()
    if options.snapshot:
        with TemporaryDirectory(prefix="tq-") as work:
            print(execute_demo(Path(work)).model_dump_json())
        return

    execution = subprocess.run(
        [sys.executable, "-m", "taqamind.backend.demo", "--snapshot"],
        check=True,
        stdout=subprocess.PIPE,
        timeout=180,
    )
    snapshot = DemoSnapshot.model_validate_json(execution.stdout)
    references = {
        "prediction_id": str(snapshot.prediction.prediction_id),
        "optimization_result_id": str(snapshot.optimization.result_id),
        "integrated_result_id": str(snapshot.integrated.result_id),
    }
    print(f"Academic demo result references: {json.dumps(references)}", flush=True)
    uvicorn.run(build_demo_app(snapshot), host="127.0.0.1", port=8001, proxy_headers=False)


if __name__ == "__main__":
    main()
