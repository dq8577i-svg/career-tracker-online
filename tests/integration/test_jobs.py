from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import sqlite3
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from src.app.server import create_app
from src.infrastructure.database import runtime
from src.infrastructure.database.tables import company, job, receipt
from src.modules.jobs import confirmation
from src.modules.auth import service as auth


BASE = "http://127.0.0.1:8765"
API = "/api/v1"


def headers(version=None, *, key=None):
    result = {"Idempotency-Key": str(key or uuid4())}
    if version is not None:
        result["X-Expected-Version"] = str(version)
    return result


@pytest.fixture
def app(tmp_path):
    runtime.migrate(tmp_path, initialize=True)
    seed_test_user(tmp_path)
    return create_app(tmp_path, 8765)


@pytest.fixture
def client(app):
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as instance:
        sign_in_test_user(instance)
        yield instance


def seed_test_user(directory, username="test-owner"):
    engine = runtime.make_engine(runtime.database_path(directory))
    try:
        with runtime.write_transaction(engine) as connection:
            connection.exec_driver_sql("INSERT INTO user_account(username_key,password_hash,kind,created_at,updated_at) VALUES (?,?,'PERSONAL',1,1)", (username, auth.HASHER.hash("synthetic suite phrase")))
    finally:
        engine.dispose()


def sign_in_test_user(client):
    response = client.post(API + "/auth/login", json={"username": "test-owner", "password": "synthetic suite phrase"})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = client.get(API + "/auth/session").json()["csrf_token"]


def create(client, **fields):
    result = client.post(API + "/jobs", json=fields, headers=headers())
    assert result.status_code == 201, result.text
    return result.json()["resource_id"]


def read(client, identifier):
    result = client.get(f"{API}/jobs/{identifier}")
    assert result.status_code == 200, result.text
    return result.json()


def test_new_job_links_company_and_preserves_text_after_reopen(app):
    jd = "合成 JD\n保留两行和前后空格 "
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        sign_in_test_user(client)
        identifier = create(client, name="工程师", new_company={"name": "示例公司"}, jd=jd,
                            salary_raw="面议", personal_notes="  待核对  ")
        assert read(client, identifier)["status"] == "SAVED"
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        sign_in_test_user(client)
        record = read(client, identifier)
        assert (record["jd"], record["salary_raw"], record["personal_notes"]) == (jd, "面议", "  待核对  ")
        assert record["company"]["name"] == "示例公司"
        assert client.get(API + "/jobs").json()["total"] == 1


def test_shared_company_edit_does_not_change_job_clock(client):
    first = create(client, name="工程师", new_company={"name": "示例公司"})
    original = read(client, first)
    company_id = original["company_id"]
    second = create(client, name="产品经理", company_id=company_id)
    result = client.patch(f"{API}/companies/{company_id}", json={"name": "更新公司"}, headers=headers(1))
    assert result.status_code == 200
    assert read(client, second)["company_name"] == "更新公司"
    assert read(client, first)["business_updated_at"] == original["business_updated_at"]
    assert read(client, first)["version"] == 1


def test_input_and_injected_insert_failure_leave_no_orphans(app, client):
    for payload in (
        {"name": "  ", "new_company": {"name": "示例"}},
        {"name": "岗位", "company_id": 999},
        {"name": "岗位", "new_company": {"name": "示例"}, "source_job_id": "123"},
        {"name": "岗位", "new_company": {"name": "示例"}, "status": "OFFER"},
    ):
        response = client.post(API + "/jobs", json=payload, headers=headers())
        assert response.status_code in {404, 422}
        assert response.headers["x-request-id"] == response.json()["request_id"]
    engine = app.state.engine
    with runtime.write_transaction(engine) as conn:
        conn.exec_driver_sql("""
            CREATE TRIGGER test_fail_job BEFORE INSERT ON job
            BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END
        """)
    response = client.post(API + "/jobs", json={"name": "岗位", "new_company": {"name": "示例"}}, headers=headers())
    assert response.status_code == 500
    assert "synthetic failure" not in response.text
    with engine.connect() as conn:
        assert [conn.scalar(select(func.count()).select_from(table)) for table in (company, job, receipt)] == [0, 0, 0]


def test_edit_version_duplicate_archive_and_restore(client):
    identifier = create(client, name="岗位", source="手工", source_job_id="ID-1", new_company={"name": "示例"})
    detail = read(client, identifier)
    company_id = detail["company_id"]
    missing = client.patch(f"{API}/jobs/{identifier}", json={"city": "上海"}, headers=headers())
    assert missing.status_code == 428
    edited = client.patch(f"{API}/jobs/{identifier}", json={"city": "上海"}, headers=headers(1))
    assert edited.json()["version"] == 2
    stale = client.patch(f"{API}/jobs/{identifier}", json={"city": "北京"}, headers=headers(1))
    assert stale.status_code == 412
    assert read(client, identifier)["city"] == "上海"

    hard = client.post(API + "/jobs", json={"name": "另一岗位", "source": "手工",
                       "source_job_id": "ID-1", "company_id": company_id}, headers=headers())
    assert hard.status_code == 409 and hard.json()["code"] == "DUPLICATE_JOB"
    for confirm in (False, True):
        possible = client.post(API + "/jobs", json={"name": "岗位", "company_id": company_id,
                               "confirm_possible_duplicate": confirm}, headers=headers())
        assert possible.status_code == 409 and possible.json()["code"] == "POSSIBLE_DUPLICATE"

    clock = read(client, identifier)["business_updated_at"]
    archived = client.post(f"{API}/jobs/{identifier}/archive", json={}, headers=headers(2))
    assert archived.json()["version"] == 3
    assert client.get(API + "/jobs").json()["total"] == 0
    assert client.get(API + "/jobs?archive=archived").json()["total"] == 1
    assert read(client, identifier)["status"] == "SAVED"
    assert read(client, identifier)["business_updated_at"] == clock
    locked = client.patch(f"{API}/jobs/{identifier}", json={"city": "北京"}, headers=headers(3))
    assert locked.status_code == 409 and locked.json()["code"] == "ARCHIVED"
    restored = client.post(f"{API}/jobs/{identifier}/restore", json={}, headers=headers(3))
    assert restored.json()["version"] == 4
    assert client.get(API + "/jobs").json()["total"] == 1
    assert read(client, identifier)["company_id"] == company_id


