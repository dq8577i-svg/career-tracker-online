from contextlib import closing
import sqlite3

from src.infrastructure.database import runtime


def test_existing_0002_rows_survive_0003_migration(tmp_path):
    database = tmp_path / runtime.DB_NAME
    database.touch()
    engine = runtime.make_engine(database)
    with runtime.write_transaction(engine) as connection:
        config = runtime.migration_config()
        config.attributes["connection"] = connection
        runtime.command.upgrade(config, "0002_jobs")
        connection.exec_driver_sql("INSERT INTO company (id,name,created_at,updated_at) VALUES(1,?,?,?)",
                                   ("合成原公司", "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00.000Z"))
        connection.exec_driver_sql("""INSERT INTO job (id, company_id, name, jd, created_at, business_updated_at)
                                      VALUES (1,1,?,?,?,?)""", ("合成旧岗位", "旧 JD",
                                                                 "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00.000Z"))
        connection.exec_driver_sql("""INSERT INTO operation_receipt
            (key,fingerprint,http_status,resource_type,resource_id,response_snapshot,created_at)
            VALUES ('synthetic','old',201,'job',1,'{}','2026-01-01T00:00:00.000Z')""")
    runtime.migrate(tmp_path, initialize=False, legacy_account=('imported', '$argon2id$synthetic-unusable', 1, 1))
    backup, = tmp_path.glob("pre-upgrade-*.sqlite3")
    for target, version in ((database, "0007_demo_seed"), (backup, "0002_jobs")):
        with closing(sqlite3.connect(target)) as connection:
            assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (version,)
            assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert not connection.execute("PRAGMA foreign_key_check").fetchall()
            assert connection.execute("SELECT name,jd FROM job").fetchall() == [("合成旧岗位", "旧 JD")]
            receipt_table = "legacy_operation_receipt" if target == database else "operation_receipt"
            assert connection.execute(f"SELECT key FROM {receipt_table}").fetchall() == [("synthetic",)]
            if target == database:
                assert connection.execute("SELECT confirmation_digest FROM legacy_operation_receipt").fetchall() == [(None,)]
                assert connection.execute("SELECT intake_raw_text,salary_min,salary_type FROM job").fetchall() == [(None, None, None)]
