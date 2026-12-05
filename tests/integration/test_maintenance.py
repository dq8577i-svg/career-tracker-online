from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event
import time

import pytest

from src.infrastructure.database import runtime
from src.modules.maintenance import __main__ as maintenance
from test_jobs import seed_test_user


def run(*args):
    return subprocess.run([sys.executable, "-m", "src.modules.maintenance", *map(str, args)],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=30)


def test_active_wal_backup_manifest_and_isolated_restore(tmp_path):
    source_dir, backup_dir, target_dir = (tmp_path / name for name in ("live", "backups", "restored"))
    runtime.migrate(source_dir, initialize=True)
    seed_test_user(source_dir)
    source = runtime.database_path(source_dir)
    started, stop = Event(), Event()

    def writer():
        with closing(sqlite3.connect(source, timeout=3)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA wal_autocheckpoint=0")
            connection.execute("PRAGMA foreign_keys=ON")
            counter = 0
            while not stop.is_set():
                counter += 1
                with connection:
                    connection.execute("INSERT INTO company(owner_id,id,name,created_at,updated_at) VALUES (1,?,?,?,?)",
                                       (counter, "合成", "time", "time"))
                    connection.execute("INSERT INTO job(owner_id,id,company_id,name,created_at,business_updated_at) VALUES (1,?,?,?,?,?)",
                                       (counter, counter, "合成", "time", "time"))
                started.set()
                time.sleep(0.01)

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(writer)
        try:
            assert started.wait(4)
            assert Path(str(source) + "-wal").stat().st_size > 0
            with runtime.instance_lock(source_dir):
                result = run("backup", "--isolated", "--data-dir", source_dir, "--output", backup_dir)
            assert result.returncode == 0, result.stdout + result.stderr
        finally:
            stop.set()
            future.result(timeout=5)

    manifest, = backup_dir.glob("*.json")
    info, saved_db = maintenance.verify(manifest)
    assert info["counts"]["company"] == info["counts"]["job"] > 0
    assert run("verify", "--manifest", manifest).returncode == 0
    assert run("restore-isolated", "--manifest", manifest, "--target", target_dir).returncode == 1
    result = run("restore-isolated", "--manifest", manifest, "--target", target_dir, "--confirm")
    assert result.returncode == 0, result.stdout + result.stderr
    assert maintenance.digest(target_dir / runtime.DB_NAME) == maintenance.digest(saved_db)
    assert maintenance.inspect_database(target_dir / runtime.DB_NAME)[1] == info["counts"]


def test_corrupt_incompatible_and_alias_protection(tmp_path, monkeypatch):
    origin, output = tmp_path / "live", tmp_path / "backup"
    runtime.migrate(origin, initialize=True)
    before = maintenance.digest(origin / runtime.DB_NAME)
    record, manifest = maintenance.backup(origin, output)
    saved_db = manifest.with_suffix(".sqlite3")
    with pytest.raises(maintenance.MaintenanceError, match="独立"):
        maintenance.backup(origin, origin / "sub")
    with pytest.raises(maintenance.MaintenanceError, match="空目录"):
        maintenance.restore(manifest, origin / ".." / origin.name)
    with pytest.raises(maintenance.MaintenanceError, match="独立"):
        maintenance.restore(manifest, output / "child")
    manifest.write_text(json.dumps({**record, "schema_version": "other"}), encoding="utf-8")
    with pytest.raises(maintenance.MaintenanceError, match="版本"):
        maintenance.verify(manifest)
    manifest.write_text(json.dumps(record), encoding="utf-8")
    with saved_db.open("ab") as file:
        file.write(b"altered")
    denied = tmp_path / "not-created"
    with pytest.raises(maintenance.MaintenanceError, match="摘要"):
        maintenance.restore(manifest, denied)
    assert not denied.exists()
    assert before == maintenance.digest(origin / runtime.DB_NAME)


def test_backup_rejects_drift_with_unchanged_version_and_columns(tmp_path):
    origin, output = tmp_path / "source", tmp_path / "backup"
    runtime.migrate(origin, initialize=True)
    with closing(sqlite3.connect(origin / runtime.DB_NAME)) as connection:
        connection.execute("DROP INDEX job_source_identity")
    with pytest.raises(maintenance.MaintenanceError, match="结构"):
        maintenance.backup(origin, output)
    assert not list(output.iterdir())


def test_restore_discards_saved_session_and_bootstrap(tmp_path):
    origin, output, target = (tmp_path / name for name in ('source', 'backup', 'restore'))
    runtime.migrate(origin, initialize=True)
    seed_test_user(origin)
    engine = runtime.make_engine(runtime.database_path(origin))
    with runtime.write_transaction(engine) as connection:
        connection.exec_driver_sql("INSERT INTO auth_session VALUES (?,1,0,1,2,3,NULL)", ('a' * 64,))
        connection.exec_driver_sql("INSERT INTO local_bootstrap VALUES (1,?,3,NULL)", ('b' * 64,))
    engine.dispose()
    _, manifest = maintenance.backup(origin, output)
    record = maintenance.restore(manifest, target)
    assert record['restored_sha256'] != record['sha256']
    with closing(sqlite3.connect(runtime.database_path(target))) as connection:
        assert connection.execute('SELECT count(*) FROM auth_session').fetchone() == (0,)
        assert connection.execute('SELECT count(*) FROM local_bootstrap').fetchone() == (0,)
        assert connection.execute('SELECT username_key FROM user_account').fetchall() == [('test-owner',)]


def test_interrupted_restore_never_publishes_unverified_target(tmp_path, monkeypatch):
    origin, output, target = tmp_path / "source", tmp_path / "backup", tmp_path / "target"
    runtime.migrate(origin, initialize=True)
    _, manifest = maintenance.backup(origin, output)
    before = maintenance.digest(origin / runtime.DB_NAME)
    original = maintenance.inspect_database

    def reject_staged(path):
        if path.parent == target:
            raise maintenance.MaintenanceError("synthetic verification failure")
        return original(path)

    monkeypatch.setattr(maintenance, "inspect_database", reject_staged)
    with pytest.raises(maintenance.MaintenanceError, match="synthetic"):
        maintenance.restore(manifest, target)
    assert not any(target.iterdir())
    assert before == maintenance.digest(origin / runtime.DB_NAME)
