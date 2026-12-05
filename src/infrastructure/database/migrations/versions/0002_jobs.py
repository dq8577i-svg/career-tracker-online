"""Create company, job, and transaction receipt tables."""

from alembic import op

revision = "0002_jobs"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE company (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 160 AND length(name) <= 160),
            industry TEXT CHECK(length(industry) <= 120),
            website TEXT CHECK(length(website) <= 2048),
            notes TEXT CHECK(length(notes) <= 4000),
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE job (
            id INTEGER PRIMARY KEY,
            company_id INTEGER NOT NULL REFERENCES company(id) ON DELETE RESTRICT,
            name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 200 AND length(name) <= 200),
            city TEXT CHECK(length(city) <= 100),
            source TEXT CHECK(length(source) <= 100),
            source_job_id TEXT CHECK(length(source_job_id) <= 255),
            source_url TEXT CHECK(length(source_url) <= 2048),
            canonical_job_url TEXT,
            jd TEXT CHECK(length(jd) <= 50000),
            salary_raw TEXT CHECK(length(salary_raw) <= 160),
            personal_notes TEXT CHECK(length(personal_notes) <= 4000),
            status TEXT NOT NULL DEFAULT 'SAVED' CHECK(status IN (
                'SAVED', 'APPLIED', 'INTERVIEWING', 'OFFER', 'ACCEPTED', 'REJECTED', 'WITHDRAWN'
            )),
            application_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(application_confirmed IN (0, 1)),
            applied_at TEXT,
            applied_date TEXT,
            application_channel TEXT CHECK(length(application_channel) <= 100),
            archived_at TEXT,
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            created_at TEXT NOT NULL,
            business_updated_at TEXT NOT NULL,
            CHECK(source_job_id IS NULL OR (source IS NOT NULL AND length(trim(source)) > 0)),
            CHECK(applied_at IS NULL OR applied_date IS NULL),
            CHECK(application_confirmed = 1 OR (
                applied_at IS NULL AND applied_date IS NULL AND application_channel IS NULL
            ))
        )
    """)
    op.execute("""
        CREATE TABLE operation_receipt (
            key TEXT PRIMARY KEY NOT NULL,
            fingerprint TEXT NOT NULL,
            http_status INTEGER NOT NULL CHECK(http_status BETWEEN 200 AND 299),
            resource_type TEXT NOT NULL CHECK(resource_type IN ('job', 'company', 'interview')),
            resource_id INTEGER,
            response_snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    op.execute("CREATE UNIQUE INDEX job_source_identity ON job(source, source_job_id) WHERE source_job_id IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX job_canonical_identity ON job(canonical_job_url) WHERE canonical_job_url IS NOT NULL")
    op.execute("CREATE INDEX job_company ON job(company_id)")
    op.execute("CREATE INDEX job_recent ON job(archived_at, business_updated_at DESC, id)")
    op.execute("CREATE INDEX job_status_recent ON job(archived_at, status, business_updated_at DESC, id)")
