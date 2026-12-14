"""Browser session and database-dependent API routes."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from threading import Event
from typing import Annotated, Literal
from uuid import UUID

from anyio import create_task_group, sleep
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, Security
from fastapi.security import APIKeyCookie

from taqamind.backend.contracts import (
    Dataset,
    DatasetRevision,
    Factory,
    FinancialResult,
    IntegratedResult,
    JobCommand,
    JobStatus,
    Login,
    MappingCommand,
    MappingDecision,
    ModelActivation,
    ModelActivationCommand,
    ModelInfo,
    OperationalReview,
    OptimizationResult,
    Organization,
    Page,
    PredictionResult,
    ReadinessResult,
    ReviewCommand,
    Session,
    Task,
)
from taqamind.backend.services import Access, BackendError, BackendService, Call, Operation

# Cookies are host-scoped across loopback ports. Isolate the science lab.
COOKIE_NAME = (
    ("__Host-taqamind_bakery_guide" if os.environ.get("TAQAMIND_BACKEND_BROWSER_ORIGIN") == "https://127.0.0.1:4199" else "__Host-taqamind_bakery_science")
    if os.environ.get("TAQAMIND_UPLOAD_PROFILE") == "bakery_science"
    else "__Host-taqamind_session"
)
COOKIE_SCHEME = APIKeyCookie(name=COOKIE_NAME, scheme_name="BrowserSession", auto_error=False)
SCOPE = "/organizations/{organization_id}/factories/{factory_id}"
PENDING = "IMPLEMENTED_PENDING_DATABASE_INTEGRATION"
router = APIRouter(prefix="/api/v1")

CookieToken = Annotated[str | None, Security(COOKIE_SCHEME)]
CsrfToken = Annotated[str, Header(alias="X-CSRF-Token", min_length=32, max_length=512)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")]


def service(request: Request) -> BackendService:
    return request.app.state.backend_service


def browser_access(token: CookieToken) -> Access:
    return Access(token)


def check_origin(request: Request, origin: Annotated[str | None, Header()] = None) -> None:
    if (
        origin is None
        or origin != request.app.state.backend_origin
        or len(request.headers.getlist("origin")) != 1
    ):
        raise HTTPException(403)


def mutation_access(
    request: Request,
    csrf: CsrfToken,
    token: CookieToken,
    _: Annotated[None, Depends(check_origin)],
) -> Access:
    if request.app.state.backend_service.academic_demo:
        raise HTTPException(503)
    return Access(token, csrf)


def metadata(operation: Operation, *, demo: bool = False) -> dict:
    return {
        "x-implementation-status": PENDING,
        "x-authority-operation": operation.value,
        "x-academic-demo-read": demo,
    }


@dataclass(frozen=True, slots=True)
class Paging:
    limit: int
    cursor: str | None


def pagination(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> Paging:
    return Paging(limit, cursor)


@router.get(
    "/scientific-tasks", operation_id="listScientificTasks", response_model=tuple[Task, ...]
)
def scientific_tasks() -> tuple[Task, ...]:
    from taqamind.backend.catalog import task_catalog

    return task_catalog()


@router.post(
    "/auth/login",
    operation_id="login",
    response_model=Session,
    dependencies=[Depends(check_origin)],
    openapi_extra={"x-implementation-status": PENDING},
)
async def login(data: Login, request: Request, response: Response) -> Session:
    issued = await service(request).login(data)
    response.set_cookie(
        COOKIE_NAME,
        issued.cookie_token,
        expires=issued.session.expires_at,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return issued.session


@router.get(
    "/auth/session",
    operation_id="getSession",
    response_model=Session,
    openapi_extra=metadata(Operation.SESSION),
)
async def current_session(
    request: Request, access: Annotated[Access, Depends(browser_access)]
) -> object:
    return await service(request).execute(Call(Operation.SESSION, access))


@router.post(
    "/auth/logout",
    operation_id="logout",
    status_code=204,
    openapi_extra=metadata(Operation.LOGOUT),
)
async def logout(request: Request, access: Annotated[Access, Depends(mutation_access)]) -> Response:
    await service(request).execute(Call(Operation.LOGOUT, access))
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")
    return response


@router.get(
    "/organizations",
    operation_id="listOrganizations",
    response_model=Page[Organization],
    openapi_extra=metadata(Operation.LIST_ORGANIZATIONS, demo=True),
)
async def list_organizations(
    request: Request,
    access: Annotated[Access, Depends(browser_access)],
    paging: Annotated[Paging, Depends(pagination)],
) -> object:
    return await service(request).execute(
        Call(Operation.LIST_ORGANIZATIONS, access, limit=paging.limit, cursor=paging.cursor)
    )


@router.get(
    "/organizations/{organization_id}/factories",
    operation_id="listFactories",
    response_model=Page[Factory],
    openapi_extra=metadata(Operation.LIST_FACTORIES, demo=True),
)
async def list_factories(
    organization_id: UUID,
    request: Request,
    access: Annotated[Access, Depends(browser_access)],
    paging: Annotated[Paging, Depends(pagination)],
) -> object:
    return await service(request).execute(
        Call(
            Operation.LIST_FACTORIES,
            access,
            organization_id,
            limit=paging.limit,
            cursor=paging.cursor,
        )
    )


@router.get(
    SCOPE + "/datasets",
    operation_id="listDatasets",
    response_model=Page[Dataset],
    openapi_extra=metadata(Operation.LIST_DATASETS, demo=True),
)
async def list_datasets(
    organization_id: UUID,
    factory_id: UUID,
    request: Request,
    access: Annotated[Access, Depends(browser_access)],
    paging: Annotated[Paging, Depends(pagination)],
) -> object:
    return await service(request).execute(
        Call(
            Operation.LIST_DATASETS,
            access,
            organization_id,
            factory_id,
            limit=paging.limit,
            cursor=paging.cursor,
        )
    )


@router.get(
    SCOPE + "/datasets/{resource_id}/revisions",
    operation_id="listDatasetRevisions",
    response_model=Page[DatasetRevision],
    openapi_extra=metadata(Operation.LIST_REVISIONS, demo=True),
)
async def list_revisions(
    organization_id: UUID,
    factory_id: UUID,
    resource_id: UUID,
    request: Request,
    access: Annotated[Access, Depends(browser_access)],
    paging: Annotated[Paging, Depends(pagination)],
) -> object:
    return await service(request).execute(
        Call(
            Operation.LIST_REVISIONS,
            access,
            organization_id,
            factory_id,
            resource_id,
            limit=paging.limit,
            cursor=paging.cursor,
        )
    )


def add_scoped_read(path: str, operation: Operation, operation_id: str, model: type) -> None:
    async def read(
        organization_id: UUID,
        factory_id: UUID,
        resource_id: UUID,
        request: Request,
        access: Annotated[Access, Depends(browser_access)],
    ) -> object:
        return await service(request).execute(
            Call(operation, access, organization_id, factory_id, resource_id)
        )

    router.add_api_route(
        SCOPE + path,
        read,
        methods=["GET"],
        operation_id=operation_id,
        response_model=model,
        openapi_extra=metadata(operation, demo=operation != Operation.JOB),
    )


add_scoped_read("/datasets/{resource_id}", Operation.DATASET, "getDataset", Dataset)
add_scoped_read(
    "/revisions/{resource_id}/readiness",
    Operation.READINESS,
    "getDatasetReadiness",
    ReadinessResult,
)
if os.environ.get("TAQAMIND_UPLOAD_PROFILE") == "bakery_science":
    @router.get(SCOPE + "/factory-monitor",operation_id="factoryMonitor")
    async def factory_monitor(organization_id:UUID,factory_id:UUID,request:Request,access:Annotated[Access,Depends(browser_access)]):
        return await service(request).execute(Call(Operation.MONITOR,access,organization_id,factory_id))

    from taqamind.backend.bakery_workspace import Overview
    from taqamind.backend.bakery_performance import Dashboard,Measure

    @router.post(SCOPE + "/models/{model_id}/predictions/{prediction_id}/performance",
                 operation_id="openBakeryPerformance",response_model=Dashboard)
    async def bakery_performance(organization_id:UUID,factory_id:UUID,model_id:UUID,prediction_id:UUID,
            request:Request,access:Annotated[Access,Depends(mutation_access)],body:Measure|None=None):
        return await service(request).execute(Call(Operation.PERFORMANCE,access,organization_id,factory_id,model_id,report_id=prediction_id,scenario=body))

    from taqamind.backend.bakery_decision import Options, Rates
    from taqamind.backend.bakery_history import Note, Report, SavedCost, SavedDecision

    Revision = Annotated[int, Header(alias="X-Report-Revision", ge=0)]

    @router.post(SCOPE + "/models/{model_id}/predictions/{prediction_id}/cost",
                 operation_id="estimateBakeryCost", response_model=SavedCost)
    async def estimate_bakery_cost(
        organization_id: UUID, factory_id: UUID, model_id: UUID,
        prediction_id: UUID, body: Rates, request: Request,
        access: Annotated[Access, Depends(mutation_access)],
        revision: Revision = 0,
    ):
        return await service(request).execute(
            Call(Operation.SCENARIO, access, organization_id, factory_id, model_id,
                 report_id=prediction_id, scenario=body, expected_revision=revision)
        )

    @router.post(SCOPE + "/models/{model_id}/predictions/{prediction_id}/scenario",
                 operation_id="compareBakeryScenario", response_model=SavedDecision)
    async def compare_scenario(
        organization_id: UUID, factory_id: UUID, model_id: UUID,
        prediction_id: UUID, body: Options, request: Request,
        access: Annotated[Access, Depends(mutation_access)],
        revision: Revision = 0,
    ):
        return await service(request).execute(
            Call(Operation.SCENARIO, access, organization_id, factory_id, model_id,
                 report_id=prediction_id, scenario=body, expected_revision=revision)
        )

    @router.post(SCOPE + "/models/{model_id}/predictions/{prediction_id}/review-note",
                 operation_id="saveBakeryReviewNote", response_model=Report)
    async def save_review_note(
        organization_id: UUID, factory_id: UUID, model_id: UUID,
        prediction_id: UUID, body: Note, request: Request,
        access: Annotated[Access, Depends(mutation_access)],
        revision: Revision = 0,
    ):
        return await service(request).execute(
            Call(Operation.SCENARIO, access, organization_id, factory_id, model_id,
                 report_id=prediction_id, scenario=body, expected_revision=revision)
        )

    @router.get(SCOPE + "/ml-workspace", operation_id="getBakeryWorkspace", response_model=Overview)
    async def get_workspace(
        organization_id: UUID,
        factory_id: UUID,
        request: Request,
        access: Annotated[Access, Depends(browser_access)],
        model_id: UUID | None = None,
        prediction_id: UUID | None = None,
        include_history: bool = False,
    ):
        return await service(request).execute(
            Call(
                Operation.WORKSPACE,
                access,
                organization_id,
                factory_id,
                model_id,
                report_id=prediction_id,
                include_history=include_history,
            )
        )


add_scoped_read("/models/{resource_id}", Operation.MODEL, "getModel", ModelInfo)
add_scoped_read("/jobs/{resource_id}", Operation.JOB, "getJob", JobStatus)
add_scoped_read(
    "/financial-results/{resource_id}", Operation.FINANCIAL, "getFinancialResult", FinancialResult
)
add_scoped_read(
    "/optimization-results/{resource_id}",
    Operation.OPTIMIZATION,
    "getOptimizationResult",
    OptimizationResult,
)
add_scoped_read(
    "/integrated-decisions/{resource_id}",
    Operation.INTEGRATED,
    "getIntegratedDecision",
    IntegratedResult,
)


@router.get(
    SCOPE + "/predictions/{resource_id}",
    operation_id="getPrediction",
    response_model=PredictionResult,
    openapi_extra=metadata(Operation.PREDICTION, demo=True),
)
async def get_prediction(
    organization_id: UUID,
    factory_id: UUID,
    resource_id: UUID,
    request: Request,
    access: Annotated[Access, Depends(browser_access)],
    paging: Annotated[Paging, Depends(pagination)],
) -> object:
    return await service(request).execute(
        Call(
            Operation.PREDICTION,
            access,
            organization_id,
            factory_id,
            resource_id,
            limit=paging.limit,
            cursor=paging.cursor,
        )
    )


@router.post(
    SCOPE + "/revisions/{resource_id}/mapping-approvals",
    operation_id="approveDatasetMapping",
    response_model=MappingDecision,
    openapi_extra=metadata(Operation.APPROVE_MAPPING),
)
async def approve_dataset_mapping(
    organization_id: UUID,
    factory_id: UUID,
    resource_id: UUID,
    data: MappingCommand,
    request: Request,
    access: Annotated[Access, Depends(mutation_access)],
) -> object:
    return await service(request).execute(
        Call(
            Operation.APPROVE_MAPPING,
            access,
            organization_id,
            factory_id,
            resource_id,
            mapping_decision=data,
        )
    )


@router.post(
    SCOPE + "/integrated-decisions/{resource_id}/review",
    operation_id="recordOperationalReview",
    response_model=OperationalReview,
    openapi_extra=metadata(Operation.REVIEW),
)
async def record_operational_review(
    organization_id: UUID,
    factory_id: UUID,
    resource_id: UUID,
    data: ReviewCommand,
    request: Request,
    access: Annotated[Access, Depends(mutation_access)],
    key: IdempotencyKey,
) -> object:
    return await service(request).execute(
        Call(
            Operation.REVIEW,
            access,
            organization_id,
            factory_id,
            resource_id,
            idempotency_key=key,
            review=data,
        )
    )


async def bounded_csv(request: Request) -> AsyncIterator[bytes]:
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > request.app.state.upload_limit:
            raise BackendError(413)
        if chunk:
            yield chunk
    if total == 0:
        raise BackendError(422)


@router.post(
    SCOPE + "/datasets",
    operation_id="uploadDataset",
    status_code=201,
    response_model=Dataset,
    openapi_extra={
        **metadata(Operation.UPLOAD),
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
)
async def upload_dataset(
    organization_id: UUID,
    factory_id: UUID,
    request: Request,
    access: Annotated[Access, Depends(mutation_access)],
    key: IdempotencyKey,
    filename: Annotated[
        str,
        Header(
            alias="X-Filename",
            min_length=5,
            max_length=1920,
            description="UTF-8 basename encoded once with encodeURIComponent",
        ),
    ],
    task_id: Annotated[str, Query(pattern=r"^[a-z0-9_]{1,160}$")],
    process_code: Annotated[str | None, Query(pattern=r"^[a-z0-9_]{1,120}$")] = None,
    purpose: Literal["training", "prediction", "evaluation"] = "training",
    synthetic_reference: bool = False,
    model_id: UUID | None = None,
) -> object:
    from taqamind.backend.postgres_upload import decode_filename

    if len(request.headers.getlist("X-Filename")) != 1:
        raise HTTPException(422)
    filename = decode_filename(filename)
    if model_id is not None and purpose != "prediction":
        raise HTTPException(422)
    if request.headers.get("Content-Type", "").partition(";")[0].strip().lower() != "text/csv":
        raise HTTPException(415)
    length = request.headers.get("Content-Length")
    if length is not None and (not length.isascii() or not length.isdecimal()):
        raise HTTPException(422)
    if length is not None and (len(length) > 16 or int(length) > request.app.state.upload_limit):
        raise HTTPException(413)
    return await service(request).upload(
        Call(
            Operation.UPLOAD,
            access,
            organization_id,
            factory_id,
            idempotency_key=key,
            upload_process=process_code,
            upload_purpose=purpose,
            upload_model_id=model_id,
            synthetic_reference=synthetic_reference,
        ),
        filename,
        task_id,
        bounded_csv(request),
    )


@router.post(
    SCOPE + "/jobs",
    operation_id="submitJob",
    status_code=202,
    response_model=JobStatus,
    openapi_extra=metadata(Operation.SUBMIT_JOB),
)
async def submit_job(
    organization_id: UUID,
    factory_id: UUID,
    data: JobCommand,
    request: Request,
    access: Annotated[Access, Depends(mutation_access)],
    key: IdempotencyKey,
) -> object:
    stop = Event()
    call = Call(
        Operation.SUBMIT_JOB,
        access,
        organization_id,
        factory_id,
        idempotency_key=key,
        job=data,
        request_closed=stop,
    )
    if data.kind not in {"training", "prediction"}:
        return await service(request).execute(call)

    async def watch_disconnect() -> None:
        while not await request.is_disconnected():
            await sleep(0.2)
        stop.set()

    error = None
    async with create_task_group() as group:
        group.start_soon(watch_disconnect)
        try:
            result = await service(request).execute(call)
        except BackendError as exc:
            error = exc
        finally:
            stop.set()
            group.cancel_scope.cancel()
    if error is not None:
        raise error
    return result


@router.post(
    SCOPE + "/jobs/{resource_id}/cancellation",
    operation_id="cancelJob",
    response_model=JobStatus,
    openapi_extra=metadata(Operation.CANCEL_JOB),
)
async def cancel_job(
    organization_id: UUID,
    factory_id: UUID,
    resource_id: UUID,
    request: Request,
    access: Annotated[Access, Depends(mutation_access)],
    key: IdempotencyKey,
) -> object:
    return await service(request).execute(
        Call(
            Operation.CANCEL_JOB,
            access,
            organization_id,
            factory_id,
            resource_id,
            idempotency_key=key,
        )
    )


@router.post(
    SCOPE + "/models/{resource_id}/activation",
    operation_id="activateModel",
    response_model=ModelActivation,
    openapi_extra=metadata(Operation.ACTIVATE_MODEL),
)
async def activate_model(
    organization_id: UUID,
    factory_id: UUID,
    resource_id: UUID,
    data: ModelActivationCommand,
    request: Request,
    access: Annotated[Access, Depends(mutation_access)],
) -> object:
    return await service(request).execute(
        Call(
            Operation.ACTIVATE_MODEL,
            access,
            organization_id,
            factory_id,
            resource_id=resource_id,
            activation=data,
        )
    )

