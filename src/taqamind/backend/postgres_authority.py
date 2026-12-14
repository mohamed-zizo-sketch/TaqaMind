"""Least-privilege PostgreSQL adapter for the Backend application port."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import wraps
from threading import Event
from time import monotonic
from uuid import UUID

from anyio import CapacityLimiter, WouldBlock
from sqlalchemy import text
from sqlalchemy.engine import Connection
from starlette.concurrency import run_in_threadpool

from taqamind.backend import bakery_profile as bp
from taqamind.backend import (
    postgres_activation,
    postgres_cei,
    postgres_finance,
    postgres_jobs,
    postgres_prediction,
    postgres_reads,
    postgres_science_reads,
    postgres_training,
    postgres_upload,
)
from taqamind.backend.cei_execution import SyntheticPlanningAuthority
from taqamind.backend.contracts import Factory, Login, Organization, Page, Session
from taqamind.backend.financial_execution import SyntheticEconomicAuthority
from taqamind.backend.postgres_decisions import approve_mapping, review_integrated_result
from taqamind.backend.services import AuthenticatedSession, BackendError, Call, Operation
from taqamind.backend.worker import LeaseLost, ScientificExecutionFailed
from taqamind.core.persistence import Database, DatabaseRole
from taqamind.core.persistence.auth_repository import AuthPersistenceRepository
from taqamind.core.persistence.exceptions import (
    DatabaseAuthorizationError,
    DatabaseIntegrityError,
    PersistenceError,
)
from taqamind.core.persistence.industrial_repository import ArtifactLifecycleRepository
from taqamind.core.persistence.models import SessionContextClaims
from taqamind.core.persistence.tenancy_repository import SessionContextBinder, TenancyRepository

WRITE_OPERATIONS = frozenset(
    {
        Operation.SUBMIT_JOB,
        Operation.ACTIVATE_MODEL,
        Operation.CANCEL_JOB,
        Operation.UPLOAD,
        Operation.APPROVE_MAPPING,
        Operation.REVIEW,
    }
)


def translate_errors[**P, T](function: Callable[P, T]) -> Callable[P, T]:
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return function(*args, **kwargs)
        except DatabaseAuthorizationError:
            raise BackendError(404) from None
        except DatabaseIntegrityError as exc:
            status = {
                "22023": 422,
                "22P02": 422,
                "23505": 409,
                "23514": 409,
                "55000": 409,
                "53400": 429,
            }.get(exc.sqlstate, 503)
            raise BackendError(status) from None
        except PersistenceError:
            raise BackendError(503) from None

    return wrapped


@dataclass(frozen=True, slots=True)
class VerifiedAccess:
    conn: Connection
    claims: SessionContextClaims

    def require_factory(self, call: Call, capability: str) -> UUID:
        factory = call.factory_id
        if factory is None:
            raise BackendError(404)
        allowed = self.conn.execute(
            text("""
                SELECT 1 FROM identity.factories
                WHERE organization_id = :oid AND factory_id = :fid
                  AND identity.has_factory_capability(organization_id, factory_id, :cap)
            """),
            {"oid": self.claims.active_organization_id, "fid": factory, "cap": capability},
        ).scalar_one_or_none()
        if allowed is None:
            raise BackendError(404)
        return factory


class PostgresAuthority:
    """Verify tenant context before using the frozen API and authentication roles."""

    def __init__(
        self,
        api: Database,
        auth: Database,
        *,
        request_key: bytes,
        login_concurrency: int = 2,
        job_references: postgres_jobs.JobReference | None = None,
        intake: postgres_upload.LocalArtifactIntake | None = None,
        scoped_science: bool = False,
        training: postgres_training.LocalTrainingPreparation | None = None,
        economics: SyntheticEconomicAuthority | None = None,
        planning: SyntheticPlanningAuthority | None = None,
    ) -> None:
        if len(request_key) < 32:
            raise ValueError("A Backend request key of at least 32 bytes is required")
        if (api.config.role, api.config.username) != (DatabaseRole.APPLICATION, "taqamind_api") or (
            auth.config.role,
            auth.config.username,
        ) != (DatabaseRole.AUTH, "taqamind_auth"):
            raise ValueError("The approved API and authentication login roles are required")
        if (api.config.host, api.config.port, api.config.database) != (
            auth.config.host,
            auth.config.port,
            auth.config.database,
        ):
            raise ValueError("Both Backend roles must target the same database endpoint")
        if intake is not None and (
            intake.scanner.config.host,
            intake.scanner.config.port,
            intake.scanner.config.database,
        ) != (api.config.host, api.config.port, api.config.database):
            raise ValueError("The local scanner and API must target the same database endpoint")
        self.api = api
        self.auth = auth
        self.auth_repo = AuthPersistenceRepository()
        self._key = request_key
        self.job_references = job_references or postgres_jobs.JobReference(request_key)
        self._password_slots = CapacityLimiter(login_concurrency)
        self._upload_slots = CapacityLimiter(2)
        self.intake = intake
        if scoped_science and intake is None:
            raise ValueError("Scoped synthetic execution requires local custody")
        self.scoped_science = scoped_science
        self.training = training
        if economics is not None and (not scoped_science or training is None):
            raise ValueError("Synthetic economics require the isolated prediction profile")
        self.economics = economics
        if planning is not None and (
            economics is None or planning.factory_id != economics.factory_id
        ):
            raise ValueError("Synthetic planning requires matching isolated economic authority")
        self.planning = planning
        self._preparation_slots = CapacityLimiter(1)

    def check_connections(self) -> None:
        self.api.check_connection()
        self.auth.check_connection()
        if self.intake is not None:
            self.intake.scanner.check_connection()

    def close(self) -> None:
        self.api.dispose()
        self.auth.dispose()
        if self.intake is not None:
            self.intake.close()

    def csrf_for(self, credential: str) -> str:
        return hmac.digest(self._key, b"taqamind:csrf:v1\0" + credential.encode(), "sha256").hex()

    def _token(self, call: Call) -> str:
        credential = call.access.credential
        if not credential or not credential.isascii() or len(credential) > 256:
            raise BackendError(401)
        if call.operation in WRITE_OPERATIONS or call.operation in {
            Operation.UPLOAD,
            Operation.SCENARIO,
            Operation.PERFORMANCE,
            Operation.LOGOUT,
        }:
            csrf = call.access.csrf_token
            if (
                not csrf
                or not csrf.isascii()
                or not hmac.compare_digest(csrf, self.csrf_for(credential))
            ):
                raise BackendError(403)
        return credential

    @contextmanager
    def _scoped(self, call: Call, credential: str, *, write: bool = False) -> Iterator[VerifiedAccess]:
        transaction = (
            self.api.transaction
            if write or call.operation in WRITE_OPERATIONS
            else self.api.read_transaction
        )
        with transaction() as conn:
            try:
                claims = SessionContextBinder.bind_verified_session(
                    conn, raw_session_token=credential
                )
            except DatabaseAuthorizationError:
                raise BackendError(401) from None
            if (
                call.organization_id is not None
                and call.organization_id != claims.active_organization_id
            ):
                raise BackendError(404)
            yield VerifiedAccess(conn, claims)

    def _session(
        self, *, session_id: UUID, user_id: UUID, organization_id: UUID, credential: str
    ) -> Session:
        # The auth role can read this projection. All keys come from verified state.
        with self.auth.read_transaction() as conn:
            row = (
                conn.execute(
                    text("""
                    SELECT u.display_name, s.expires_at
                    FROM identity.auth_sessions s JOIN identity.users u USING (user_id)
                    JOIN identity.organization_memberships m
                      ON m.user_id = s.user_id AND m.organization_id = s.active_organization_id
                    JOIN identity.organizations o ON o.organization_id = s.active_organization_id
                    WHERE s.session_id = :sid AND s.user_id = :uid
                      AND s.active_organization_id = :oid
                      AND s.revoked_at IS NULL AND s.expires_at > pg_catalog.clock_timestamp()
                      AND u.deleted_at IS NULL AND u.account_status = 'active'
                      AND m.revoked_at IS NULL AND m.membership_status = 'active'
                      AND o.status = 'active'
                """),
                    {"sid": session_id, "uid": user_id, "oid": organization_id},
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise BackendError(401)
        return Session(
            user_id=user_id,
            display_name=row["display_name"],
            expires_at=row["expires_at"],
            csrf_token=self.csrf_for(credential),
        )

    async def login(self, data: Login) -> AuthenticatedSession:
        try:
            self._password_slots.acquire_nowait()
        except WouldBlock:
            raise BackendError(429) from None
        try:
            return await run_in_threadpool(self._login, data)
        finally:
            self._password_slots.release()

    @translate_errors
    def _login(self, login: Login) -> AuthenticatedSession:
        organization_id = login.organization_id
        if organization_id is None:
            if not bp.lab():
                raise BackendError(422)
            # Route single-membership lab accounts only. The existing issuer
            # still authenticates and rechecks the membership under its epoch lock.
            with self.auth.read_transaction() as conn:
                memberships = conn.execute(
                    text("""
                        SELECT m.organization_id
                        FROM identity.users u
                        JOIN identity.organization_memberships m ON m.user_id=u.user_id
                        JOIN identity.organizations o ON o.organization_id=m.organization_id
                        WHERE u.email_normalized=:email AND u.deleted_at IS NULL
                          AND m.revoked_at IS NULL AND m.membership_status='active'
                          AND o.status='active'
                        LIMIT 2
                    """),
                    {"email": login.identifier.strip().lower()},
                ).scalars().all()
            if len(memberships) != 1:
                # Match the existing password verifier's negative work outside the pool.
                self.auth_repo._hasher.verify_password(
                    self.auth_repo._dummy_password_hash, login.password.get_secret_value()
                )
                raise BackendError(401)
            organization_id = memberships[0]
        issued = self.auth_repo.authenticate_and_create_session(
            self.auth,
            email=login.identifier,
            raw_password=login.password.get_secret_value(),
            organization_id=organization_id,
            expires_at=datetime.now(UTC) + timedelta(hours=8),
        )
        if issued is None:
            raise BackendError(401)
        validated = issued.session
        session = self._session(
            session_id=validated.session_id,
            user_id=validated.user_id,
            organization_id=validated.active_organization_id,
            credential=issued.raw_token,
        )
        return AuthenticatedSession(cookie_token=issued.raw_token, session=session)

    async def execute(self, call: Call) -> object:
        if (
            bp.lab()
            and call.job
            and call.job.kind not in {"dataset_readiness", "training", "prediction"}
        ):
            raise BackendError(503)
        if call.operation in (Operation.PERFORMANCE, Operation.MONITOR):
            if not bp.lab() or self.training is None or not self.scoped_science:
                raise BackendError(404)
            try:
                self._preparation_slots.acquire_nowait()
            except WouldBlock:
                raise BackendError(429) from None
            try:
                return await run_in_threadpool(self._performance,call)
            finally:
                self._preparation_slots.release()
        if call.operation is Operation.SCENARIO:
            from .bakery_history import Note
            if not bp.lab() or self.training is None or not self.scoped_science:
                raise BackendError(404)
            if isinstance(call.scenario, Note):
                return await run_in_threadpool(self._scenario, call)
            try:
                self._preparation_slots.acquire_nowait()
            except WouldBlock:
                raise BackendError(429) from None
            try:
                return await run_in_threadpool(self._scenario, call)
            finally:
                self._preparation_slots.release()
        if call.operation is Operation.WORKSPACE:
            if not bp.lab() or self.training is None:
                raise BackendError(404)
            return await run_in_threadpool(self._workspace, call)
        if call.operation is Operation.ACTIVATE_MODEL:
            if not self.scoped_science or self.training is None:
                raise BackendError(503)
            return await run_in_threadpool(self._activate_model, call)
        if (
            call.operation is Operation.SUBMIT_JOB
            and call.job
            and call.job.kind
            in {
                "training",
                "prediction",
            }
        ):
            if not self.scoped_science or self.training is None:
                raise BackendError(503)
            try:
                self._preparation_slots.acquire_nowait()
            except WouldBlock:
                raise BackendError(429) from None
            try:
                prepare = (
                    self._prepare_training
                    if call.job.kind == "training"
                    else self._prepare_prediction
                )
                return await run_in_threadpool(prepare, call)
            finally:
                self._preparation_slots.release()
        return await run_in_threadpool(self._execute, call)

    @translate_errors
    def _performance(self,call:Call):
        if call.operation is Operation.MONITOR:
            from .bakery_monitor import run
        else:
            from .bakery_performance import run
        return run(self,call,self._token(call))

    @translate_errors
    def _scenario(self, call: Call):
        from .bakery_history import save
        return save(self, call, self._token(call))

    @translate_errors
    def _workspace(self, call: Call):
        from taqamind.backend import bakery_workspace

        credential = self._token(call)
        with self._scoped(call, credential) as scope:
            summary, detail = bakery_workspace.read(scope, call)
        if detail is None:
            return summary
        try:
            rows = bakery_workspace.compare(self.training.custody, detail)
        except (ValueError, OSError, KeyError):
            raise BackendError(409) from None
        with self._scoped(call, credential) as scope:
            for capability in ("ml:read", "dataset:read", "artifact:read"):
                scope.require_factory(call, capability)
            from .bakery_history import history
            reports = history(scope, self._key, call.organization_id, call.factory_id,
                              summary.selected, summary.prediction,
                              expanded=call.include_history) if summary.can_plan else ()
        return summary.model_copy(update={"rows": rows, "saved": reports[0] if reports else None,
                                          "history": reports[1:]})

    @translate_errors
    def _activate_model(self, call: Call):
        if self.training is None or call.activation is None or call.resource_id is None:
            raise BackendError(503)
        credential = self._token(call)
        deadline = monotonic() + 30

        def checkpoint():
            if monotonic() >= deadline:
                raise LeaseLost

        def resolve(scope):
            factory = scope.require_factory(call, "ml:approve")
            return postgres_activation.resolve_model_evidence(
                scope.conn,
                scope.claims.active_organization_id,
                factory,
                call.resource_id,
                reviewer=scope.claims.user_id,
            )

        try:
            with self._scoped(call, credential) as scope:
                original = resolve(scope)
                previous = postgres_activation.replay(
                    scope.conn, original, scope.claims.user_id, call.activation
                )
                if previous is not None:
                    return previous
                artifact = postgres_activation.begin_comparison(scope.conn, original)
            content = original.evidence.evaluation_bytes(original.evidence.evaluation)
            if not self.training.custody.ensure_scanned(artifact, content, checkpoint):
                raise BackendError(422)
            with self._scoped(call, credential) as scope:
                verified = resolve(scope)
                if verified != original:
                    raise BackendError(409)
                previous = postgres_activation.replay(
                    scope.conn, verified, scope.claims.user_id, call.activation
                )
                if previous is not None:
                    return previous
                return postgres_activation.promote(scope.conn, verified, artifact, call.activation)
        except (OSError, LeaseLost):
            raise BackendError(503) from None

    @translate_errors
    def _prepare_prediction(self, call: Call):
        if self.training is None or call.idempotency_key is None:
            raise BackendError(503)
        credential = self._token(call)
        stopped = call.request_closed or Event()
        deadline = monotonic() + 40

        def checkpoint() -> None:
            postgres_training.bounded_checkpoint(stopped, deadline)

        def resolve(scope):
            factory = scope.require_factory(call, "ml:execute")
            return postgres_prediction.resolve_prediction(
                scope.conn, scope.claims.active_organization_id, factory, scope.claims.user_id, call
            )

        try:
            with self._scoped(call, credential) as scope:
                original = resolve(scope)
                reply = postgres_prediction.replay(
                    scope.conn, original, call.idempotency_key, self.job_references
                )
                if reply is not None:
                    return reply
            checkpoint()
            output, content, request = postgres_prediction.compute(
                self.training, original, checkpoint
            )
            with self._scoped(call, credential) as scope:
                if resolve(scope) != original:
                    raise BackendError(409)
                handle = postgres_prediction.begin(scope.conn, original, output, content)
            if not self.training.custody.ensure_scanned(handle, content, checkpoint):
                raise BackendError(422)
            checkpoint()
            with self._scoped(call, credential) as scope:
                if resolve(scope) != original:
                    raise BackendError(409)
                return postgres_prediction.register_and_admit(
                    scope.conn,
                    original,
                    output,
                    request,
                    handle,
                    call.idempotency_key,
                    self.job_references,
                )
        except (OSError, LeaseLost):
            raise BackendError(503) from None
        except (ScientificExecutionFailed, ValueError):
            raise BackendError(422) from None

    @translate_errors
    def _prepare_training(self, call: Call):
        if self.training is None or call.idempotency_key is None:
            raise BackendError(503)
        credential = self._token(call)
        stopped = call.request_closed or Event()
        deadline = monotonic() + 40

        def checkpoint() -> None:
            postgres_training.bounded_checkpoint(stopped, deadline)

        def resolve(scope):
            factory = scope.require_factory(call, "ml:execute")
            return postgres_training.resolve(
                scope.conn, scope.claims.active_organization_id, factory, scope.claims.user_id, call
            )

        try:
            with self._scoped(call, credential) as scope:
                original = resolve(scope)
                reply = postgres_training.replay(
                    scope.conn, original, call.idempotency_key, self.job_references
                )
                if reply is not None:
                    return reply
            checkpoint()
            prepared = self.training.compute(original, checkpoint)
            with self._scoped(call, credential) as scope:
                if resolve(scope) != original:
                    raise BackendError(409)
                handles = postgres_training.begin_artifacts(scope.conn, original, prepared)
            for handle, content in zip(handles, (prepared.engineered, prepared.split), strict=True):
                checkpoint()
                if not self.training.custody.ensure_scanned(handle, content, checkpoint):
                    raise BackendError(422)
            checkpoint()
            with self._scoped(call, credential) as scope:
                if resolve(scope) != original:
                    raise BackendError(409)
                return postgres_training.register_and_admit(
                    scope.conn,
                    original,
                    prepared,
                    handles,
                    call.idempotency_key,
                    self.job_references,
                )
        except (OSError, LeaseLost):
            raise BackendError(503) from None
        except (ScientificExecutionFailed, ValueError):
            raise BackendError(422) from None

    @translate_errors
    def _execute(self, call: Call) -> object:
        credential = self._token(call)
        with self._scoped(call, credential) as scope:
            claims = scope.claims
            if call.operation not in {Operation.SESSION, Operation.LOGOUT}:
                return self._tenant_operation(call, scope)
        # Release the API connection before taking an auth-role connection.
        if call.operation is Operation.SESSION:
            return self._session(
                session_id=claims.session_id,
                user_id=claims.user_id,
                organization_id=claims.active_organization_id,
                credential=credential,
            )
        with self.auth.transaction() as conn:
            self.auth_repo.revoke_session(conn, session_id=claims.session_id)
        return None

    def _tenant_operation(self, call: Call, scope: VerifiedAccess) -> object:
        conn = scope.conn
        organization = scope.claims.active_organization_id
        match call.operation:
            case Operation.LIST_ORGANIZATIONS:
                if call.cursor is not None:
                    raise BackendError(422)
                row = (
                    conn.execute(
                        text("""SELECT organization_id, display_name FROM identity.organizations
                            WHERE organization_id = :id"""),
                        {"id": organization},
                    )
                    .mappings()
                    .one_or_none()
                )
                items = (
                    ()
                    if row is None
                    else (
                        Organization(
                            organization_id=organization,
                            name=row["display_name"],
                            mode="production",
                        ),
                    )
                )
                return Page[Organization](items=items, next_cursor=None)
            case Operation.LIST_FACTORIES:
                rows = TenancyRepository.list_factories(
                    conn,
                    organization_id=organization,
                    after_factory_id=postgres_reads.uuid_cursor(call.cursor),
                    limit=call.limit,
                )
                preparers = set()
                if bp.lab() and rows:
                    preparers = set(
                        conn.execute(
                            text("""
                        SELECT f.factory_id FROM identity.factories f
                        WHERE f.organization_id=:o AND f.factory_id=ANY(:ids)
                        AND identity.has_factory_capability(:o,f.factory_id,'dataset:create')
                        AND identity.has_factory_capability(:o,f.factory_id,'dataset:update')
                    """),
                            dict(o=organization, ids=[r.factory_id for r in rows]),
                        ).scalars()
                    )
                items = tuple(
                    Factory(
                        can_prepare=row.factory_id in preparers,
                        factory_id=row.factory_id,
                        organization_id=organization,
                        name=row.display_name,
                        sector=row.sector_code,
                        mode="production",
                    )
                    for row in rows
                )
                next_cursor = str(items[-1].factory_id) if len(items) == call.limit else None
                return Page[Factory](items=items, next_cursor=next_cursor)
            case (
                Operation.LIST_DATASETS
                | Operation.DATASET
                | Operation.LIST_REVISIONS
                | Operation.READINESS
            ):
                factory = scope.require_factory(call, "dataset:read")
                return postgres_reads.read_dataset(conn, organization, factory, call)
            case Operation.APPROVE_MAPPING:
                factory = scope.require_factory(call, "dataset:update")
                return approve_mapping(conn, organization, factory, scope.claims.user_id, call)
            case Operation.REVIEW:
                factory = scope.require_factory(call, "optimization:approve")
                return review_integrated_result(
                    conn, organization, factory, scope.claims.user_id, call, self._key
                )
            case Operation.SUBMIT_JOB:
                if not self.scoped_science or call.job is None:
                    raise BackendError(503)
                if call.job.kind == "integrated_decision":
                    if self.planning is None or self.economics is None:
                        raise BackendError(503)
                    factory = scope.require_factory(call, "integration:execute")
                    return postgres_cei.submit_cei(
                        conn,
                        organization,
                        factory,
                        scope.claims.user_id,
                        call,
                        self.job_references,
                        self.economics,
                        self.planning,
                    )
                if call.job.kind == "valuation":
                    if self.economics is None:
                        raise BackendError(503)
                    factory = scope.require_factory(call, "analytics:create")
                    return postgres_finance.submit_valuation(
                        conn, organization, factory, call, self.job_references, self.economics
                    )
                if call.job.kind == "optimization":
                    factory = scope.require_factory(call, "optimization:execute")
                    return postgres_jobs.submit_optimization(
                        conn, organization, factory, call, self.job_references
                    )
                factory = scope.require_factory(call, "dataset:create")
                return postgres_jobs.submit_readiness(
                    conn, organization, factory, call, self.job_references
                )
            case Operation.JOB | Operation.CANCEL_JOB:
                if call.factory_id is None:
                    raise BackendError(404)
                return postgres_jobs.read_or_cancel(
                    conn, organization, call.factory_id, call, self.job_references
                )
            case (
                Operation.MODEL
                | Operation.PREDICTION
                | Operation.FINANCIAL
                | Operation.OPTIMIZATION
                | Operation.INTEGRATED
            ):
                if call.factory_id is None:
                    raise BackendError(404)
                return postgres_science_reads.read_scientific_result(
                    conn, organization, call.factory_id, call
                )
            case _:
                raise BackendError(503)

    async def upload(
        self, call: Call, filename: str, task_id: str, data: AsyncIterator[bytes]
    ) -> object:
        if self.intake is None:
            raise BackendError(503)
        from taqamind.backend.customer_intake import CustomerIntake

        customer = isinstance(self.intake, CustomerIntake)
        if bp.lab() and (
            not customer
            or task_id != bp.TASK_ID
            or call.upload_process != "bakery"
            or call.upload_purpose not in {"prediction", "training"}
            or ((call.upload_purpose == "prediction") != (call.upload_model_id is not None))
        ):
            raise BackendError(422)
        if customer == call.synthetic_reference or (
            customer and not bp.lab() and call.upload_purpose != "training"
        ):
            raise BackendError(422)
        credential = self._token(call)
        try:
            self._upload_slots.acquire_nowait()
        except WouldBlock:
            raise BackendError(429) from None
        try:
            await run_in_threadpool(self._authorize_upload, call, credential, task_id)
            raw = bytearray()
            async for chunk in data:
                if len(raw) + len(chunk) > postgres_upload.UPLOAD_MAX_BYTES:
                    raise BackendError(413)
                raw.extend(chunk)
            uploaded = await run_in_threadpool(
                self._admit_upload, call, credential, filename, task_id, bytes(raw)
            )
            if bp.lab() and call.factory_id is not None:
                from taqamind.backend.bakery_preview import lookup, suggest

                try:
                    hints = await run_in_threadpool(
                        suggest, bytes(raw), call.factory_id, call.upload_model_id
                    )
                except (ValueError, OSError):
                    # The upload is already durable. Manual mapping remains available.
                    hints = {}
                if not hints and call.upload_purpose in ("prediction", "training"):
                    hints = {
                        "mapping_purpose": call.upload_purpose,
                        "required_mapping_fields": lookup(call.upload_purpose == "prediction")[1],
                    }
                return await run_in_threadpool(
                    self._upload_hints, call, credential, uploaded.model_copy(update=hints)
                )
            return uploaded
        finally:
            self._upload_slots.release()

    @translate_errors
    def _upload_hints(self, call: Call, credential: str, uploaded):
        from .factory_mapping_memory import recall

        with self._scoped(call, credential) as scope:
            factory = scope.require_factory(call, "dataset:create")
            org = scope.claims.active_organization_id
            return recall(scope.conn, org, factory, (uploaded,))[0]

    def _upload_spec(self, scope: VerifiedAccess, call: Call, task_id: str):
        factory = scope.require_factory(call, "dataset:create")
        return postgres_upload.resolve_upload_spec(
            scope.conn,
            scope.claims.active_organization_id,
            factory,
            scope.claims.user_id,
            call,
            task_id,
        )

    @translate_errors
    def _authorize_upload(self, call: Call, credential: str, task_id: str) -> None:
        with self._scoped(call, credential) as scope:
            self._upload_spec(scope, call, task_id)

    @translate_errors
    def _admit_upload(self, call: Call, credential: str, filename: str, task_id: str, raw: bytes):
        assert self.intake is not None and call.idempotency_key is not None
        content = self.intake.inspect(raw, filename)
        identifier = None
        try:
            with self._scoped(call, credential) as scope:
                spec = self._upload_spec(scope, call, task_id)
                key = (
                    spec.organization.bytes
                    + spec.factory.bytes
                    + spec.user.bytes
                    + call.idempotency_key.encode()
                )
                identifier = UUID(
                    bytes=hmac.digest(self._key, b"taqamind:upload:v1\0" + key, "sha256")[:16]
                )
                previous = postgres_upload.replay_upload(scope.conn, spec, identifier, content)
                if previous is not None:
                    return previous
                handle = ArtifactLifecycleRepository.begin_admission(
                    scope.conn,
                    factory_id=spec.factory,
                    content_sha256=content.content_sha,
                    byte_size=len(raw),
                    media_type="text/csv",
                    kms_key_ref=spec.kms_key,
                    classification="confidential_customer",
                )
        except DatabaseIntegrityError as exc:
            if exc.sqlstate != "23505" or identifier is None:
                raise
            # A competing intake may have committed while the artifact broker waited.
            # Reauthorize and read the exact durable request in a fresh transaction.
            with self._scoped(call, credential) as scope:
                current_spec = self._upload_spec(scope, call, task_id)
                if current_spec == spec:
                    previous = postgres_upload.replay_upload(
                        scope.conn, current_spec, identifier, content
                    )
                    if previous is not None:
                        return previous
            raise
        self.intake.scan(handle, raw)
        with self._scoped(call, credential) as scope:
            if self._upload_spec(scope, call, task_id) != spec:
                raise BackendError(409)
            return postgres_upload.register_upload(scope.conn, spec, identifier, content, handle)
