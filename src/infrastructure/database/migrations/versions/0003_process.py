"""Persist status history and historical application evidence."""

from alembic import op

revision = "0003_process"
down_revision = "0002_jobs"
branch_labels = None
depends_on = None

_STATES = "'SAVED','APPLIED','INTERVIEWING','OFFER','ACCEPTED','REJECTED','WITHDRAWN'"


def upgrade():
    op.execute("ALTER TABLE job ADD COLUMN application_basis TEXT CHECK(length(application_basis) <= 1000)")
    op.execute("ALTER TABLE job ADD COLUMN application_recorded_at TEXT")
    op.execute(f"""
        CREATE TABLE status_history (
            id INTEGER PRIMARY KEY,
            job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE RESTRICT,
            kind TEXT NOT NULL CHECK(kind IN ('NORMAL','INITIAL','CORRECTION')),
            from_status TEXT CHECK(from_status IN ({_STATES})),
            to_status TEXT NOT NULL CHECK(to_status IN ({_STATES})),
            occurred_at TEXT,
            occurred_date TEXT,
            recorded_at TEXT NOT NULL,
            reason TEXT CHECK(length(reason) <= 1000),
            corrects_id INTEGER UNIQUE,
            basis_note TEXT CHECK(length(basis_note) <= 1000),
            UNIQUE(job_id, id),
            FOREIGN KEY (job_id, corrects_id) REFERENCES status_history(job_id, id) ON DELETE RESTRICT,
            CHECK((kind = 'INITIAL') = (from_status IS NULL)),
            CHECK(occurred_at IS NULL OR occurred_date IS NULL),
            CHECK(kind != 'NORMAL' OR occurred_at IS NOT NULL),
            CHECK((kind = 'CORRECTION') = (corrects_id IS NOT NULL)),
            CHECK(kind != 'CORRECTION' OR (corrects_id != id AND reason IS NOT NULL AND length(trim(reason)) > 0))
        )
    """)
    op.execute("CREATE INDEX history_recent ON status_history(job_id, recorded_at DESC, id)")
    op.execute("""
        CREATE TABLE interview (
            id INTEGER PRIMARY KEY,
            job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE RESTRICT,
            round INTEGER NOT NULL CHECK(round BETWEEN 1 AND 999),
            scheduled_at TEXT,
            actual_at TEXT,
            execution TEXT NOT NULL DEFAULT 'SCHEDULED' CHECK(execution IN ('SCHEDULED','COMPLETED','CANCELLED')),
            result TEXT,
            questions TEXT CHECK(length(questions) <= 10000),
            review TEXT CHECK(length(review) <= 10000),
            cancelled_at TEXT,
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            basis_event_id INTEGER,
            FOREIGN KEY (job_id, basis_event_id) REFERENCES status_history(job_id, id) ON DELETE RESTRICT,
            CHECK((execution = 'COMPLETED') = (actual_at IS NOT NULL)),
            CHECK((execution = 'CANCELLED') = (cancelled_at IS NOT NULL)),
            CHECK((execution = 'COMPLETED') = (result IS NOT NULL)),
            CHECK(result IN ('PENDING','PASSED','FAILED'))
        )
    """)
    op.execute("CREATE INDEX interview_job ON interview(job_id, round, id)")
    op.execute("CREATE INDEX interview_schedule ON interview(execution, scheduled_at, id)")