def test_stable_filtering_on_tied_times(app, client):
    engine = app.state.engine
    with runtime.write_transaction(engine) as conn:
        conn.execute(company.insert().values(owner_id=1, id=1, name="合成公司", created_at="t", updated_at="t"))
        conn.execute(job.insert().values(owner_id=1), [
            {"company_id": 1, "name": f"岗位 {index}", "city": "上海", "created_at": "t", "business_updated_at": "t"}
            for index in range(23)
        ])
    first = client.get(API + "/jobs", params={"q": "合成公司", "city": "上海", "status": "SAVED"}).json()
    second = client.get(API + "/jobs", params={"q": "合成公司", "city": "上海", "status": "SAVED", "page": 2}).json()
    assert first["total"] == second["total"] == 23
    assert [row["id"] for row in first["items"] + second["items"]] == list(range(1, 24))
    assert client.get(API + "/jobs", params={"q": "_%"}).json()["total"] == 0
    assert client.get(API + "/jobs", params={"city_missing": True, "city": "上海"}).status_code == 422


def test_concurrent_create_same_key_is_replayed(client):
    key = uuid4()
    barrier = Barrier(2)
    data = {"name": "并发岗位", "new_company": {"name": "合成公司"}}

    def request():
        barrier.wait(2)
        result = client.post(API + "/jobs", json=data, headers=headers(key=key))
        return result.status_code, result.json()

    with ThreadPoolExecutor(2) as executor:
        responses = [executor.submit(request) for _ in range(2)]
        first, second = (response.result(timeout=8) for response in responses)
    assert first == second == (201, {"resource_id": 1, "version": 1})
    assert client.get(API + "/jobs").json()["total"] == 1
    mismatch = client.post(API + "/jobs", json={**data, "name": "其他"}, headers=headers(key=key))
    assert mismatch.status_code == 409 and mismatch.json()["code"] == "KEY_REUSED"
    assert client.get(f"{API}/operations/{key}").json()["result"] == first[1]


def test_duplicate_prompt_is_bound_to_draft_action_key_and_current_matches(client, monkeypatch):
    start = 1_800_000_000
    monkeypatch.setattr(confirmation, "time", lambda: start)
    existing = create(client, name="相似岗位", new_company={"name": "公司"})
    employer = read(client, existing)["company_id"]
    draft = {"name": "相似岗位", "company_id": employer, "city": "上海"}
    prompt_key = uuid4()

    def submit(data, token=None, key=None):
        if token is not None:
            data = {**data, "confirm_possible_duplicate": True, "duplicate_confirmation_token": token}
        return client.post(API + "/jobs", json=data, headers=headers(key=key))

    def warning(result):
        assert result.status_code == 409 and result.json()["code"] == "POSSIBLE_DUPLICATE"
        return result.json()["duplicate_confirmation"]

    first = warning(submit(draft, key=prompt_key))
    assert [(row["id"], row["archived"]) for row in first["matches"]] == [(existing, False)]
    token = first["token"]
    warning(submit(draft, token, prompt_key))
    warning(submit(draft, token[:-1] + ("a" if token[-1] != "a" else "b")))
    warning(submit({**draft, "jd": "另一份草稿"}, token))

    other_id = create(client, name="另一岗位", company_id=employer)
    warning(client.patch(f"{API}/jobs/{other_id}", headers=headers(1), json={
        "name": "相似岗位", "confirm_possible_duplicate": True, "duplicate_confirmation_token": token,
    }))

    other_draft = {**draft, "city": "北京"}
    other_prompt = warning(submit(other_draft))
    other = submit(other_draft, other_prompt["token"])
    assert other.status_code == 201
    second = warning(submit(draft, token))
    assert [row["id"] for row in second["matches"]] == [existing, other.json()["resource_id"]]
    monkeypatch.setattr(confirmation, "time", lambda: start + 301)
    fresh = warning(submit(draft, second["token"]))
    key = uuid4()
    saved = submit(draft, fresh["token"], key)
    assert saved.status_code == 201
    monkeypatch.setattr(confirmation, "time", lambda: start + 602)
    replay = submit(draft, fresh["token"], key)
    assert replay.status_code == 201 and replay.json() == saved.json()
    assert submit(draft, fresh["token"]).status_code == 409
    assert client.get(API + "/jobs").json()["total"] == 4


def test_upgrade_from_task01_schema(tmp_path):
    directory = tmp_path / "old"
    directory.mkdir()
    path = directory / runtime.DB_NAME
    path.touch()
    engine = runtime.make_engine(path)
    with runtime.write_transaction(engine) as connection:
        config = runtime.migration_config()
        config.attributes["connection"] = connection
        runtime.command.upgrade(config, "0001_foundation")
    before = sha256(path.read_bytes()).digest()
    assert runtime.migrate(directory, initialize=False) == "数据库迁移已完成"
    backup, = directory.glob("pre-upgrade-*.sqlite3")
    assert sha256(path.read_bytes()).digest() != before
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0001_foundation",)
    with engine.connect() as connection:
        assert runtime.schema_is_current(connection)
        assert connection.scalar(select(func.count()).select_from(job)) == 0
