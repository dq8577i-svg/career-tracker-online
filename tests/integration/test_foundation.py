from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import sqlite3
import subprocess
import sys
from threading import Event
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError

from src.app.server import create_app
from src.infrastructure.database import runtime


def run_cli(action, directory):
    return subprocess.run(
        [sys.executable, "-m", "src.app", action, "--data-dir", str(directory), "--isolated"],
        capture_output=True,
        timeout=15,
    )


def test_explicit_initialization_and_repeated_migration(tmp_path):
    directory = tmp_path / "instance"
    path = directory / runtime.DB_NAME
    assert run_cli("serve", directory).returncode == 3
    assert run_cli("migrate", directory).returncode == 1
    assert not directory.exists()

    assert run_cli("init", directory).returncode == 0
    first = sha256(path.read_bytes()).digest()
    assert run_cli("migrate", directory).returncode == 0
    assert run_cli("init", directory).returncode == 1
    assert sha256(path.read_bytes()).digest() == first
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchall() == [
            (runtime.ScriptDirectory.from_config(runtime.migration_config()).get_current_head(),)
        ]


def test_old_fixture_migration_keeps_verified_backup_after_failure(tmp_path, monkeypatch):
    directory = tmp_path / "instance"
    directory.mkdir()
    path = directory / runtime.DB_NAME
    path.touch()
    original_upgrade = runtime.command.upgrade

    def fail_after_upgrade(config, target):
        original_upgrade(config, target)
        raise RuntimeError("injected migration failure")

    monkeypatch.setattr(runtime.command, "upgrade", fail_after_upgrade)
    with pytest.raises(RuntimeError, match="injected"):
        runtime.migrate(directory, initialize=False)
    backup, = directory.glob("pre-upgrade-*.sqlite3")
    for candidate in (path, backup):
        with closing(sqlite3.connect(candidate)) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not connection.execute("SELECT name FROM sqlite_schema").fetchall()

    monkeypatch.setattr(runtime.command, "upgrade", original_upgrade)
    assert runtime.migrate(directory, initialize=False) == "数据库迁移已完成"
    assert runtime.migrate(directory, initialize=False) == "数据库已是当前版本"


def test_file_connections_enforce_fk_and_wait_for_writer(tmp_path):
    runtime.migrate(tmp_path, initialize=True)
    engine = runtime.make_engine(runtime.database_path(tmp_path))
    with runtime.write_transaction(engine) as connection:
        connection.exec_driver_sql("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE child (id INTEGER REFERENCES parent(id))")
    with pytest.raises(IntegrityError), runtime.write_transaction(engine) as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 3000
        connection.exec_driver_sql("INSERT INTO child VALUES (77)")

    pending = Event()

    def second_write():
        pending.set()
        with runtime.write_transaction(engine) as connection:
            connection.exec_driver_sql("INSERT INTO child VALUES (77)")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with runtime.write_transaction(engine) as connection:
            connection.exec_driver_sql("INSERT INTO parent VALUES (77)")
            result = executor.submit(second_write)
            assert pending.wait(2)
            time.sleep(0.15)
            assert not result.done()
        result.result(timeout=5)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT id FROM child").scalars().all() == [77]


def test_isolated_path_and_startup_gate(tmp_path):
    with pytest.raises(ValueError):
        runtime.data_directory(None, isolated=True)
    with pytest.raises(ValueError):
        runtime.data_directory(tmp_path.anchor, isolated=True)
    directory = runtime.data_directory(str(tmp_path), isolated=True)
    path = runtime.database_path(directory)
    path.touch()
    app = create_app(directory, 8765)
    with pytest.raises(RuntimeError, match="版本"):
        with TestClient(app):
            pass
    runtime.migrate(directory, initialize=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        assert client.get("/api/health", headers={"Host": "testserver"}).status_code == 400
        with pytest.raises(RuntimeError, match="运行或维护"):
            runtime.migrate(directory, initialize=False)
