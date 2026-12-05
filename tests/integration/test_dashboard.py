from src.infrastructure.database import runtime
from src.infrastructure.database.tables import company, interview, job
from src.modules.dashboard import routes
from test_jobs import API, app, client, headers


NOW = "2026-12-03T02:00:00.000Z"
CUT = "/dashboard?time_zone=Asia%2FShanghai"


def employer(connection):
    return connection.execute(company.insert().values(owner_id=1,
        name="合成公司", created_at=NOW, updated_at=NOW,
    ).returning(company.c.id)).scalar_one()


def seed_job(connection, company_id, index, stage="SAVED", applied=False, archived=False):
    return connection.execute(job.insert().values(owner_id=1,
        company_id=company_id, name=f"夹具 {index}", status=stage,
        application_confirmed=int(applied), archived_at=NOW if archived else None,
        created_at=NOW, business_updated_at=NOW,
    ).returning(job.c.id)).scalar_one()


def seed_meeting(connection, job_id, stage="SCHEDULED", at=None):
    return connection.execute(interview.insert().values(owner_id=1,
        job_id=job_id, round=1, execution=stage, scheduled_at=at, created_at=NOW, updated_at=NOW,
        actual_at=NOW if stage == "COMPLETED" else None, result="PENDING" if stage == "COMPLETED" else None,
        cancelled_at=NOW if stage == "CANCELLED" else None,
    ).returning(interview.c.id)).scalar_one()


def test_frozen_metrics_fixture(app, client, monkeypatch):
    monkeypatch.setattr(routes, "utc_now", lambda: NOW)
    with runtime.write_transaction(app.state.engine) as connection:
        company_id = employer(connection)
        ids = [
            seed_job(connection, company_id, index, stage, confirmed, archived=index == 7)
            for index, (stage, confirmed) in enumerate((
                ("SAVED", False), ("WITHDRAWN", True), ("WITHDRAWN", False), ("INTERVIEWING", False),
                ("OFFER", True), ("ACCEPTED", True), ("REJECTED", True),
            ), 1)
        ]
        for _ in range(3):
            seed_meeting(connection, ids[1], "COMPLETED")
        seed_meeting(connection, ids[1], "CANCELLED")
        seed_meeting(connection, ids[6], "COMPLETED")
        seed_meeting(connection, ids[6], at=NOW)
        first = seed_meeting(connection, ids[3], at=NOW)
        second = seed_meeting(connection, ids[3], at="2026-12-09T15:59:00.000Z")
        seed_meeting(connection, ids[3], at="2026-12-09T16:00:00.000Z")
        seed_meeting(connection, ids[3])
        seed_meeting(connection, ids[3], "CANCELLED", "2026-12-04T02:00:00.000Z")
        seed_meeting(connection, ids[3], at="2026-12-03T01:59:00.000Z")
    dashboard = client.get(API + CUT).json()
    assert [dashboard[key] for key in ("total", "applied", "interviewing", "offers", "completed_interviews")] == [6, 3, 1, 1, 3]
    assert [group["total"] for group in dashboard["distribution"]] == [1, 0, 1, 1, 1, 0, 2]
    assert [entry["id"] for entry in dashboard["upcoming"]] == [first, second]
    archived = ids[6]
    assert client.post(f"{API}/jobs/{archived}/restore", json={}, headers=headers(1)).status_code == 200
    restored = client.get(API + CUT).json()
    assert (restored["total"], restored["applied"], restored["completed_interviews"]) == (7, 4, 4)


def test_recent_order_and_query_failure(app, client, monkeypatch):
    monkeypatch.setattr(routes, "utc_now", lambda: NOW)
    assert client.get(API + CUT).json()["total"] == 0
    assert client.get(API + "/dashboard?time_zone=Invalid").status_code == 422
    with runtime.write_transaction(app.state.engine) as connection:
        company_id = employer(connection)
        ids = [seed_job(connection, company_id, index) for index in range(11)]
    assert [item["id"] for item in client.get(API + CUT).json()["recent"]] == ids[:10]
    assert client.patch(f"{API}/companies/{company_id}", json={"name": "更新"}, headers=headers(1)).status_code == 200
    assert [item["id"] for item in client.get(API + CUT).json()["recent"]] == ids[:10]
    result = client.post(API + "/interviews", json={"job_id": ids[-1], "expected_job_version": 1, "round": 1}, headers=headers())
    assert result.status_code == 201
    assert [item["id"] for item in client.get(API + CUT).json()["recent"]] == [ids[-1], *ids[:9]]
    with runtime.write_transaction(app.state.engine) as connection:
        connection.exec_driver_sql("DROP TABLE interview")
    failure = client.get(API + CUT)
    assert failure.status_code == 503 and "total" not in failure.json()
