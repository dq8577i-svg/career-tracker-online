from functools import partial
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import JSONResponse

from src.app.errors import DomainError
from src.infrastructure.database.runtime import write_transaction
from src.modules.auth.routes import identity
from src.infrastructure.database.operations import get_receipt, perform_write
from src.modules.jobs import process, service
from src.modules.jobs.confirmation import DuplicateConfirmation, confirmation_digest
from src.modules.jobs.models import ChangeState, CompanyEdit, Correction, HistoricalFact, JobCreate, JobEdit, JobFilters, Status


router = APIRouter(prefix="/api/v1")
BUSINESS_AUTH_ENABLED = True
Identifier = Annotated[int, Path(ge=1, le=2**63 - 1)]


def engine_for(request: Request):
    engine = request.app.state.engine
    write = request.method not in {"GET", "HEAD", "OPTIONS"}

    def verify(connection, *, touch=False):
        return identity(request, connection, touch=touch, protect=write)

    with write_transaction(engine) as connection:
        principal = verify(connection, touch=True)
    return engine.execution_options(owner_id=principal.user_id, auth_epoch=principal.epoch, verify_owner=verify)


Engine = Annotated[object, Depends(engine_for)]


def operation_key(raw: Annotated[UUID, Header(alias="Idempotency-Key")]):
    return str(raw)


def operation_version(raw: Annotated[str | None, Header(alias="X-Expected-Version")] = None):
    if raw is None:
        raise DomainError(428, "VERSION_REQUIRED", "需要提供业务版本")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", raw) or int(raw) > 2**63 - 1:
        raise DomainError(422, "VALIDATION_ERROR", "业务版本必须是正整数")
    return int(raw)


Key = Annotated[str, Depends(operation_key)]
Version = Annotated[int, Depends(operation_version)]


def write_response(engine, key, action, values, version, resource, status, mutate, *, confirmation=None):
    digest = confirmation_digest(confirmation.token) if confirmation and confirmation.token else None
    result_status, result = perform_write(
        engine, key, action, values, version, resource, status, mutate, confirmation_digest=digest,
    )
    return JSONResponse(result, status_code=result_status)


def duplicate_confirmation(request, engine, key, action, version, values):
    scope = engine.get_execution_options()
    return DuplicateConfirmation(
        request.app.state.confirmation_secret, f"{scope['owner_id']}:{scope['auth_epoch']}:{action}", version, key,
        values.get("confirm_possible_duplicate", False), values.get("duplicate_confirmation_token"),
    )


@router.get("/companies")
def companies(engine: Engine, q: Annotated[str, Query(max_length=200)] = "",
              limit: Annotated[int, Query(ge=1, le=100)] = 30):
    with engine.connect() as connection:
        return service.list_companies(connection, q, limit)


@router.get("/companies/duplicates")
def company_duplicates(engine: Engine):
    with engine.connect() as connection:
        return service.duplicate_companies(connection)


@router.patch("/companies/{company_id}")
def company_update(company_id: Identifier, body: CompanyEdit, engine: Engine, key: Key, version: Version):
    values = body.model_dump(exclude_unset=True)
    return write_response(
        engine, key, f"PATCH /companies/{company_id}", values, version, "company", 200,
        partial(service.edit_company, identifier=company_id, expected=version, values=values),
    )


@router.get("/jobs")
def jobs(engine: Engine, filters: Annotated[JobFilters, Query()]):
    with engine.connect() as connection:
        return service.list_jobs(connection, filters)


@router.post("/jobs")
def job_create(body: JobCreate, request: Request, engine: Engine, key: Key):
    values = body.model_dump(exclude_unset=True)
    action = "POST /jobs"
    confirmation = duplicate_confirmation(request, engine, key, action, None, values)
    return write_response(
        engine, key, action, values, None, "job", 201,
        partial(service.create_job, values=values, confirmation=confirmation), confirmation=confirmation,
    )


@router.get("/jobs/{job_id}")
def job_detail(job_id: Identifier, engine: Engine):
    with engine.connect() as connection:
        return service.get_job(connection, job_id)


@router.patch("/jobs/{job_id}")
def job_update(job_id: Identifier, body: JobEdit, request: Request, engine: Engine, key: Key, version: Version):
    values = body.model_dump(exclude_unset=True)
    action = f"PATCH /jobs/{job_id}"
    confirmation = duplicate_confirmation(request, engine, key, action, version, values)
    return write_response(
        engine, key, action, values, version, "job", 200,
        partial(service.edit_job, identifier=job_id, expected=version, values=values, confirmation=confirmation),
        confirmation=confirmation,
    )


def change_archive(job_id, engine, key, version, archive):
    action = "archive" if archive else "restore"
    return write_response(
        engine, key, f"POST /jobs/{job_id}/{action}", {}, version, "job", 200,
        partial(service.archive_job, identifier=job_id, expected=version, archive=archive),
    )


@router.post("/jobs/{job_id}/archive")
def job_archive(job_id: Identifier, engine: Engine, key: Key, version: Version):
    return change_archive(job_id, engine, key, version, True)


@router.post("/jobs/{job_id}/restore")
def job_restore(job_id: Identifier, engine: Engine, key: Key, version: Version):
    return change_archive(job_id, engine, key, version, False)


@router.get("/operations/{key}")
def operation(key: UUID, engine: Engine):
    return get_receipt(engine, str(key))


@router.get("/jobs/{job_id}/history")
def job_history(job_id: Identifier, engine: Engine):
    with engine.connect() as connection:
        return process.list_history(connection, job_id)


def process_write(job_id, engine, key, version, action, body, mutate):
    values = body.model_dump(exclude_unset=True)
    return write_response(
        engine, key, f"POST /jobs/{job_id}/{action}", values, version, "job", 200,
        partial(mutate, identifier=job_id, expected=version, values=values),
    )


@router.post("/jobs/{job_id}/transitions")
def change_state(job_id: Identifier, engine: Engine, key: Key, version: Version, body: ChangeState):
    return process_write(job_id, engine, key, version, "transitions", body, process.change_state)


@router.post("/jobs/{job_id}/application-fact")
def record_fact(job_id: Identifier, engine: Engine, key: Key, version: Version, body: HistoricalFact):
    return process_write(job_id, engine, key, version, "application-fact", body, process.record_fact)


@router.post("/jobs/{job_id}/corrections")
def correct_state(job_id: Identifier, engine: Engine, key: Key, version: Version, body: Correction):
    return process_write(job_id, engine, key, version, "corrections", body, process.correct_state)


@router.get("/pipeline")
def pipeline(engine: Engine, status: Status | None = None,
             page: Annotated[int, Query(ge=1, le=(2**63 - 1) // 20)] = 1):
    with engine.connect() as connection:
        return process.read_pipeline(connection, status, page)
