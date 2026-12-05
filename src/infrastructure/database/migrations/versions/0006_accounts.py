"""Add persistent accounts, sessions, initialization and login failure records."""

import re

from alembic import op

revision = "0006_accounts"
down_revision = "0005_intake"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE user_account (
            id INTEGER PRIMARY KEY,
            username_key TEXT NOT NULL UNIQUE CHECK(
                length(username_key) BETWEEN 3 AND 32
                AND username_key NOT GLOB '*[^a-z0-9._-]*'
            ),
            password_hash TEXT NOT NULL CHECK(password_hash LIKE '$argon2id$%'),
            display_name TEXT CHECK(length(display_name) <= 80),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
            kind TEXT NOT NULL CHECK(kind IN ('PERSONAL','DEMO')),
            auth_epoch INTEGER NOT NULL DEFAULT 0 CHECK(auth_epoch >= 0),
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL CHECK(updated_at >= created_at)
        )
    """)
    op.execute("""
        CREATE TRIGGER account_kind_immutable BEFORE UPDATE OF kind ON user_account
        WHEN OLD.kind <> NEW.kind
        BEGIN SELECT RAISE(ABORT, 'account kind is immutable'); END
    """)
    op.execute("""
        CREATE TABLE auth_session (
            digest TEXT PRIMARY KEY NOT NULL CHECK(length(digest) = 64),
            user_id INTEGER NOT NULL REFERENCES user_account(id) ON DELETE RESTRICT,
            auth_epoch INTEGER NOT NULL CHECK(auth_epoch >= 0),
            issued_at INTEGER NOT NULL,
            idle_until INTEGER NOT NULL,
            absolute_until INTEGER NOT NULL,
            revoked_at INTEGER,
            CHECK(issued_at < absolute_until AND idle_until BETWEEN issued_at AND absolute_until)
        )
    """)
    op.execute("CREATE INDEX session_user ON auth_session(user_id)")
    op.execute("CREATE INDEX session_expiry ON auth_session(absolute_until)")
    op.execute("""
        CREATE TABLE local_bootstrap (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            digest TEXT NOT NULL CHECK(length(digest) = 64),
            expires_at INTEGER NOT NULL,
            consumed_at INTEGER
        )
    """)
    op.execute("""
        CREATE TABLE auth_failure (
            id INTEGER PRIMARY KEY,
            account_key TEXT NOT NULL CHECK(length(account_key) = 64),
            source_key TEXT NOT NULL CHECK(length(source_key) = 64),
            occurred_at INTEGER NOT NULL
        )
    """)
    op.execute("CREATE INDEX failure_account_recent ON auth_failure(account_key, occurred_at)")
    op.execute("CREATE INDEX failure_source_recent ON auth_failure(source_key, occurred_at)")
    op.execute("CREATE INDEX failure_expiry ON auth_failure(occurred_at)")
    scope_business_tables()


BUSINESS = ("company", "job", "status_history", "interview", "operation_receipt")
SCOPE_CONSTRAINTS = {
    "company": "UNIQUE(owner_id, id)",
    "job": "UNIQUE(owner_id, id), FOREIGN KEY(owner_id, company_id) REFERENCES company(owner_id, id) ON DELETE RESTRICT",
    "status_history": "UNIQUE(owner_id, job_id, id), FOREIGN KEY(owner_id, job_id) REFERENCES job(owner_id, id) ON DELETE RESTRICT, FOREIGN KEY(owner_id, job_id, corrects_id) REFERENCES status_history(owner_id, job_id, id) ON DELETE RESTRICT",
    "interview": "FOREIGN KEY(owner_id, job_id) REFERENCES job(owner_id, id) ON DELETE RESTRICT, FOREIGN KEY(owner_id, job_id, basis_event_id) REFERENCES status_history(owner_id, job_id, id) ON DELETE RESTRICT",
    "operation_receipt": "PRIMARY KEY(owner_id, key)",
}


def scope_business_tables():
    connection = op.get_bind()
    table_sql = dict(connection.exec_driver_sql(
        "SELECT name, sql FROM sqlite_schema WHERE type='table' AND name <> 'alembic_version'"
    ).all())
    indexes = connection.exec_driver_sql(
        "SELECT tbl_name, sql FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL"
    ).all()
    triggers = connection.exec_driver_sql("SELECT tbl_name FROM sqlite_schema WHERE type='trigger'").scalars()
    if any(table in BUSINESS for table in triggers):
        raise RuntimeError("旧业务表有未登记的触发器，须先审查迁移")
    legacy = op.get_context().config.attributes.get("legacy_account")
    has_rows = any(connection.exec_driver_sql(f"SELECT 1 FROM {name} LIMIT 1").first() for name in BUSINESS)
    if has_rows and legacy is None:
        raise RuntimeError("旧数据迁移必须显式指定个人账户")
    if has_rows:
        connection.exec_driver_sql(
            "INSERT INTO user_account(id, username_key, password_hash, kind, created_at, updated_at) "
            "VALUES (1, ?, ?, 'PERSONAL', ?, ?)", legacy,
        )
    op.execute("""
        CREATE TABLE legacy_operation_receipt (
            owner_id INTEGER NOT NULL REFERENCES user_account(id) ON DELETE RESTRICT,
            key TEXT NOT NULL, fingerprint TEXT NOT NULL, http_status INTEGER NOT NULL,
            resource_type TEXT NOT NULL, resource_id INTEGER, response_snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL, confirmation_digest TEXT, PRIMARY KEY(owner_id,key)
        )
    """)
    op.execute("INSERT INTO legacy_operation_receipt SELECT 1, operation_receipt.* FROM operation_receipt")
    for name in BUSINESS:
        sql = table_sql[name]
        head, body = sql.split("(", 1)
        body = body[:body.rfind(")")]
        if name == "operation_receipt":
            body = body.replace("key TEXT PRIMARY KEY NOT NULL", "key TEXT NOT NULL", 1)
        definition = body + ", " + SCOPE_CONSTRAINTS[name]
        for parent in BUSINESS:
            definition = re.sub(rf"REFERENCES {parent}\(", f"REFERENCES {parent}_scoped(", definition)
        op.execute(f"{head.rstrip()}_scoped (owner_id INTEGER NOT NULL REFERENCES user_account(id) ON DELETE RESTRICT, {definition})")
        if name != "operation_receipt":
            op.execute(f"INSERT INTO {name}_scoped SELECT 1, {name}.* FROM {name}")
    op.execute("DROP TABLE interview")
    op.execute("DELETE FROM status_history WHERE corrects_id IS NOT NULL")
    for name in ("status_history", "job", "company", "operation_receipt"):
        op.execute(f"DROP TABLE {name}")
    for name in BUSINESS:
        op.execute(f"ALTER TABLE {name}_scoped RENAME TO {name}")
        op.execute(f"""
            CREATE TRIGGER {name}_owner_immutable BEFORE UPDATE OF owner_id ON {name}
            WHEN OLD.owner_id <> NEW.owner_id
            BEGIN SELECT RAISE(ABORT, 'owner is immutable'); END
        """)
    for table, sql in indexes:
        if table in BUSINESS:
            scoped = sql.replace(f" ON {table}(", f" ON {table}(owner_id, ", 1)
            if scoped == sql:
                raise RuntimeError("旧业务索引需要明确归属迁移规则")
            op.execute(scoped)
