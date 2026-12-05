from contextlib import closing, contextmanager
import errno
import os
from pathlib import Path
import sqlite3
import unicodedata
import tempfile

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import NullPool


ROOT = Path(__file__).resolve().parents[3]
BUSY_TIMEOUT_MS = 3000
DB_NAME = "career.sqlite3"
POSTGRES_REVISION = "online_0001"


def data_directory(value: str | None, isolated: bool) -> Path:
    local = os.environ.get("LOCALAPPDATA")
    default = (Path(local) / "CareerTracker" / "data").resolve() if local else None
    if value is None:
        if isolated or default is None:
            raise ValueError("请明确指定绝对数据目录")
        return default

    supplied = Path(value)
    if not supplied.is_absolute():
        raise ValueError("数据目录必须是绝对路径")
    directory = supplied.resolve()
    if isolated:
        temporary = Path(tempfile.gettempdir()).resolve()
        if temporary not in directory.parents:
            raise ValueError("隔离目录必须位于系统临时目录的独立子目录")
        if default and (directory == default or default in directory.parents):
            raise ValueError("隔离实例不能使用正式数据目录")
    return directory


def database_path(directory: Path) -> Path:
    path = directory / DB_NAME
    for file in (path, *(directory / f"{DB_NAME}{suffix}" for suffix in ("-journal", "-wal", "-shm"))):
        if file.is_symlink() or (file.exists() and (not file.is_file() or file.stat().st_nlink != 1)):
            raise ValueError("数据文件需要使用独立的普通文件")
    return path


@contextmanager
def instance_lock(directory: Path, name: str = "instance.lock"):
    path = directory / name
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("实例锁需要使用独立的普通文件")
    try:
        handle = path.open("a+b")
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise RuntimeError("实例目录不可写，请核对数据卷挂载方式及运行用户权限") from exc
        raise
    with handle:
        windows = os.name == "nt"
        try:
            if windows:
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("实例正在运行或维护") from exc
        try:
            yield
        finally:
            if windows:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def normalized_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def make_engine(path: Path):
    def connect():
        return sqlite3.connect(
            f"{path.as_uri()}?mode=rw",
            uri=True,
            check_same_thread=False,
            isolation_level=None,
        )

    engine = create_engine("sqlite://", creator=connect, poolclass=NullPool, hide_parameters=True)

    @event.listens_for(engine, "connect")
    def configure(connection, _record):
        connection.create_function("normalized_name", 1, normalized_name, deterministic=True)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")

    @event.listens_for(engine, "begin")
    def begin(connection):
        statement = "BEGIN IMMEDIATE" if connection.get_execution_options().get("write") else "BEGIN"
        connection.exec_driver_sql(statement)
        verify = connection.get_execution_options().get("verify_owner")
        if verify is not None:
            verify(connection)

    return engine


def execute_sql(connection, statement, parameters=()):
    """Bind positional values in trusted SQL shared by the two drivers."""
    if connection.dialect.name == "sqlite" or not parameters:
        return connection.exec_driver_sql(statement, parameters)
    pieces = statement.split("?")
    if len(pieces) != len(parameters) + 1:
        raise ValueError("SQL placeholder count does not match parameters")
    bindings = {f"value_{index}": value for index, value in enumerate(parameters)}
    sql = "".join(piece + f":value_{index}" for index, piece in enumerate(pieces[:-1])) + pieces[-1]
    return connection.execute(text(sql), bindings)


@contextmanager
def write_transaction(engine):
    with engine.connect().execution_options(write=True) as connection, connection.begin():
        yield connection


def migration_config():
    return Config(str(ROOT / "alembic.ini"))


SCHEMA_SQL = "SELECT type, name, tbl_name, sql FROM sqlite_schema WHERE substr(name, 1, 7) <> 'sqlite_' ORDER BY type, name"


def expected_schema(revision="head"):
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enforce_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        with engine.begin() as connection:
            config = migration_config()
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
            return connection.exec_driver_sql(SCHEMA_SQL).all()
    finally:
        engine.dispose()


def schema_is_current(connection) -> bool:
    head = (POSTGRES_REVISION if connection.dialect.name == "postgresql"
            else ScriptDirectory.from_config(migration_config()).get_current_head())
    return MigrationContext.configure(connection).get_current_heads() == (head,)


def check_integrity(connection):
    if connection.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]:
        raise RuntimeError("数据库完整性检查失败")
    if connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
        raise RuntimeError("数据库外键检查失败")


def backup_before_upgrade(path: Path) -> Path:
    descriptor, filename = tempfile.mkstemp(prefix="pre-upgrade-", suffix=".sqlite3", dir=path.parent)
    os.close(descriptor)
    backup = Path(filename)
    try:
        with (
            closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(backup)) as destination,
        ):
            source.execute("PRAGMA foreign_keys=ON")
            destination.execute("PRAGMA foreign_keys=ON")
            source.backup(destination)
            if destination.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("迁移前备份完整性检查失败")
            if destination.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise RuntimeError("迁移前备份外键检查失败")
    except Exception:
        backup.unlink()
        raise
    return backup


def migrate(directory: Path, *, initialize: bool, legacy_account=None):
    directory.mkdir(parents=True, exist_ok=True) if initialize else None
    path = database_path(directory)
    with instance_lock(directory), instance_lock(directory, "maintenance.lock"):
        if initialize:
            with path.open("xb"):
                pass
        engine = make_engine(path)
        try:
            with write_transaction(engine) as connection:
                config = migration_config()
                current = MigrationContext.configure(connection).get_current_heads()
                tables = connection.exec_driver_sql(
                    "SELECT name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"
                ).all()
                if not current and tables:
                    raise RuntimeError("拒绝迁移缺少版本登记的数据库")
                check_integrity(connection)
                if schema_is_current(connection):
                    return "数据库已是当前版本"
                if current and (len(current) != 1 or connection.exec_driver_sql(SCHEMA_SQL).all() != expected_schema(current[0])):
                    raise RuntimeError("旧数据库结构与已登记迁移不一致")
                if not initialize:
                    backup_before_upgrade(path)
                config.attributes["connection"] = connection
                config.attributes["legacy_account"] = legacy_account
                command.upgrade(config, "head")
                check_integrity(connection)
                if not schema_is_current(connection):
                    raise RuntimeError("迁移版本检查失败")
                if connection.exec_driver_sql(SCHEMA_SQL).all() != expected_schema():
                    raise RuntimeError("迁移后的数据库结构与目标版本不一致")
            return "数据库迁移已完成"
        finally:
            engine.dispose()
