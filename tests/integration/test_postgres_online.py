import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from src.app.server import create_app
from src.infrastructure.database import postgres
from src.infrastructure.database.runtime import execute_sql, normalized_name, write_transaction


ORIGIN = "https://demo.example.test"


def test_vercel_entry_is_unavailable_without_settings(monkeypatch):
    from app import build_app

    for name in ("DATABASE_URL", "CAREER_SIGNING_KEY", "CAREER_PUBLIC_ORIGIN", "VERCEL_URL"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(build_app()) as client:
        assert client.get("/api/health").status_code == 503


def test_online_demo_against_postgres(monkeypatch):
    database_url = os.environ.get("CAREER_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("requires a dedicated empty PostgreSQL 18 database")
    if postgres.make_url(database_url).host == "127.0.0.1":
        # Local executable fixture has no certificates. Remote runs use full TLS verification.
        original = postgres.create_engine

        def local_engine(*args, **kwargs):
            kwargs["connect_args"] = {**kwargs["connect_args"], "sslmode": "disable"}
            kwargs["connect_args"].pop("sslrootcert")
            return original(*args, **kwargs)

        monkeypatch.setattr(postgres, "create_engine", local_engine)

    setup_engine = postgres.make_postgres_engine(database_url, bootstrap=True)
    try:
        with write_transaction(setup_engine) as connection:
            if inspect(connection).get_table_names(schema="public"):
                pytest.fail("Refusing to test against a nonempty database")
            assert postgres.initialize_postgres(connection)
            assert not postgres.initialize_postgres(connection)
            for name in ("reviewer-one", "reviewer-two"):
                postgres.provision_demo(connection, name, "synthetic demo phrase")
            for name in (" Stra\u00dfe\u3000TEAM ", "\uff21\uff22\uff23\tX"):
                assert execute_sql(connection, "SELECT normalized_name(?)", (name,)).scalar_one() == normalized_name(name)
    finally:
        setup_engine.dispose()

    def worker():
        return create_app(
            None, 0, public_origin=ORIGIN, signing_key=b"a" * 32,
            online_engine=postgres.make_postgres_engine(database_url),
        )

    def login(client, name):
        result = client.post("/api/v1/auth/login", json={
            "username": name, "password": "synthetic demo phrase", "mode": "DEMO",
        })
        assert result.status_code == 200, result.text
        assert "secure" in result.headers["set-cookie"].lower()
        token = client.get("/api/v1/auth/session").json()["csrf_token"]
        client.headers["X-CSRF-Token"] = token

    with TestClient(worker(), base_url=ORIGIN, headers={"Origin": ORIGIN}) as first:
        assert first.get("/api/health").status_code == 200
        assert first.get("/api/v1/auth/availability").json()["setup_available"] is False
        assert first.post("/api/v1/auth/setup", json={
            "username": "personal", "password": "synthetic personal phrase", "bootstrap_token": "x",
        }).status_code == 404
        login(first, "reviewer-one")
        assert first.get("/api/v1/jobs?sort=name_asc").json()["total"] == 30
        payload = {"name": "Online persistence fixture", "new_company": {"name": "Synthetic company"}}
        headers = {"Idempotency-Key": str(uuid4())}
        created = first.post("/api/v1/jobs", headers=headers, json=payload)
        assert created.status_code == 201, created.text
        assert first.post("/api/v1/jobs", headers=headers, json=payload).json() == created.json()
        job_id = created.json()["resource_id"]
        cookies = {"__Host-career_session": first.cookies["__Host-career_session"]}

    with TestClient(worker(), base_url=ORIGIN, cookies=cookies, headers={"Origin": ORIGIN}) as restarted:
        assert restarted.get(f"/api/v1/jobs/{job_id}").json()["name"] == payload["name"]

    with TestClient(worker(), base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        login(other, "reviewer-two")
        assert other.get(f"/api/v1/jobs/{job_id}").status_code == 404
        assert other.get("/api/v1/jobs").json()["total"] == 30

@pytest.mark.parametrize("pooler", ["", "-pooler"])
def test_postgres_neon_tls_options(monkeypatch, pooler):
    import certifi
    from pathlib import Path

    engine = postgres.make_postgres_engine(
        f"postgresql://demo:synthetic%40password@ep-example{pooler}.example.test/neondb"
        "?sslmode=require&channel_binding=require"
    )
    received = {}

    def connect(**kwargs):
        received.update(kwargs)
        raise RuntimeError("stop before contacting a database")

    monkeypatch.setattr(engine.dialect, "connect", connect)
    try:
        with pytest.raises(RuntimeError, match="stop before contacting"):
            engine.connect()
        assert received["host"] == f"ep-example{pooler}.example.test"
        assert received["password"] == "synthetic@password"
        assert received["sslmode"] == "verify-full"
        assert received["sslrootcert"] == certifi.where()
        assert Path(received["sslrootcert"]).is_file()
        assert received["channel_binding"] == "require"
        assert received["connect_timeout"] == 8
        assert received["prepare_threshold"] is None
        assert engine.hide_parameters
    finally:
        engine.dispose()


def test_invalid_database_url_is_redacted():
    invalid = "invalid-url-containing-synthetic-password"
    with pytest.raises(ValueError, match="Invalid PostgreSQL DATABASE_URL") as caught:
        postgres.make_postgres_engine(invalid)
    assert invalid not in str(caught.value)
    assert caught.value.__suppress_context__
