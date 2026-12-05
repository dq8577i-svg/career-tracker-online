from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field, field_validator, model_validator
from sqlalchemy import func, select

from src.app.errors import DomainError
from src.infrastructure.database.operations import utc_now
from src.infrastructure.database.tables import company, interview, job, owner
from src.modules.jobs.models import Input, PositiveInt
from src.modules.jobs.process_rules import chronology, timestamp
from src.modules.jobs.routes import Engine, Identifier, Key, Version, write_response
from src.modules.jobs.service import require_active, require_version, row_by_id, update_row


router = APIRouter(prefix="/api/v1")
Group = Literal["upcoming", "unscheduled", "overdue", "history"]
Result = Literal["PENDING", "PASSED", "FAILED"]
Round = Annotated[int, Field(ge=1, le=999)]
LongText = Annotated[str, Field(max_length=10000)]
PUBLIC = ("id", "job_id", "round", "scheduled_at", "actual_at", "cancelled_at", "execution", "result",
          "questions", "review", "version")
FIELDS = [interview.c[key] for key in PUBLIC]


class InterviewText(Input):
    scheduled_at: str | None = None
    actual_at: str | None = None
    result: Result | None = None
    questions: LongText | None = None
    review: LongText | None = None

    @field_validator("scheduled_at", "actual_at")
    @classmethod
    def valid_timestamp(cls, value):
        return timestamp(value) if value is not None else None


class InterviewCreate(InterviewText):
    job_id: PositiveInt
    expected_job_version: PositiveInt
    round: Round
    execution: Literal["SCHEDULED", "COMPLETED"] = "SCHEDULED"


class InterviewEdit(InterviewText):
    round: Round | None = None
    action: Literal["complete", "cancel"] | None = None

    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_fields_set or "action" in self.model_fields_set and self.action is None:
            raise ValueError("请提供面试变更")
        if "round" in self.model_fields_set and self.round is None:
            raise ValueError("轮次不可为空")
        return self


def interview_output(row):
    return {key: row[key] for key in PUBLIC}


def validate_execution(values, now):
    if values["execution"] == "COMPLETED":
        actual = values.get("actual_at")
        if actual is None:
            raise DomainError(422, "VALIDATION_ERROR", "完成面试需要填写实际发生时间")
        chronology(actual, None, now)
        values["result"] = values.get("result") or "PENDING"
    elif any(values.get(field) is not None for field in ("actual_at", "result", "questions", "review")):
        raise DomainError(422, "VALIDATION_ERROR", "面试完成后才能登记实际时间、结果和复盘")


def create_interview(connection, now, payload):
    values = dict(payload)
    expected = values.pop("expected_job_version")
    parent = row_by_id(connection, job, values["job_id"])
    require_active(parent)
    if expected != parent["version"]:
        raise DomainError(409, "PARENT_VERSION_CONFLICT", "岗位已更新，请重新读取后确认")
    validate_execution(values, now)
    identifier = connection.execute(interview.insert().values(
        **values, owner_id=owner(connection), created_at=now, updated_at=now,
    ).returning(interview.c.id)).scalar_one()
    touch_parent(connection, parent, now)
    return {"resource_id": identifier, "version": 1}


def touch_parent(connection, parent, now):
    version = parent["version"]
    match = connection.execute(job.update().where(job.c.id == parent["id"], job.c.version == version)
                               .values(version=version + 1, business_updated_at=now))
    if match.rowcount != 1:
        raise DomainError(409, "PARENT_VERSION_CONFLICT", "父岗位已更新，请重新读取")


