import json
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError

from jsonschema import Draft202012Validator, FormatChecker

from test_jobs import API, app, client, create, headers


ROOT = Path(__file__).resolve().parents[2]
CONTRACT = json.loads((ROOT / "docs/02-engineering/openapi.yaml").read_text(encoding="utf-8-sig"))


def test_every_approved_operation_has_runtime_route(app):
    def shape(path):
        return re.sub(r"{[^}]+}", "{}", path)
    expected = {
        (shape(entry[method].get("servers", CONTRACT["servers"])[0]["url"].rstrip("/") + path), method.upper())
        for path, entry in CONTRACT["paths"].items() for method in entry if method in {"get", "post", "patch"}
    }
    actual = {(shape(route.path), method) for route in app.routes if route.path.startswith(API) or route.path == "/api/health"
              for method in route.methods}
    assert len(expected) == 31
    assert sum(path.startswith(API + "/") and not path.startswith(API + "/auth/") for path, _ in expected) == 24
    assert actual == expected


def test_company_acknowledgment_request_matches_runtime(client):
    job_id = create(client, name="契约首岗位", new_company={"name": "契约候选公司"})
    company_id = client.get(f"{API}/jobs/{job_id}").json()["company_id"]
    contract = CONTRACT["components"]["schemas"]["JobCreate"]
    validator = Draft202012Validator({**contract, "components": CONTRACT["components"]})
    body = {"name": "契约新岗位", "company_id": company_id, "acknowledged_company_ids": [company_id]}
    assert not validator.is_valid(body)
    assert client.post(API + "/jobs", json=body, headers=headers()).status_code == 422
    body["acknowledged_company_ids"] = None
    assert validator.is_valid(body)
    assert client.post(API + "/jobs", json=body, headers=headers()).status_code == 201


def verify(response, method, template, status=200):
    assert response.status_code == status, response.text
    contract = CONTRACT["paths"][template][method]["responses"][str(status)]["content"]["application/json"]["schema"]
    validator = Draft202012Validator({**contract, "components": CONTRACT["components"]}, format_checker=FormatChecker())
    validator.validate(response.json())


def test_normal_and_conflict_json_match_approved_contract(client):
    common = {"name": "契约岗位", "new_company": {"name": "契约公司"}}
    key = headers()
    created = client.post(API + "/jobs", json=common, headers=key)
    verify(created, "post", "/jobs", 201)
    identifier = created.json()["resource_id"]
    detail_url = f"{API}/jobs/{identifier}"
    detail = client.get(detail_url)
    verify(detail, "get", "/jobs/{jobId}")
    verify(client.get(API + "/companies"), "get", "/companies")
    verify(client.get(API + "/jobs"), "get", "/jobs")
    verify(client.get(f"{API}/operations/{key['Idempotency-Key']}"), "get", "/operations/{key}")
    duplicate = client.post(API + "/jobs", json={"name": common["name"], "company_id": detail.json()["company_id"]}, headers=headers())
    verify(duplicate, "post", "/jobs", 409)
    verify(client.get(API + "/pipeline"), "get", "/pipeline")
    verify(client.get(detail_url + "/history"), "get", "/jobs/{jobId}/history")
    next_state = client.post(detail_url + "/transitions", json={
        "target": "APPLIED", "occurred_at": "2026-01-01T00:00:00.000Z", "application_channel": "现场",
    }, headers=headers(1))
    verify(next_state, "post", "/jobs/{jobId}/transitions")
    meeting = client.post(API + "/interviews", json={"job_id": identifier, "expected_job_version": 2, "round": 1}, headers=headers())
    verify(meeting, "post", "/interviews", 201)
    interview_id = meeting.json()["resource_id"]
    verify(client.get(f"{API}/interviews/{interview_id}"), "get", "/interviews/{interviewId}")
    verify(client.get(detail_url + "/interviews"), "get", "/jobs/{jobId}/interviews")
    verify(client.get(API + "/interviews?group=unscheduled"), "get", "/interviews")
    verify(client.get(API + "/dashboard?time_zone=Asia/Shanghai"), "get", "/dashboard")
    preview = client.post(API + "/jobs-export/preview?time_zone=Asia/Shanghai", json={})
    verify(preview, "post", "/jobs-export/preview")


@pytest.mark.parametrize("database", ["current", "stale", "unreachable"])
def test_anonymous_health_responses_match_contract(app, monkeypatch, database):
    status, body = (200, {"status": "ok"}) if database == "current" else (503, {"status": "unavailable"})
    with TestClient(app, base_url="http://127.0.0.1:8765") as anonymous:
        if database == "stale":
            with app.state.engine.begin() as connection:
                connection.exec_driver_sql("UPDATE alembic_version SET version_num = 'outdated'")
        elif database == "unreachable":
            def unavailable():
                raise OperationalError(None, None, RuntimeError("isolated connection failure"))
            monkeypatch.setattr(app.state.engine, "connect", unavailable)
        response = anonymous.get("/api/health")
    assert response.status_code == status
    assert response.json() == body
    operation = CONTRACT["paths"]["/api/health"]["get"]
    assert operation["security"] == []
    assert operation["responses"][str(status)]["content"]["application/json"]["example"] == body
    verify(response, "get", "/api/health", status)
