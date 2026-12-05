from concurrent.futures import ThreadPoolExecutor
from itertools import product
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from src.app.errors import DomainError
from src.infrastructure.database import runtime
from src.infrastructure.database.tables import history, interview, receipt
from src.modules.jobs.process_rules import business_zone, chronology
from test_jobs import API, app, client, create, headers, read


PAST = "2026-01-01T00:00:00.000Z"
EDGES = {
    "SAVED": {"APPLIED", "WITHDRAWN"}, "APPLIED": {"INTERVIEWING", "OFFER", "REJECTED", "WITHDRAWN"},
    "INTERVIEWING": {"OFFER", "REJECTED", "WITHDRAWN"}, "OFFER": {"ACCEPTED", "REJECTED", "WITHDRAWN"},
    "ACCEPTED": set(), "REJECTED": set(), "WITHDRAWN": set(),
}


def initial(client, state, **extra):
    return create(client, name=f"岗位 {state}", new_company={"name": f"示例 {uuid4().hex}"},
                  initial={"status": state, "basis": "已知历史", **extra})


def post(client, identifier, action, version, body, key=None):
    return client.post(f"{API}/jobs/{identifier}/{action}", json=body, headers=headers(version, key=key))


def transition(client, identifier, version, target, key=None):
    data = {"target": target, "occurred_at": PAST}
    if target == "APPLIED":
        data["application_channel"] = "网站"
    if target in {"REJECTED", "WITHDRAWN"}:
        data["reason"] = "合成原因"
    return post(client, identifier, "transitions", version, data, key)


def events(client, identifier):
    result = client.get(f"{API}/jobs/{identifier}/history")
    assert result.status_code == 200
    return result.json()


def test_all_49_state_pairs(client):
    for source, target in product(EDGES, repeat=2):
        identifier = initial(client, source)
        response = transition(client, identifier, 1, target)
        expected_status = 200 if target == source or target in EDGES[source] else 409
        assert response.status_code == expected_status, (source, target, response.text)
        changed = target in EDGES[source]
        assert read(client, identifier)["status"] == (target if changed else source)
        assert len(events(client, identifier)) == (2 if changed else 1)


def test_state_and_receipt_rollback(app, client):
    identifier = initial(client, "APPLIED")
    for table in ("status_history", "operation_receipt"):
        with runtime.write_transaction(app.state.engine) as connection:
            connection.exec_driver_sql(f"""
                CREATE TRIGGER test_abort BEFORE INSERT ON {table}
                BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END
            """)
        key = uuid4()
        outcome = transition(client, identifier, 1, "OFFER", key)
        assert outcome.status_code == 500
        assert read(client, identifier)["version"] == 1
        assert read(client, identifier)["status"] == "APPLIED"
        assert len(events(client, identifier)) == 1
        assert client.get(f"{API}/operations/{key}").status_code == 404
        with runtime.write_transaction(app.state.engine) as connection:
            connection.exec_driver_sql("DROP TRIGGER test_abort")
    assert transition(client, identifier, 1, "OFFER").status_code == 200


def test_independent_concurrent_transitions_and_success_replay(client):
    identifier = initial(client, "APPLIED")
    barrier = Barrier(2)

    def submit(target):
        key = uuid4()
        barrier.wait(3)
        return target, key, transition(client, identifier, 1, target, key)

    with ThreadPoolExecutor(2) as executor:
        first = executor.submit(submit, "OFFER")
        second = executor.submit(submit, "INTERVIEWING")
        results = [first.result(timeout=8), second.result(timeout=8)]
    assert sorted(response.status_code for _, _, response in results) == [200, 412]
    target, key, success = next(result for result in results if result[2].status_code == 200)
    assert transition(client, identifier, 1, target, key).json() == success.json()
    conflict = transition(client, identifier, 1, "WITHDRAWN", key)
    assert conflict.status_code == 409 and conflict.json()["code"] == "KEY_REUSED"
    assert len(events(client, identifier)) == 2


