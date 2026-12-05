from sqlalchemy import func, or_, select

from src.app.errors import DomainError
from src.infrastructure.database.runtime import normalized_name
from src.infrastructure.database.tables import company, job, owner, receipt
from src.modules.jobs.confirmation import confirmation_digest
from src.modules.jobs.process_rules import initial_fields, record_event


COMPANY_FIELDS = ("id", "name", "industry", "website", "notes", "version")
JOB_SUMMARY_FIELDS = (
    "id", "company_id", "name", "city", "source", "status", "archived_at",
    "business_updated_at", "version", "salary_raw",
)
ORDERING = {
    "updated_desc": job.c.business_updated_at.desc(),
    "created_desc": job.c.created_at.desc(),
    "name_asc": job.c.name.collate("NOCASE").asc(),
}


def row_by_id(connection, table, identifier):
    row = connection.execute(select(table).where(table.c.id == identifier, table.c.owner_id == owner(connection))).mappings().one_or_none()
    if row is None:
        raise DomainError(404, "NOT_FOUND", "找不到该记录")
    return row


def require_version(row, expected):
    if row["version"] != expected:
        raise DomainError(412, "VERSION_CONFLICT", "记录已有更新，请重新读取后确认")


def require_active(row):
    if row["archived_at"] is not None:
        raise DomainError(409, "ARCHIVED", "该岗位已归档，请先恢复")


def company_output(row):
    return {key: row[key] for key in COMPANY_FIELDS}


def list_companies(connection, q, limit):
    key = func.normalized_name(company.c.name)
    count = select(func.count()).where(job.c.company_id == company.c.id).scalar_subquery()
    statement = select(*company.c, count.label("job_count")).where(company.c.owner_id == owner(connection)).limit(limit)
    if q:
        needle = normalized_name(q)
        statement = statement.where(key.contains(needle, autoescape=True)).order_by((key == needle).desc())
    return [dict(company_output(row), job_count=row["job_count"],
                 exact_name_match=bool(q and normalized_name(q) == normalized_name(row["name"])))
            for row in connection.execute(statement.order_by(key, company.c.id)).mappings()]


def duplicate_companies(connection):
    key = func.normalized_name(company.c.name)
    owned = company.c.owner_id == owner(connection)
    duplicate = select(key).where(owned).group_by(key).having(func.count() > 1)
    rows = connection.execute(select(key.label("group_name"), company.c.id, company.c.name, company.c.industry)
                              .where(owned, key.in_(duplicate)).order_by(key, company.c.id)).mappings()
    groups = {}
    for row in rows:
        groups.setdefault(row["group_name"], []).append({
            field: row[field] for field in ("id", "name", "industry")
        })
    return list(groups.values())


def edit_company(connection, now, identifier, expected, values):
    row = row_by_id(connection, company, identifier)
    require_version(row, expected)
    return update_row(connection, company, row, values, "updated_at", now)


def job_query_scope(connection, filters):
    joined = job.join(company, job.c.company_id == company.c.id)
    conditions = [job.c.owner_id == owner(connection)]
    if filters.archive == "active":
        conditions.append(job.c.archived_at.is_(None))
    elif filters.archive == "archived":
        conditions.append(job.c.archived_at.is_not(None))
    if filters.q.strip():
        needle = filters.q.strip()
        conditions.append(or_(
            job.c.name.icontains(needle, autoescape=True),
            company.c.name.icontains(needle, autoescape=True),
        ))
    for attribute in ("city", "source"):
        value = getattr(filters, attribute)
        if getattr(filters, f"{attribute}_missing"):
            conditions.append(job.c[attribute].is_(None))
        elif value is not None:
            conditions.append(job.c[attribute] == value)
    if filters.status is not None:
        conditions.append(job.c.status == filters.status)
    ordering = ORDERING[filters.sort]
    if filters.sort == "name_asc" and connection.dialect.name == "postgresql":
        ordering = func.translate(job.c.name, "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz").collate("C").asc()
    return joined, conditions, (ordering, job.c.id)


def list_jobs(connection, filters):
    joined, conditions, ordering = job_query_scope(connection, filters)
    total = connection.execute(select(func.count()).select_from(joined).where(*conditions)).scalar_one()
    columns = [job.c[key] for key in JOB_SUMMARY_FIELDS]
    rows = connection.execute(
        select(*columns, company.c.name.label("company_name")).select_from(joined).where(*conditions)
        .order_by(*ordering)
        .offset((filters.page - 1) * filters.page_size).limit(filters.page_size)
    ).mappings()
    return {"items": [dict(row) for row in rows], "total": total, "page": filters.page, "page_size": filters.page_size}


def get_job(connection, identifier):
    row = row_by_id(connection, job, identifier)
    employer = company_output(row_by_id(connection, company, row["company_id"]))
    output = {key: row[key] for key in JOB_SUMMARY_FIELDS}
    output.update({key: row[key] for key in (
        "created_at", "jd", "source_url", "source_job_id", "application_channel", "personal_notes", "intake_raw_text",
    )})
    salary = {field: row["salary_" + field] for field in SALARY_FIELDS} if row["salary_type"] else None
    if salary:
        for key in ("min", "max"):
            salary[key] = str(salary[key]) if salary[key] is not None else None
    return dict(output, company=employer, company_name=employer["name"], salary=salary,
                application_confirmed=bool(row["application_confirmed"]),
                applied={"timestamp": row["applied_at"], "date": row["applied_date"]})


