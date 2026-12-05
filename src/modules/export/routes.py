import base64
import csv
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import hmac
from io import StringIO
import json
import re
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import ConfigDict, Field
from sqlalchemy import select

from src.app.errors import DomainError
from src.app.timezones import parse_zone
from src.infrastructure.database.operations import utc_now
from src.infrastructure.database.tables import company, job
from src.modules.jobs.models import Input, JobScope
from src.modules.jobs.routes import Engine
from src.modules.jobs.service import job_query_scope


router = APIRouter(prefix="/api/v1/jobs-export")
COLUMNS = ["岗位名称", "公司名称", "城市", "来源", "来源链接", "当前求职状态", "投递日期", "投递渠道", "是否归档"]
LABELS = {"SAVED": "已收集", "APPLIED": "已投递", "INTERVIEWING": "面试中", "OFFER": "已获 Offer",
          "ACCEPTED": "已接受", "REJECTED": "未通过", "WITHDRAWN": "已撤回"}


class ExportFilters(JobScope):
    model_config = ConfigDict(extra="forbid", strict=True)


class ExportConfirm(Input):
    token: Annotated[str, Field(min_length=1, max_length=4096)]


def cell(value):
    if not value:
        return ""
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def collect_export(connection, filters, zone):
    joined, clauses, ordering = job_query_scope(connection, filters)
    rows = connection.execute(select(
        job.c.id, job.c.name, company.c.name.label("company_name"), job.c.city, job.c.source,
        job.c.source_url, job.c.status, job.c.applied_at, job.c.applied_date,
        job.c.application_channel, job.c.archived_at,
    ).select_from(joined).where(*clauses).order_by(*ordering))
    stream = StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    scope_hash = sha256()
    total = 0
    for row in rows:
        total += 1
        scope_hash.update(json.dumps(list(row), ensure_ascii=False).encode())
        scope_hash.update(b"\n")
        applied = row.applied_date
        if row.applied_at:
            applied = datetime.fromisoformat(row.applied_at).astimezone(zone).date().isoformat()
        writer.writerow([
            cell(row.name), cell(row.company_name), cell(row.city), cell(row.source), cell(row.source_url),
            LABELS[row.status], applied or "", cell(row.application_channel), "是" if row.archived_at else "否",
        ])
    return stream.getvalue().encode("utf-8-sig"), scope_hash.hexdigest(), total


def sign(secret, data):
    encoded = base64.urlsafe_b64encode(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())
    tag = hmac.new(secret, encoded, sha256).hexdigest()
    return encoded.decode("ascii") + "." + tag


def verify(secret, token):
    if not re.fullmatch(r"[A-Za-z0-9_=-]+\.[a-f0-9]{64}", token):
        raise DomainError(400, "MALFORMED_REQUEST", "导出预览令牌无效")
    encoded, signature = token.split(".")
    if not hmac.compare_digest(signature, hmac.new(secret, encoded.encode("ascii"), sha256).hexdigest()):
        raise DomainError(409, "PREVIEW_CHANGED", "请重新预览并确认导出范围")
    return json.loads(base64.urlsafe_b64decode(encoded))


@router.post("/preview")
def preview(body: ExportFilters, request: Request, engine: Engine,
            time_zone: Annotated[str, Query(min_length=1, max_length=100)]):
    zone = parse_zone(time_zone)
    filters = body.model_copy(update={"q": body.q.strip()})
    with engine.connect() as connection:
        _, fingerprint, total = collect_export(connection, filters, zone)
    expires = (datetime.now(UTC) + timedelta(minutes=5)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    scope = engine.get_execution_options()
    token = sign(request.app.state.export_secret, [scope["owner_id"], scope["auth_epoch"], filters.model_dump(), time_zone, fingerprint, total, expires])
    return {"token": token, "total": total, "expires_at": expires, "columns": COLUMNS}


@router.post("/download")
def download(body: ExportConfirm, request: Request, engine: Engine):
    scope = engine.get_execution_options()
    claims = verify(request.app.state.export_secret, body.token)
    if len(claims) != 7 or claims[:2] != [scope["owner_id"], scope["auth_epoch"]]:
        raise DomainError(409, "PREVIEW_CHANGED", "请重新预览并确认导出范围")
    _, _, filters, zone, expected, count, expires = claims
    if expires <= utc_now():
        raise DomainError(410, "PREVIEW_EXPIRED", "预览已过期，请重新确认")
    with engine.connect() as connection:
        data, fingerprint, total = collect_export(connection, ExportFilters.model_validate(filters), parse_zone(zone))
    if (fingerprint, total) != (expected, count):
        raise DomainError(409, "PREVIEW_CHANGED", "导出范围或内容已变化，请重新确认")
    if total == 0:
        raise DomainError(422, "VALIDATION_ERROR", "当前筛选没有可导出的岗位")
    filename = datetime.now(UTC).astimezone(parse_zone(zone)).strftime("career-tracker-jobs-%Y%m%d-%H%M%S.csv")
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