def test_date_precision_unknown_history_and_correction(app, client):
    identifier = initial(client, "INTERVIEWING", occurred={"date": "2026-01-02"})
    before = events(client, identifier)[0]
    assert not read(client, identifier)["application_confirmed"]
    assert before["occurred"] == {"timestamp": None, "date": "2026-01-02"}
    assert transition(client, identifier, 1, "OFFER").status_code == 422
    fact = post(client, identifier, "application-fact", 1, {
        "basis": "存在实际记录", "applied": {"date": "2025-12-31"}, "channel": "网站",
    })
    assert fact.status_code == 200
    assert read(client, identifier)["applied"] == {"timestamp": None, "date": "2025-12-31"}
    assert events(client, identifier) == [before]
    with app.state.engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT application_basis FROM job WHERE id=?", (identifier,)).scalar_one() == "存在实际记录"
    refused = post(client, identifier, "corrections", 2, {"event_id": before["id"], "target": "SAVED", "reason": "测试"})
    assert refused.json()["code"] == "CORRECTION_DEPENDENCY"
    corrected = post(client, identifier, "corrections", 2, {"event_id": before["id"], "target": "APPLIED", "reason": "测试"})
    assert corrected.status_code == 200
    latest, original = events(client, identifier)
    assert latest["corrects_id"] == original["id"] and not original["effective"]
    assert latest["occurred"] == original["occurred"] == before["occurred"]
    assert read(client, identifier)["application_confirmed"]


def test_correction_respects_completed_interview_and_pipeline(app, client):
    identifier = initial(client, "INTERVIEWING")
    event = events(client, identifier)[0]["id"]
    with runtime.write_transaction(app.state.engine) as connection:
        connection.execute(interview.insert().values(owner_id=1, job_id=identifier, round=1, execution="COMPLETED", result="PENDING",
                                                    actual_at=PAST, created_at=PAST, updated_at=PAST))
    response = post(client, identifier, "corrections", 1, {"event_id": event, "target": "APPLIED", "reason": "测试"})
    assert response.json()["code"] == "CORRECTION_DEPENDENCY"
    groups = client.get(API + "/pipeline").json()["groups"]
    assert [group["status"] for group in groups] == list(EDGES)
    assert groups[2]["items"][0]["id"] == identifier and groups[2]["total"] == 1
    assert client.get(API + "/pipeline?status=OFFER&page=2").json()["groups"][0]["page"] == 2



@pytest.mark.parametrize(("zone", "expected"), [
    ({}, 201),
    ({"time_zone": "America/Los_Angeles"}, 422),
    ({"time_zone": "Asia/Shanghai"}, 201),
    ({"time_zone": "Invalid/Zone"}, 422),
])
def test_mixed_precision_uses_business_zone(client, app, zone, expected):
    with app.state.engine.connect() as connection:
        before = connection.scalar(select(func.count()).select_from(history))
    response = client.post(f"{API}/jobs", headers=headers(), json={
        "name": "Time zone regression", "new_company": {"name": "Synthetic company"},
        "initial": {
            "status": "INTERVIEWING", "basis": "Synthetic history",
            "application_confirmed": True,
            "occurred": {"timestamp": "2026-01-01T18:00:00-08:00"},
            "applied": {"date": "2026-01-02"}, **zone,
        },
    })
    assert response.status_code == expected, response.text
    with app.state.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(history)) == before + (expected == 201)



def test_date_only_today_uses_business_zone_at_midnight_boundary():
    now = "2026-12-04T02:00:00.000Z"
    date_only = "2026-12-04"
    chronology(None, date_only, now, business_zone({}))
    with pytest.raises(DomainError) as error:
        chronology(None, date_only, now, business_zone({"time_zone": "America/Los_Angeles"}))
    assert error.value.status == 422
