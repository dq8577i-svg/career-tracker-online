"""Neon/PostgreSQL engine and explicit provisioning for an isolated demo database."""
import os
import re
from getpass import getpass

import certifi
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.exc import ArgumentError, OperationalError
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from src.app.errors import DomainError
from src.infrastructure.database.postgres_schema import POSTGRES_DDL
from src.infrastructure.database.runtime import POSTGRES_REVISION, execute_sql, write_transaction
from src.modules.auth.service import HASHER, now_seconds


# Preserve the single writer model that SQLite BEGIN IMMEDIATE provides.
WRITE_LOCK = 1634886769


def make_postgres_engine(database_url: str, *, bootstrap: bool = False):
    try:
        url = make_url(database_url)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid PostgreSQL DATABASE_URL") from None
    if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"} or not url.host:
        raise ValueError("DATABASE_URL must name a PostgreSQL host")
    url = url.set(drivername="postgresql+psycopg")
    engine = create_engine(
        url, poolclass=NullPool, hide_parameters=True,
        connect_args={"connect_timeout": 8, "sslmode": "verify-full", "sslrootcert": certifi.where(),
                      "prepare_threshold": None},
    )

    @event.listens_for(engine, "begin")
    def begin(connection):
        options = connection.get_execution_options()
        if options.get("write"):
            connection.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
            execute_sql(connection, "SELECT pg_advisory_xact_lock(?)", (WRITE_LOCK,))
        if not bootstrap:
            revision = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one_or_none()
            if revision != POSTGRES_REVISION:
                raise DomainError(503, "UNAVAILABLE", "Database version is not ready")
        verify = options.get("verify_owner")
        if verify is not None:
            verify(connection)

    return engine


def initialize_postgres(connection):
    if connection.dialect.server_version_info < (18,):
        raise RuntimeError("Career Tracker online requires PostgreSQL 18 or newer")
    tables = inspect(connection).get_table_names(schema="public")
    if tables:
        if "alembic_version" not in tables or connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one_or_none() != POSTGRES_REVISION:
            raise RuntimeError("Refusing to initialize a nonempty or incompatible database")
        return False
    for statement in POSTGRES_DDL:
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    execute_sql(connection, "INSERT INTO alembic_version(version_num) VALUES (?)", (POSTGRES_REVISION,))
    return True


def provision_demo(connection, username: str, password: str):
    from src.modules.demo.__main__ import seed_account

    if not re.fullmatch(r"[a-z0-9._-]{3,32}", username) or not 12 <= len(password) <= 128:
        raise ValueError("Use a 3-32 character account name and a 12-128 character password")
    if execute_sql(connection, "SELECT 1 FROM user_account WHERE username_key=?", (username,)).first():
        raise RuntimeError("That account already exists; existing credentials were preserved")
    now = now_seconds()
    account = execute_sql(
        connection, "INSERT INTO user_account(username_key,password_hash,kind,created_at,updated_at) "
        "VALUES (?,?,'DEMO',?,?) RETURNING id",
        (username, HASHER.hash(password), now, now),
    ).scalar_one()
    seed_account(connection, account)


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Provision a new, dedicated online demo database")
    parser.add_argument("--demo-user", help="Optionally create a fresh demo account with synthetic data")
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("Set DATABASE_URL in the local process before provisioning")
    password = getpass("Demo password: ") if args.demo_user else None
    if password is not None and password != getpass("Confirm demo password: "):
        parser.error("Passwords did not match")
    engine = make_postgres_engine(database_url, bootstrap=True)
    try:
        with write_transaction(engine) as connection:
            initialize_postgres(connection)
            if args.demo_user:
                provision_demo(connection, args.demo_user, password)
        print("Online database is ready.")
    except OperationalError:
        parser.exit(1, "PostgreSQL connection or operation failed. Check TLS, credentials and database availability.\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
