from sqlalchemy import column, table

company = table("company", *map(column, (
    "id", "name", "industry", "website", "notes", "version", "created_at", "updated_at", "owner_id",
)))
job = table("job", *map(column, (
    "id", "company_id", "name", "city", "source", "source_job_id", "source_url",
    "canonical_job_url", "jd", "salary_raw", "personal_notes", "status", "application_confirmed",
    "applied_at", "applied_date", "application_channel", "archived_at", "version", "created_at",
    "business_updated_at",
    "application_basis", "application_recorded_at",
    "intake_raw_text", "salary_min", "salary_max", "salary_currency", "salary_period", "salary_months", "salary_type", "owner_id",
)))
receipt = table("operation_receipt", *map(column, (
    "key", "fingerprint", "http_status", "resource_type", "resource_id", "response_snapshot", "created_at",
    "confirmation_digest", "owner_id",
)))
history = table("status_history", *map(column, (
    "id", "job_id", "kind", "from_status", "to_status", "occurred_at", "occurred_date",
    "recorded_at", "reason", "corrects_id", "basis_note", "owner_id",
)))
interview = table("interview", *map(column, (
    "id", "job_id", "round", "scheduled_at", "actual_at", "execution", "result", "questions",
    "review", "cancelled_at", "version", "created_at", "updated_at", "basis_event_id", "owner_id",
)))


def owner(connection):
    return connection.get_execution_options()["owner_id"]
