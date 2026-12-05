from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

from fastapi.testclient import TestClient

from src.app.server import create_app
from src.infrastructure.database import runtime
from src.modules.auth import service


BASE = "http://127.0.0.1:8765"
AUTH = "/api/v1/auth"
COOKIE = "career_session_8765"


def test_concurrent_initialization_login_limit_and_restart(tmp_path):
    runtime.migrate(tmp_path, initialize=True)
    engine = runtime.make_engine(runtime.database_path(tmp_path))
    now = [10_000]
    with runtime.write_transaction(engine) as connection:
        connection.exec_driver_sql("INSERT INTO local_bootstrap VALUES (1,?,?,NULL)", (service.digest("synthetic-ticket"), now[0] + 900))
    engine.dispose()

    def app():
        result = create_app(tmp_path, 8765)
        result.state.auth_clock = lambda: now[0]
        return result

    payload = {"username": "alice", "password": " sample pass with spaces ", "bootstrap_token": "synthetic-ticket"}
    with TestClient(app(), base_url=BASE, headers={"Origin": BASE}) as client:
        oversized = client.post(AUTH + "/login", content=b"x" * 8193, headers={"Content-Type": "application/json"})
        assert oversized.status_code == 413
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(lambda _: client.post(AUTH + "/setup", json=payload).status_code, range(2)))
        assert sorted(codes) == [201, 409]
        with ThreadPoolExecutor(6) as pool:
            codes = list(pool.map(lambda _: client.post(AUTH + "/login", json={"username":"alice", "password":"wrong"}).status_code, range(6)))
        assert sorted(codes) == [401] * 5 + [429]

    with TestClient(app(), base_url=BASE, headers={"Origin": BASE}) as client:
        credentials = {"username": "alice", "password": payload["password"]}
        now[0] += 899
        limited = client.post(AUTH + "/login", json=credentials)
        assert limited.status_code == 429 and limited.headers["Retry-After"] == "1"
        now[0] += 1
        assert client.post(AUTH + "/login", json=credentials).status_code == 200
        first = client.cookies[COOKIE]
        assert client.post(AUTH + "/login", json=credentials).status_code == 200
        assert client.cookies[COOKIE] != first
        now[0] += 7199
        assert client.get(AUTH + "/session").status_code == 200
        now[0] += 7200
        assert client.get(AUTH + "/session").status_code == 401


def sign_in(client, username):
    assert client.post(AUTH + "/login", json={"username": username, "password": "synthetic phrase"}).status_code == 200
    client.headers["X-CSRF-Token"] = client.get(AUTH + "/session").json()["csrf_token"]


def test_source_bucket_and_session_revoke_with_time_boundaries(tmp_path):
    runtime.migrate(tmp_path, initialize=True)
    engine = runtime.make_engine(runtime.database_path(tmp_path))
    now = [100_000]
    app = create_app(tmp_path, 8765)
    app.state.auth_clock = lambda: now[0]
    with runtime.write_transaction(engine) as connection:
        connection.exec_driver_sql("INSERT INTO user_account(username_key,password_hash,kind,created_at,updated_at) VALUES ('alpha',?,'PERSONAL',1,1)", (service.HASHER.hash("synthetic phrase"),))
        connection.exec_driver_sql("INSERT INTO local_bootstrap VALUES (1,?,?,NULL)", (service.digest("synthetic-ticket"), now[0]))
        assert service.initialize(connection, "synthetic-ticket", "unused", "synthetic phrase", None, now[0]) == "initialized"
        for index in range(30):
            service.record_failure(connection, service.digest(f"account-{index}"), service.digest("testclient"), now[0])
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as first, closing(TestClient(app, base_url=BASE, headers={"Origin": BASE})) as second:
        credentials = {"username": "alpha", "password": "synthetic phrase"}
        response = first.post(AUTH + "/login", json=credentials, headers={"X-Forwarded-For": "192.0.2.1"})
        assert response.status_code == 429 and response.headers["Retry-After"] == "900"
        now[0] += 900
        sign_in(first, "alpha")
        sign_in(second, "alpha")
        for _ in range(12):
            now[0] += 7199
            assert first.get(AUTH + "/session").status_code == 200
        now[0] += 12
        assert first.get(AUTH + "/session").status_code == 401
        sign_in(first, "alpha")
        sign_in(second, "alpha")
        assert second.post(AUTH + "/logout", json={}).status_code == 204
        assert first.get(AUTH + "/session").status_code == 200
        sign_in(second, "alpha")
        changed = first.post(AUTH + "/password", json={"current_password":"synthetic phrase", "new_password":"new synthetic phrase"})
        assert changed.status_code == 204 and second.get(AUTH + "/session").status_code == 401
        denied = first.post(AUTH + "/login", json=credentials)
        unknown = first.post(AUTH + "/login", json={**credentials, "username": "unknown"})
        assert (denied.status_code, denied.json()["code"], denied.json()["message"]) == (
            unknown.status_code, unknown.json()["code"], unknown.json()["message"])
        assert first.post(AUTH + "/login", json={**credentials, "password": "new synthetic phrase"}).status_code == 200
        with runtime.write_transaction(engine) as connection:
            connection.exec_driver_sql("UPDATE user_account SET is_active=0 WHERE username_key='alpha'")
            service.revoke_account(connection, 1, now[0])
        assert first.get(AUTH + "/session").status_code == 401
    engine.dispose()