def check_identity(connection, values, company_name, new_company, confirmation, draft, exclude_id=None):
    source, source_id = values.get("source"), values.get("source_job_id")
    if source_id and not source:
        raise DomainError(422, "VALIDATION_ERROR", "填写来源岗位 ID 时需要填写来源")
    base = select(job.c.id, job.c.archived_at, job.c.name, company.c.name.label("company_name"),
                  job.c.city, job.c.salary_raw, job.c.status, job.c.created_at).select_from(
        job.join(company, job.c.company_id == company.c.id)
    ).where(job.c.owner_id == owner(connection)).order_by(job.c.id)
    if exclude_id is not None:
        base = base.where(job.c.id != exclude_id)

    if source_id:
        row = connection.execute(base.where(job.c.source == source, job.c.source_job_id == source_id)).first()
        if row:
            raise DomainError(
                409, "DUPLICATE_JOB", "相同来源和岗位 ID 已存在",
                duplicate={"id": row.id, "archived": row.archived_at is not None},
            )

    company_key = func.normalized_name(company.c.name) == normalized_name(company_name)
    matches = [
        {"id": row.id, "name": row.name, "company_name": row.company_name, "archived": row.archived_at is not None,
         "city": row.city, "salary_raw": row.salary_raw, "status": row.status, "created_at": row.created_at}
        for row in connection.execute(base.where(company_key, func.normalized_name(job.c.name) == normalized_name(values["name"])))
    ]
    companies = [dict(row) for row in connection.execute(
        select(company.c.id, company.c.name, company.c.industry, company.c.website)
        .where(company_key, company.c.owner_id == owner(connection)).order_by(company.c.id)
    ).mappings()] if new_company else []
    company_ids = [row["id"] for row in companies]
    acknowledged = draft.get("acknowledged_company_ids")
    company_risk = company_ids != sorted(acknowledged or [])
    if not (matches or company_risk or confirmation.confirmed or confirmation.token):
        return
    rejection = confirmation.rejection(draft, matches, companies)
    if rejection is None:
        consumed = connection.scalar(select(receipt.c.key).where(
            receipt.c.confirmation_digest == confirmation_digest(confirmation.token), receipt.c.owner_id == owner(connection),
        ))
        if consumed:
            rejection = "本次确认已使用，请重新确认"
    if rejection:
        code = "POSSIBLE_DUPLICATE" if matches or not company_risk else "CONFIRM_NEW_COMPANY"
        message = rejection if code != "CONFIRM_NEW_COMPANY" else "同名公司需要核对，确认后可新建独立公司"
        raise DomainError(409, code, message,
                          duplicate_confirmation=confirmation.issue(draft, matches, companies))


SALARY_FIELDS = ("min", "max", "currency", "period", "months", "type")


def expand_salary(values):
    if "salary" not in values:
        return
    salary = values.pop("salary") or {}
    for key in SALARY_FIELDS:
        value = salary.get(key)
        values["salary_" + key] = int(value) if key in {"min", "max"} and value is not None else value


def create_job(connection, now, values, confirmation):
    draft = duplicate_draft(values)
    values = dict(draft)
    initial = values.pop("initial", None)
    company_id = values.pop("company_id", None)
    new_company = values.pop("new_company", None)
    values.pop("acknowledged_company_ids", None)
    employer = row_by_id(connection, company, company_id) if company_id is not None else new_company
    check_identity(connection, values, employer["name"], new_company, confirmation, draft)
    expand_salary(values)
    event_values = None
    if initial is not None:
        job_values, event_values = initial_fields(initial, now)
        values.update(job_values)
    if company_id is None:
        company_id = connection.execute(
            company.insert().values(**new_company, owner_id=owner(connection), created_at=now, updated_at=now).returning(company.c.id)
        ).scalar_one()
    identifier = connection.execute(
        job.insert().values(**values, company_id=company_id, owner_id=owner(connection), created_at=now, business_updated_at=now).returning(job.c.id)
    ).scalar_one()
    result = {"resource_id": identifier, "version": 1}
    if event_values is not None:
        result["event_id"] = record_event(connection, identifier, None, values["status"], now, "INITIAL", **event_values)
    return result


def update_row(connection, table, row, values, time_field, now):
    if all(row[key] == value for key, value in values.items()):
        return {"resource_id": row["id"], "version": row["version"]}
    updates = {**values, "version": row["version"] + 1}
    if time_field is not None:
        updates[time_field] = now
    result = connection.execute(table.update().where(
        table.c.id == row["id"], table.c.version == row["version"], table.c.owner_id == owner(connection),
    ).values(**updates).returning(table.c.version)).scalar_one_or_none()
    if result is None:
        raise DomainError(412, "VERSION_CONFLICT", "记录已有更新，请重新读取后确认")
    return {"resource_id": row["id"], "version": result}


def duplicate_draft(values):
    return {key: value for key, value in values.items()
            if key not in {"confirm_possible_duplicate", "duplicate_confirmation_token"}}


def edit_job(connection, now, identifier, expected, values, confirmation):
    row = row_by_id(connection, job, identifier)
    require_version(row, expected)
    require_active(row)
    values = duplicate_draft(values)
    identity = ("name", "source", "source_job_id")
    if confirmation.confirmed or confirmation.token or any(key in values and values[key] != row[key] for key in identity):
        effective = {key: values.get(key, row[key]) for key in identity}
        employer = row_by_id(connection, company, row["company_id"])
        check_identity(connection, effective, employer["name"], False, confirmation, values, exclude_id=identifier)
    expand_salary(values)
    return update_row(connection, job, row, values, "business_updated_at", now)


def archive_job(connection, now, identifier, expected, archive):
    row = row_by_id(connection, job, identifier)
    require_version(row, expected)
    if archive == (row["archived_at"] is not None):
        return {"resource_id": identifier, "version": expected}
    return update_row(connection, job, row, {"archived_at": now if archive else None}, None, now)
