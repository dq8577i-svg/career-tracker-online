import argparse
from contextlib import closing, contextmanager
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time
from uuid import uuid4

from alembic.script import ScriptDirectory

from src.infrastructure.database.operations import utc_now
from src.infrastructure.database.runtime import (
    DB_NAME, SCHEMA_SQL, data_directory, database_path, expected_schema, instance_lock, migration_config,
)
from src.infrastructure.database.tables import company, history, interview, job, receipt


class MaintenanceError(Exception):
    pass


def safe_path(value):
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise MaintenanceError("需要本机磁盘上的绝对路径")
    for part in (path, *path.parents):
        try:
            metadata = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise MaintenanceError("路径不能包含符号链接或重解析点")
    return path.resolve()


def ordinary_file(path):
    if not path.is_file() or path.stat().st_nlink != 1:
        raise MaintenanceError("需要独立的普通文件")


def digest(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def current_head():
    return ScriptDirectory.from_config(migration_config()).get_current_head()


def inspect_database(path):
    ordinary_file(path)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise MaintenanceError("SQLite 完整性校验失败")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise MaintenanceError("SQLite 外键校验失败")
        head = current_head()
        if connection.execute("SELECT version_num FROM alembic_version").fetchall() != [(head,)]:
            raise MaintenanceError("数据库版本不兼容")
        if connection.execute(SCHEMA_SQL).fetchall() != expected_schema():
            raise MaintenanceError("数据库结构与当前版本不一致")
        counts = {}
        for table in (company, job, history, interview, receipt):
            counts[table.name] = connection.execute(f"SELECT count(*) FROM {table.name}").fetchone()[0]
    return head, counts


@contextmanager
def temporary_file(directory):
    fd, name = tempfile.mkstemp(prefix=".career-", suffix=".part", dir=directory)
    os.close(fd)
    path = Path(name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def guard_independent(origin, target):
    if origin == target or origin in target.parents or target in origin.parents:
        raise MaintenanceError("源与目标必须位于独立目录")


def backup(directory, output):
    directory, output = safe_path(directory), safe_path(output)
    guard_independent(directory, output)
    path = database_path(directory)
    ordinary_file(path)
    output.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(output).free < 2 * (path.stat().st_size + 65536):
        raise MaintenanceError("备份目标空间不足")
    name = f"career-{uuid4().hex}"
    snapshot_path, manifest_path = output / (name + ".sqlite3"), output / (name + ".json")
    with (
        instance_lock(directory, "maintenance.lock"),
        temporary_file(output) as snapshot,
        temporary_file(output) as manifest,
    ):
        with (
            closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(snapshot)) as destination,
        ):
            source.execute("PRAGMA foreign_keys=ON")
            destination.execute("PRAGMA foreign_keys=ON")
            deadline = time.monotonic() + 30

            def progress(_status, _remaining, _total):
                if time.monotonic() > deadline:
                    raise MaintenanceError("等待一致性备份超时")

            source.backup(destination, pages=64, sleep=0.05, progress=progress)
            if destination.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise MaintenanceError("备份无法封装为独立数据库文件")

        version, counts = inspect_database(snapshot)
        identity = path.stat()
        instance_id = sha256(f"{identity.st_dev}:{identity.st_ino}".encode()).hexdigest()
        record = {
            "manifest_version": 1, "schema_version": version, "sha256": digest(snapshot),
            "bytes": snapshot.stat().st_size, "created_at": utc_now(), "instance_id": instance_id,
            "filename": snapshot_path.name, "counts": counts,
        }
        with manifest.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        snapshot.rename(snapshot_path)
        manifest.rename(manifest_path)
    return record, manifest_path


def verify(manifest_path):
    manifest_path = safe_path(manifest_path)
    ordinary_file(manifest_path)
    if manifest_path.stat().st_size > 32768:
        raise MaintenanceError("清单大小无效")
    record = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("manifest_version") != 1:
        raise MaintenanceError("不支持此备份清单格式")
    db_path = safe_path(manifest_path.with_suffix(".sqlite3"))
    if record.get("filename") != db_path.name or record.get("schema_version") != current_head():
        raise MaintenanceError("清单中的文件或版本不兼容")
    ordinary_file(db_path)
    if record.get("bytes") != db_path.stat().st_size or record.get("sha256") != digest(db_path):
        raise MaintenanceError("备份大小或摘要不匹配")
    version, counts = inspect_database(db_path)
    if record.get("counts") != counts or record["schema_version"] != version:
        raise MaintenanceError("备份记录数或版本与清单不一致")
    return record, db_path


def restore(manifest_path, target):
    target = safe_path(target)
    target = data_directory(str(target), isolated=True)
    record, source = verify(manifest_path)
    guard_independent(source.parent, target)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise MaintenanceError("恢复目标必须为空目录或新目录")
    target.mkdir(parents=True, exist_ok=True)
    with temporary_file(target) as staged:
        with source.open("rb") as reader, staged.open("wb") as writer:
            shutil.copyfileobj(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())
        if digest(staged) != record["sha256"]:
            raise MaintenanceError("恢复拷贝的摘要不匹配")
        version, counts = inspect_database(staged)
        if version != record["schema_version"] or counts != record["counts"]:
            raise MaintenanceError("恢复结果与清单不匹配")
        with closing(sqlite3.connect(staged)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            for table in ("auth_session", "local_bootstrap"):
                if connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                    connection.execute(f"DELETE FROM {table}")
        inspect_database(staged)
        record = {**record, "restored_sha256": digest(staged)}
        if any(entry != staged for entry in target.iterdir()):
            raise MaintenanceError("恢复目标在操作期间出现其他文件")
        staged.rename(target / DB_NAME)
    return record


def main():
    parser = argparse.ArgumentParser(description="Career Tracker 本机维护工具")
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("backup")
    create.add_argument("--data-dir")
    create.add_argument("--isolated", action="store_true")
    create.add_argument("--output", required=True)
    check = commands.add_parser("verify")
    check.add_argument("--manifest", required=True)
    recover = commands.add_parser("restore-isolated")
    recover.add_argument("--manifest", required=True)
    recover.add_argument("--target", required=True)
    recover.add_argument("--confirm", action="store_true", help="确认将指定备份恢复到空隔离目录")
    args = parser.parse_args()
    event = {"operation_id": uuid4().hex, "action": args.action, "at": utc_now()}
    result = 1
    try:
        if args.action == "backup":
            supplied = str(safe_path(args.data_dir)) if args.data_dir else None
            record, manifest = backup(data_directory(supplied, isolated=args.isolated), args.output)
            event["manifest"] = manifest.name
        elif args.action == "verify":
            record, _ = verify(args.manifest)
        else:
            if not args.confirm:
                raise MaintenanceError("请先核对 --manifest 与 --target，确认后加 --confirm")
            record = restore(args.manifest, args.target)
        event.update(schema_version=record["schema_version"], sha256=record["sha256"],
                     counts=record["counts"], status="ok")
        result = 0
    except (MaintenanceError, ValueError, RuntimeError, OSError, sqlite3.Error) as error:
        event.update(status="failed", error=str(error) if isinstance(error, MaintenanceError) else type(error).__name__)
    print(json.dumps(event, ensure_ascii=False))
    raise SystemExit(result)


if __name__ == "__main__":
    main()
