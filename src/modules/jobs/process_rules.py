from datetime import UTC, date, datetime

from src.app.errors import DomainError
from src.app.timezones import parse_zone
from src.infrastructure.database.tables import history, owner


TRANSITIONS = {
    "SAVED": ("APPLIED", "WITHDRAWN"),
    "APPLIED": ("INTERVIEWING", "OFFER", "REJECTED", "WITHDRAWN"),
    "INTERVIEWING": ("OFFER", "REJECTED", "WITHDRAWN"),
    "OFFER": ("ACCEPTED", "REJECTED", "WITHDRAWN"),
    "ACCEPTED": (),
    "REJECTED": (),
    "WITHDRAWN": (),
}


def timestamp(value):
    if not isinstance(value, str) or len(value) < 20 or value[10] not in "Tt":
        raise ValueError("需要带时区的日期时间")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("时间必须包含时区偏移")
    return parsed.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


DEFAULT_BUSINESS_TIME_ZONE = "Asia/Shanghai"


def business_zone(values):
    return parse_zone(values.get("time_zone", DEFAULT_BUSINESS_TIME_ZONE))


def local_date(value, zone):
    return datetime.fromisoformat(value).astimezone(zone).date().isoformat()


def precise_date(value):
    if not isinstance(value, str) or len(value) != 10 or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期必须为 YYYY-MM-DD")
    return value


def chronology(at, date_only, now, zone=None):
    if (at and at > now) or (date_only and date_only > local_date(now, zone if zone is not None else business_zone({}))):
        raise DomainError(422, "VALIDATION_ERROR", "业务发生时间不能晚于当前时间")


def no_later_than(at, date_only, event_at, event_date, zone):
    if at and event_at:
        return at <= event_at
    first_day = local_date(at, zone) if at else date_only
    last_day = local_date(event_at, zone) if event_at else event_date
    return not first_day or not last_day or first_day <= last_day


def record_event(connection, identifier, from_status, to_status, now, kind, **values):
    return connection.execute(history.insert().values(
        job_id=identifier, owner_id=owner(connection), from_status=from_status, to_status=to_status,
        recorded_at=now, kind=kind, **values,
    ).returning(history.c.id)).scalar_one()


def initial_fields(initial, now):
    occurred = initial.get("occurred") or {}
    occurred_at, occurred_date = occurred.get("timestamp"), occurred.get("date")
    applied = initial.get("applied") or {}
    applied_at, applied_date = applied.get("timestamp"), applied.get("date")
    confirmed = initial.get("application_confirmed", False)
    channel = initial.get("channel")
    state = initial["status"]
    zone = business_zone(initial)
    chronology(occurred_at, occurred_date, now, zone)
    chronology(applied_at, applied_date, now, zone)
    if not no_later_than(applied_at, applied_date, occurred_at, occurred_date, zone):
        raise DomainError(422, "VALIDATION_ERROR", "投递事实晚于已知状态发生时间")
    if (not confirmed and (applied_at or applied_date or channel)) or (confirmed and state == "SAVED"):
        raise DomainError(422, "VALIDATION_ERROR", "投递事实与所选状态不相容")
    return {
        "status": state, "application_confirmed": int(confirmed),
        "applied_at": applied_at, "applied_date": applied_date, "application_channel": channel,
    }, {
        "occurred_at": occurred_at, "occurred_date": occurred_date, "basis_note": initial["basis"],
    }
