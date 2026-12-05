import sqlite3

from alembic import command
import pytest
from sqlalchemy.exc import IntegrityError

from src.infrastructure.database import runtime


def upgrade(connection, revision, legacy_account=None):
    config = runtime.migration_config()
    config.attributes.update(connection=connection, legacy_account=legacy_account)
    command.upgrade(config, revision)


def test_account_scope_preserves_old_rows_and_rejects_cross_account_links(tmp_path):
    path = tmp_path / 'candidate.sqlite3'
    path.touch()
    engine = runtime.make_engine(path)
    with runtime.write_transaction(engine) as connection:
        upgrade(connection, '0005_intake')
        connection.exec_driver_sql("INSERT INTO company(id,name,created_at,updated_at) VALUES (1,'示例','t','t')")
        connection.exec_driver_sql("INSERT INTO job(id,company_id,name,source,source_job_id,created_at,business_updated_at) VALUES (4,1,'示例','board','key','t','t')")
    with pytest.raises(RuntimeError, match='显式指定'):
        with runtime.write_transaction(engine) as connection:
            upgrade(connection, 'head')
    with runtime.write_transaction(engine) as connection:
        assert connection.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() == '0005_intake'
        upgrade(connection, 'head', ('first', '$argon2id$synthetic-unusable', 1, 1))
        assert connection.exec_driver_sql('SELECT owner_id,id FROM job').one() == (1, 4)
        connection.exec_driver_sql("INSERT INTO user_account(id,username_key,password_hash,kind,created_at,updated_at) VALUES (2,'second','$argon2id$synthetic-unusable','PERSONAL',1,1)")
        with pytest.raises(IntegrityError) as failure:
            connection.exec_driver_sql("INSERT INTO job(owner_id,company_id,name,created_at,business_updated_at) VALUES (2,1,'禁止','t','t')")
        assert isinstance(failure.value.orig, sqlite3.IntegrityError)
        connection.exec_driver_sql("INSERT INTO company(owner_id,id,name,created_at,updated_at) VALUES (2,2,'示例','t','t')")
        connection.exec_driver_sql("INSERT INTO job(owner_id,company_id,name,source,source_job_id,created_at,business_updated_at) VALUES (2,2,'示例','board','key','t','t')")
        assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
    engine.dispose()


def test_migration_rejects_old_index_drift(tmp_path):
    path = runtime.database_path(tmp_path)
    path.touch()
    engine = runtime.make_engine(path)
    with runtime.write_transaction(engine) as connection:
        upgrade(connection, '0005_intake')
        connection.exec_driver_sql('DROP INDEX job_source_identity')
    engine.dispose()
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match='结构'):
        runtime.migrate(tmp_path, initialize=False)
    assert path.read_bytes() == before