def test_business_scope_with_two_authenticated_accounts(tmp_path):
    runtime.migrate(tmp_path, initialize=True)
    engine = runtime.make_engine(runtime.database_path(tmp_path))
    with runtime.write_transaction(engine) as connection:
        for username in ("alpha", "bravo"):
            connection.exec_driver_sql("INSERT INTO user_account(username_key,password_hash,kind,created_at,updated_at) VALUES (?,?,'PERSONAL',1,1)", (username, service.HASHER.hash("synthetic phrase")))
    app = create_app(tmp_path, 8765)

    def content():
        with engine.connect() as connection:
            return [connection.exec_driver_sql(f"SELECT * FROM {table} ORDER BY rowid").all()
                    for table in ("company", "job", "interview", "status_history", "operation_receipt")]

    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as first, closing(TestClient(app, base_url=BASE, headers={"Origin": BASE})) as second:
        assert first.get("/api/v1/jobs").status_code == 401
        sign_in(first, "alpha")
        sign_in(second, "bravo")
        key = str(uuid4())
        path = "/api/v1"
        bodies = [{"name": "共同标题", "new_company": {"name": company}, "source": "官方", "source_job_id": "same"}
                  for company in ("仅甲公司", "仅乙公司")]
        a, b = [client.post(path + "/jobs", json=body, headers={"Idempotency-Key": key})
                for client, body in zip((first, second), bodies)]
        assert (a.status_code, b.status_code) == (201, 201), (a.text, b.text)
        a_id, b_id = a.json()["resource_id"], b.json()["resource_id"]
        b_job = second.get(f"{path}/jobs/{b_id}").json()
        a_job = first.get(f"{path}/jobs/{a_id}").json()
        assert first.get(path + "/jobs").json()["total"] == 1
        assert first.get(path + "/companies?q=仅乙").json() == []
        assert first.get(path + "/companies/duplicates").json() == []
        assert first.get(path + "/dashboard?time_zone=Asia%2FShanghai").json()["total"] == 1
        assert sum(group["total"] for group in first.get(path + "/pipeline").json()["groups"]) == 1
        assert first.get(f"{path}/operations/{key}").json()["result"]["resource_id"] == a_id
        b_meeting = second.post(path + "/interviews", json={"job_id": b_id, "expected_job_version": 1, "round": 1},
                                headers={"Idempotency-Key": str(uuid4())})
        assert b_meeting.status_code == 201
        meeting_id = b_meeting.json()["resource_id"]
        assert first.get(path + "/interviews?group=unscheduled").json()["total"] == 0
        for suffix in ("", "/history", "/interviews"):
            assert first.get(f"{path}/jobs/{b_id}{suffix}").status_code == 404
        assert first.get(f"{path}/interviews/{meeting_id}").status_code == 404
        snapshot = content()
        for method, endpoint, payload in (
            ("PATCH", f"/jobs/{b_id}", {"city": "未授权"}),
            ("PATCH", f"/companies/{b_job['company_id']}", {"industry": "未授权"}),
            ("POST", "/jobs", {"name": "未授权", "company_id": b_job["company_id"]}),
            ("POST", "/interviews", {"job_id": b_id, "expected_job_version": 2, "round": 2}),
            ("PATCH", f"/interviews/{meeting_id}", {"action": "cancel"}),
            ("POST", f"/jobs/{b_id}/archive", {}),
            ("POST", f"/jobs/{b_id}/restore", {}),
            ("POST", f"/jobs/{b_id}/transitions", {"target": "APPLIED", "occurred_at": "2026-01-01T00:00:00Z", "application_channel": "测试"}),
            ("POST", f"/jobs/{b_id}/application-fact", {"basis": "测试"}),
            ("POST", f"/jobs/{b_id}/corrections", {"event_id": 1, "target": "SAVED", "reason": "测试"}),
        ):
            result = first.request(method, path + endpoint, json=payload,
                                   headers={"Idempotency-Key": str(uuid4()), "X-Expected-Version": "2"})
            assert result.status_code == 404, (endpoint, result.text)
            assert content() == snapshot
        preview = first.post(path + "/jobs-export/preview?time_zone=Asia%2FShanghai", json={}).json()
        assert second.post(path + "/jobs-export/download", json={"token": preview["token"]}).status_code == 409
        download = first.post(path + "/jobs-export/download", json={"token": preview["token"]})
        assert download.status_code == 200 and "仅甲公司" in download.text and "仅乙公司" not in download.text
        assert a_job["company_id"] != b_job["company_id"]
        intake = first.post(path + "/job-intake/preview", json={"text": "职位：产品经理"})
        assert intake.status_code == 200

        alpha = {"name": "共同标题", "company_id": a_job["company_id"]}
        duplicate = first.post(path + "/jobs", json=alpha, headers={"Idempotency-Key": str(uuid4())})
        assert duplicate.status_code == 409
        confirmation = duplicate.json()["duplicate_confirmation"]
        assert [match["id"] for match in confirmation["matches"]] == [a_id]
        before = content()
        attempt = second.post(path + "/jobs", json={"name": "共同标题", "company_id": b_job["company_id"],
                              "confirm_possible_duplicate": True, "duplicate_confirmation_token": confirmation["token"]},
                              headers={"Idempotency-Key": str(uuid4())})
        assert attempt.status_code == 409 and content() == before
        assert second.post(path + "/jobs", json=bodies[1], headers={"Idempotency-Key": key}).json() == b.json()
