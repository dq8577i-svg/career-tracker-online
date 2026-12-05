from datetime import datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from src.app.timezones import parse_zone
from src.infrastructure.database.operations import utc_now
from src.infrastructure.database.tables import company, interview, job, owner
from src.modules.jobs.models import JobFilters
from src.modules.jobs.process_rules import TRANSITIONS, timestamp
from src.modules.jobs.routes import Engine
from src.modules.jobs.service import list_jobs


router = APIRouter(prefix="/api/v1")


def snapshot(connection, zone, now):
    local_day = datetime.fromisoformat(now).astimezone(zone).date()
    cutoff = timestamp(datetime.combine(local_day + timedelta(days=7), time.min, zone).isoformat())
    active = job.c.archived_at.is_(None) & (job.c.owner_id == owner(connection))
    status_count = dict(connection.execute(select(job.c.status, func.count())
                                          .where(active).group_by(job.c.status)).all())
    applied = connection.scalar(select(func.count()).select_from(job)
                                .where(active, job.c.application_confirmed == 1))
    joined = interview.join(job, interview.c.job_id == job.c.id)
    completed = connection.scalar(select(func.count()).select_from(joined)
                                  .where(active, interview.c.execution == "COMPLETED"))
    upcoming = connection.execute(select(
        interview.c.id, interview.c.job_id, job.c.name.label("job_name"),
        company.c.name.label("company_name"), interview.c.round, interview.c.scheduled_at,
    ).select_from(joined.join(company, company.c.id == job.c.company_id)).where(
        active, interview.c.execution == "SCHEDULED", interview.c.scheduled_at >= now,
        interview.c.scheduled_at < cutoff,
    ).order_by(interview.c.scheduled_at, interview.c.id)).mappings()
    return {
        "snapshot_at": now, "total": sum(status_count.values()), "applied": applied,
        "interviewing": status_count.get("INTERVIEWING", 0), "offers": status_count.get("OFFER", 0),
        "completed_interviews": completed,
        "distribution": [{"status": stage, "total": status_count.get(stage, 0)} for stage in TRANSITIONS],
        "upcoming": [dict(row) for row in upcoming],
        "recent": list_jobs(connection, JobFilters())["items"][:10],
    }


@router.get("/dashboard")
def dashboard(engine: Engine, time_zone: Annotated[str, Query(min_length=1, max_length=100)]):
    zone = parse_zone(time_zone)
    with engine.begin() as connection:
        return snapshot(connection, zone, utc_now())
