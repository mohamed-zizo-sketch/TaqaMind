"""Bounded private local custody with a separately run scanner."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import hashlib
import os
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID, uuid4

from pydantic import Field

from taqamind.backend.contracts import Contract, Digest
from taqamind.core.persistence import Database, DatabaseRole
from taqamind.core.persistence.exceptions import DatabaseAuthorizationError, DatabaseIntegrityError
from taqamind.core.persistence.industrial_repository import (
    ArtifactLifecycleRepository,
    LocalIsolatedArtifactStore,
)
from taqamind.core.persistence.models import ArtifactAdmissionHandle
from taqamind.core.persistence.scientific_worker_repository import ScientificInputArtifact

MAX_CUSTODY_BYTES = 16 * 1024 * 1024
MAX_RECEIPT_BYTES = 4096


class ScannerTicket(Contract):
    artifact_id: UUID
    storage_bucket: str
    storage_key: str
    storage_generation: int = Field(gt=0)
    content_sha256: Digest
    byte_size: int = Field(ge=1, le=MAX_CUSTODY_BYTES)

    @property
    def locator(self) -> dict:
        return self.model_dump(include={"storage_bucket", "storage_key", "storage_generation"})


def read_bounded(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a private regular file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("Invalid private file size")
    return data


class LocalScientificCustody:
    """Use only inside an explicitly configured synthetic integration environment."""

    def __init__(self, store: LocalIsolatedArtifactStore, spool: Path) -> None:
        self.store = store
        self.spool = spool.resolve()
        if self.spool.is_relative_to(store.root_dir) or store.root_dir.is_relative_to(self.spool):
            raise ValueError("Keep the scanner spool outside artifact storage")
        self.spool.mkdir(mode=0o700, parents=True, exist_ok=True)

    def read_input(self, artifact: ScientificInputArtifact) -> bytes:
        path = self.store.resolve_generation_path(
            storage_bucket=artifact.storage_bucket,
            storage_key=artifact.storage_key,
            storage_generation=artifact.storage_generation,
        )
        if not 0 < artifact.byte_size <= MAX_CUSTODY_BYTES:
            raise ValueError("Invalid declared artifact size")
        content = read_bounded(path, artifact.byte_size)
        if (len(content), hashlib.sha256(content).hexdigest()) != (
            artifact.byte_size,
            artifact.content_sha256,
        ):
            raise ValueError("Immutable input failed custody verification")
        return content

    def stage(self, handle: ArtifactAdmissionHandle, content: bytes) -> Path:
        ticket = ScannerTicket(
            artifact_id=handle.artifact_id,
            storage_bucket=handle.storage_bucket,
            storage_key=handle.storage_key,
            storage_generation=handle.storage_generation,
            content_sha256=hashlib.sha256(content).hexdigest(),
            byte_size=len(content),
        )
        self.store.write_staged_blob(content=content, **ticket.locator)
        identifier = uuid4().hex
        temporary = self.spool / f"{identifier}.staging"
        request = self.spool / f"{identifier}.request"
        temporary.write_text(ticket.model_dump_json(), encoding="utf-8")
        os.replace(temporary, request)
        return request.with_suffix(".receipt")

    def ensure_scanned(
        self, handle: ArtifactAdmissionHandle, content: bytes, checkpoint: Callable[[], None]
    ) -> bool:
        locator = handle.model_dump(include={"storage_bucket", "storage_key", "storage_generation"})
        if handle.lifecycle_state == "admitted":
            path = self.store.resolve_generation_path(**locator)
            return read_bounded(path, len(content)) == content
        receipt = self.stage(handle, content)
        return self.await_scan(receipt, checkpoint)

    def await_scan(self, receipt: Path, checkpoint: Callable[[], None]) -> bool:
        limit = monotonic() + 30
        while not receipt.exists():
            checkpoint()
            if monotonic() >= limit:
                raise TimeoutError("No local scanner receipt within the allowed interval")
            sleep(0.1)
        return read_bounded(receipt, MAX_RECEIPT_BYTES) == b"admitted"


class LocalScientificScanner:
    """The scanner gets a SCANNER database connection independently of the worker."""

    def __init__(self, custody: LocalScientificCustody, database: Database) -> None:
        if (database.config.role, database.config.username, database.config.host) != (
            DatabaseRole.SCANNER,
            "taqamind_scanner",
            "127.0.0.1",
        ):
            raise ValueError("Expected a local independent scanner role")
        self.custody = custody
        self.database = database

    def scan_once(self) -> bool:
        for request in sorted(self.custody.spool.glob("*.request")):
            claimed = request.with_suffix(".scanning")
            try:
                request.rename(claimed)
            except FileNotFoundError:
                continue
            allowed = False
            try:
                ticket = ScannerTicket.model_validate_json(read_bounded(claimed, MAX_RECEIPT_BYTES))
                allowed = self._verify(ticket)
            except (OSError, ValueError, DatabaseAuthorizationError, DatabaseIntegrityError):
                pass
            temporary = request.with_suffix(".response")
            temporary.write_bytes(b"admitted" if allowed else b"rejected")
            os.replace(temporary, request.with_suffix(".receipt"))
            claimed.unlink(missing_ok=True)
            return True
        return False

    def _verify(self, ticket: ScannerTicket) -> bool:
        store = self.custody.store
        target = store.resolve_generation_path(**ticket.locator)
        # The local scanner is an integrity scanner with a synthetic malware canary.
        # A deployment must supply its own inspected scanner and controlled storage.
        raw=read_bounded(target,ticket.byte_size)
        if bp.lab():
            from taqamind.backend.customer_intake import CustomerIntake
            from taqamind.backend.services import BackendError
            if hashlib.sha256(raw).hexdigest()!=ticket.content_sha256:
                return False
            try:
                CustomerIntake.check_bytes(raw)
            except BackendError:
                return False
        if len(raw) != ticket.byte_size:
            return False
        result = store.verify_and_scan_blob(
            **ticket.locator,
            quarantine_if_contains=b"TAQAMIND_SYNTHETIC_MALWARE_CANARY",
        )
        with self.database.transaction() as conn:
            state = ArtifactLifecycleRepository.finalize_admission(
                conn, artifact_id=ticket.artifact_id, **ticket.locator, **asdict(result)
            )
        return (
            (result.verified_sha256, result.verified_byte_size)
            == (ticket.content_sha256, ticket.byte_size)
            and state["scan_status"] == "clean"
            and state["lifecycle_state"] == "admitted"
        )
