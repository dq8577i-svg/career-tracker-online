from sqlalchemy import or_, select

from src.app.errors import DomainError
from src.infrastructure.database.tables import history, interview, job, owner
from src.modules.jobs.models import JobFilters
from src.modules.jobs.process_rules import TRANSITIONS, business_zone, chronology, no_later_than, record_event
from src.modules.jobs.service import list_jobs, require_active, require_version, row_by_id, update_row


def history_rows(connection, identifier):
    return connection.execute(select(history).where(history.c.job_id == identifier, history.c.owner_id == owner(connection))
                              .order_by(history.c.recorded_at.desc(), history.c.id.desc())).mappings().all()


def list_history(connection, identifier):
    row_by_id(connection, job, identifier)
    records = history_rows(connection, identifier)
    corrected = {row["corrects_id"] for row in records if row["kind"] == "CORRECTION"}
    return [{
        "id": row["id"], "kind": row["kind"], "from_status": row["from_status"], "to_status": row["to_status"],
        "occurred": {"timestamp": row["occurred_at"], "date": row["occurred_date"]},
        "recorded_at": row["recorded_at"], "reason": row["reason"] or row["basis_note"],
        "corrects_id": row["corrects_id"], "effective": row["id"] not in corrected,
    } for row in records]


def writable_job(connection, identifier, version):
    row = row_by_id(connection, job, identifier)
    require_version(row, version)
    require_active(row)
    return row


def change_state(connection, now, identifier, expected, values):
    row = writable_job(connection, identifier, expected)
    current, target = row["status"], values["target"]
    occurred_at = values["occurred_at"]
    zone = business_zone(values)
    channel, reason = values.get("application_channel"), values.get("reason")
    if current == target:
        return {"resource_id": identifier, "version": expected, "event_id": None}
    if target not in TRANSITIONS[current]:
        raise DomainError(409, "INVALID_TRANSITION", "此状态转换不允许")
    if target == "APPLIED" and not channel:
        raise DomainError(422, "VALIDATION_ERROR", "记录投递需要填写投递渠道")
    if target != "APPLIED" and channel:
        raise DomainError(422, "VALIDATION_ERROR", "请用投递操作记录投递渠道")
    if target in {"WITHDRAWN", "REJECTED"} and not reason:
        raise DomainError(422, "VALIDATION_ERROR", "请输入终止或撤回原因")
    chronology(occurred_at, None, now, zone)
    records = history_rows(connection, identifier)
    corrected = {record["corrects_id"] for record in records if record["kind"] == "CORRECTION"}
    if any(not no_later_than(record["occurred_at"], record["occurred_date"], occurred_at, None, zone)
           for record in records if record["id"] not in corrected):
        raise DomainError(422, "VALIDATION_ERROR", "时间早于已知有效历史")

    updates = {"status": target}
    if target == "APPLIED":
        updates.update(application_confirmed=1, applied_at=occurred_at, application_channel=channel,
                       application_recorded_at=now)
    result = update_row(connection, job, row, updates, "business_updated_at", now)
    result["event_id"] = record_event(
        connection, identifier, current, target, now, "NORMAL", occurred_at=occurred_at, reason=reason,
    )
    return result


def record_fact(connection, now, identifier, expected, values):
    row = writable_job(connection, identifier, expected)
    if row["status"] == "SAVED":
        raise DomainError(409, "INVALID_TRANSITION", "已收集岗位请使用记录投递操作")
    applied = values.get("applied") or {}
    at, date_only, channel = applied.get("timestamp"), applied.get("date"), values.get("channel")
    zone = business_zone(values)
    chronology(at, date_only, now, zone)
    existing_at, existing_date, existing_channel = row["applied_at"], row["applied_date"], row["application_channel"]
    time_conflict = ((at or date_only) and (existing_at or existing_date)
                     and (at, date_only) != (existing_at, existing_date))
    if time_conflict or (channel and existing_channel and channel != existing_channel):
        raise DomainError(409, "INVALID_TRANSITION", "补记只允许填写缺少的事实")
    records = history_rows(connection, identifier)
    corrected = {record["corrects_id"] for record in records if record["kind"] == "CORRECTION"}
    if any(not no_later_than(at, date_only, record["occurred_at"], record["occurred_date"], zone)
           for record in records if record["id"] not in corrected and record["to_status"] != "SAVED"):
        raise DomainError(422, "VALIDATION_ERROR", "填写的投递时间晚于已知进展")
    updates = {"application_confirmed": 1, "applied_at": at or existing_at,
               "applied_date": date_only or existing_date, "application_channel": channel or existing_channel}
    if any(row[key] != value for key, value in updates.items()):
        updates.update(application_basis=values["basis"], application_recorded_at=now)
    return update_row(connection, job, row, updates, "business_updated_at", now)


def correct_state(connection, now, identifier, expected, values):
    row = writable_job(connection, identifier, expected)
    records = history_rows(connection, identifier)
    current, target = row["status"], values["target"]
    event = records[0] if records else None
    if event is None or event["kind"] == "CORRECTION" or event["id"] != values["event_id"]:
        raise DomainError(409, "CORRECTION_DEPENDENCY", "只能纠正最近一条可纠正的状态事件")
    if current == target or (event["kind"] == "NORMAL" and target != event["from_status"]):
        raise DomainError(409, "CORRECTION_DEPENDENCY", "目标状态与原状态链不相容")
    if target == "SAVED" and row["application_confirmed"]:
        raise DomainError(409, "CORRECTION_DEPENDENCY", "已记录投递事实，需要保留")
    dependent = interview.c.basis_event_id == event["id"]
    if target in {"SAVED", "APPLIED"}:
        dependent = or_(dependent, interview.c.execution == "COMPLETED")
    if connection.execute(select(interview.c.id).where(
        interview.c.job_id == identifier, dependent,
    ).limit(1)).first():
        raise DomainError(409, "CORRECTION_DEPENDENCY", "已有面试事实或关联，无法纠正为此状态")
    result = update_row(connection, job, row, {"status": target}, "business_updated_at", now)
    result["event_id"] = record_event(
        connection, identifier, current, target, now, "CORRECTION",
        occurred_at=event["occurred_at"], occurred_date=event["occurred_date"],
        reason=values["reason"], corrects_id=event["id"],
    )
    return result


def read_pipeline(connection, status, page):
    statuses = [status] if status else TRANSITIONS
    return {"groups": [
        {"status": key, **list_jobs(connection, JobFilters(status=key, page=page if status else 1))}
        for key in statuses
    ]}
