"""Use cases and the boundary for accepted DB-WP02 and DB-WP03 interfaces."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from enum import StrEnum
from threading import Event
from typing import Protocol
from uuid import UUID

from taqamind.backend.contracts import (
    JobCommand,
    Login,
    MappingCommand,
    ModelActivationCommand,
    ReviewCommand,
    Session,
)


class Operation(StrEnum):
    SESSION = "session"
    LOGOUT = "logout"
    LIST_ORGANIZATIONS = "list_organizations"
    LIST_FACTORIES = "list_factories"
    LIST_DATASETS = "list_datasets"
    DATASET = "dataset"
    LIST_REVISIONS = "list_revisions"
    READINESS = "dataset_readiness"
    APPROVE_MAPPING = "approve_mapping"
    REVIEW = "review"
    UPLOAD = "upload"
    SCENARIO = "bakery_scenario"
    MONITOR = "factory_monitor"
    PERFORMANCE = "bakery_performance"
    WORKSPACE = "bakery_workspace"
    MODEL = "model"
    ACTIVATE_MODEL = "activate_model"
    SUBMIT_JOB = "submit_job"
    JOB = "job"
    CANCEL_JOB = "cancel_job"
    PREDICTION = "prediction"
    FINANCIAL = "financial"
    OPTIMIZATION = "optimization"
    INTEGRATED = "integrated"


class BackendError(Exception):
    """Expected authority failure whose details stay outside the HTTP response."""

    def __init__(self, status: int) -> None:
        self.status = status


@dataclass(frozen=True, slots=True)
class Access:
    credential: str | None = field(repr=False)
    csrf_token: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Call:
    operation: Operation
    access: Access
    organization_id: UUID | None = None
    factory_id: UUID | None = None
    resource_id: UUID | None = None
    limit: int = 50
    cursor: str | None = field(default=None, repr=False)
    idempotency_key: str | None = field(default=None, repr=False)
    job: JobCommand | None = None
    upload_process: str | None = None
    upload_purpose: str = "training"
    upload_model_id: UUID | None = None
    synthetic_reference: bool = False
    mapping_decision: MappingCommand | None = None
    review: ReviewCommand | None = None
    activation: ModelActivationCommand | None = None
    report_id: UUID | None = None
    scenario: object | None = None
    expected_revision: int = 0
    include_history: bool = False
    request_closed: Event | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    cookie_token: str = field(repr=False)
    session: Session = field(repr=False)


class PersistenceAuthority(Protocol):
    """Execution port, implemented by a composition using accepted PostgreSQL bindings.

    Revalidate the session, operation capability, tenant, factory, and resource scope
    within the accepted transaction protocol. On mutations, bind the CSRF token to the
    session, verify idempotency, apply audit policy and return only after durable commit.
    Map dependency and authority failures to BackendError. Use bounded projections.
    """

    async def login(self, data: Login) -> AuthenticatedSession: ...

    async def execute(self, call: Call) -> object: ...

    async def upload(
        self, call: Call, filename: str, task_id: str, data: AsyncIterator[bytes]
    ) -> object: ...


class BackendService:
    def __init__(
        self, authority: PersistenceAuthority | None = None, *, academic_demo: bool = False
    ) -> None:
        self._authority = authority
        self.academic_demo = academic_demo

    @property
    def authority(self) -> PersistenceAuthority:
        if self._authority is None:
            raise BackendError(503)
        return self._authority

    async def login(self, login: Login) -> AuthenticatedSession:
        return await self.authority.login(login)

    async def execute(self, call: Call) -> object:
        authority = self.authority
        if not self.academic_demo and not call.access.credential:
            raise BackendError(401)
        return await authority.execute(call)

    async def upload(
        self, call: Call, filename: str, task_id: str, chunks: AsyncIterator[bytes]
    ) -> object:
        authority = self.authority
        if not call.access.credential:
            raise BackendError(401)
        return await authority.upload(call, filename, task_id, chunks)