def edit_interview(connection, now, identifier, version, payload):
    row = row_by_id(connection, interview, identifier)
    require_version(row, version)
    parent = row_by_id(connection, job, row["job_id"])
    require_active(parent)
    execution = row["execution"]
    if execution == "CANCELLED":
        raise DomainError(409, "INVALID_TRANSITION", "已取消的面试为只读")
    values = dict(payload)
    action = values.pop("action", None)
    if execution == "COMPLETED" and (action is not None or values.keys() - {"result", "questions", "review"}):
        raise DomainError(409, "INVALID_TRANSITION", "已完成面试只能更新结果、问题与复盘")
    if action == "cancel":
        if values:
            raise DomainError(422, "VALIDATION_ERROR", "取消时应保留原有安排")
        values.update(execution="CANCELLED", cancelled_at=now)
    elif action == "complete":
        if values.keys() & {"round", "scheduled_at"}:
            raise DomainError(422, "VALIDATION_ERROR", "完成操作保留原轮次和安排时间")
        values["execution"] = "COMPLETED"
    validated = {**row, **values}
    validate_execution(validated, now)
    if "result" in values or action == "complete":
        values["result"] = validated["result"]
    result = update_row(connection, interview, row, values, "updated_at", now)
    if result["version"] != version:
        touch_parent(connection, parent, now)
    return result


def query_group(connection, group, cutoff, job_id, page):
    joined = interview.join(job, interview.c.job_id == job.c.id).join(company, job.c.company_id == company.c.id)
    clauses = [job.c.archived_at.is_(None), job.c.owner_id == owner(connection)]
    if job_id is not None:
        clauses.append(interview.c.job_id == job_id)
    if group == "history":
        clauses.append(interview.c.execution.in_(("COMPLETED", "CANCELLED")))
        ordering = func.coalesce(interview.c.actual_at, interview.c.cancelled_at).desc()
    else:
        clauses.append(interview.c.execution == "SCHEDULED")
        if group == "unscheduled":
            clauses.append(interview.c.scheduled_at.is_(None))
            ordering = interview.c.id
        elif group == "overdue":
            clauses.append(interview.c.scheduled_at < cutoff)
            ordering = interview.c.scheduled_at.desc()
        else:
            clauses.append(interview.c.scheduled_at >= cutoff)
            ordering = interview.c.scheduled_at
    total = connection.scalar(select(func.count()).select_from(joined).where(*clauses))
    rows = connection.execute(select(
        *FIELDS, job.c.name.label("job_name"), company.c.name.label("company_name"),
    ).select_from(joined).where(*clauses).order_by(ordering, interview.c.id).limit(20).offset((page - 1) * 20)).mappings()
    return {"items": [dict(row) for row in rows], "group": group, "as_of": cutoff,
            "total": total, "page": page, "page_size": 20}


@router.get("/interviews")
def interviews(engine: Engine, group: Group, job_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
               page: Annotated[int, Query(ge=1, le=(2**63 - 1) // 20)] = 1,
               page_size: Annotated[int, Query(ge=20, le=20)] = 20, as_of: str | None = None):
    try:
        cutoff = timestamp(as_of) if as_of else utc_now()
    except ValueError as exc:
        raise DomainError(422, "VALIDATION_ERROR", "查询时点无效") from exc
    with engine.connect() as connection:
        return query_group(connection, group, cutoff, job_id, page)


@router.get("/jobs/{job_id}/interviews")
def job_interviews(job_id: Identifier, engine: Engine):
    with engine.connect() as connection:
        row_by_id(connection, job, job_id)
        rows = connection.execute(select(*FIELDS).where(interview.c.job_id == job_id)
                                  .order_by(interview.c.round, interview.c.id)).mappings()
        return [dict(row) for row in rows]


@router.get("/interviews/{interview_id}")
def get_interview(interview_id: Identifier, engine: Engine):
    with engine.connect() as connection:
        return interview_output(row_by_id(connection, interview, interview_id))


@router.post("/interviews")
def add_interview(body: InterviewCreate, engine: Engine, key: Key):
    payload = body.model_dump()
    return write_response(engine, key, "POST /interviews", payload, None, "interview", 201,
                          partial(create_interview, payload=payload))


@router.patch("/interviews/{interview_id}")
def update_interview(interview_id: Identifier, body: InterviewEdit, engine: Engine, version: Version, key: Key):
    payload = body.model_dump(exclude_unset=True)
    return write_response(engine, key, f"PATCH /interviews/{interview_id}", payload, version, "interview", 200,
                          partial(edit_interview, identifier=interview_id, version=version, payload=payload))
