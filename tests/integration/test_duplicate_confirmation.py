from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from uuid import uuid4

from sqlalchemy import func, select

from src.infrastructure.database import runtime
from src.infrastructure.database.tables import company, job, receipt
from test_jobs import API, app, client, create, headers, read


def prompt(response):
    assert response.status_code == 409
    assert response.json()["code"] == "POSSIBLE_DUPLICATE"
    result = response.json()["duplicate_confirmation"]
    assert (datetime.fromisoformat(result["expires_at"]) - datetime.fromisoformat(result["issued_at"])).total_seconds() == 300
    return result


def confirm(draft, warning):
    return {**draft, "confirm_possible_duplicate": True, "duplicate_confirmation_token": warning["token"]}


def update(client, identifier, version, draft):
    return client.patch(f"{API}/jobs/{identifier}", json=draft, headers=headers(version))


def test_hard_duplicate_precedes_valid_confirmation_and_covers_archived(client):
    existing = create(client, name="岗位", new_company={"name": "示例"})
    employer = read(client, existing)["company_id"]
    draft = {"name": "岗位", "company_id": employer, "source": "手工来源", "source_job_id": "固定编号"}
    first = prompt(client.post(API + "/jobs", json=draft, headers=headers()))
    assert [item["id"] for item in first["matches"]] == [existing]
    hard = create(client, name="另一岗位", company_id=employer, source=draft["source"], source_job_id=draft["source_job_id"])
    assert client.post(f"{API}/jobs/{hard}/archive", json={}, headers=headers(1)).status_code == 200
    response = client.post(API + "/jobs", json=confirm(draft, first), headers=headers())
    assert response.status_code == 409 and response.json()["code"] == "DUPLICATE_JOB"
    assert response.json()["duplicate"] == {"id": hard, "archived": True}
    assert "duplicate_confirmation" not in response.json()


def test_edit_confirmation_addresses_version_relabeling_and_reduction_to_empty(client):
    candidate = create(client, name="目标名称", new_company={"name": "原公司"})
    employer = read(client, candidate)["company_id"]
    subject = create(client, name="待编辑", company_id=employer)
    other = create(client, name="待编辑二", company_id=employer)
    draft = {"name": "目标名称"}
    first = prompt(update(client, subject, 1, draft))
    assert prompt(update(client, other, 1, confirm(draft, first)))["matches"] == first["matches"]
    assert read(client, other)["name"] == "待编辑二"
    relabel = client.patch(f"{API}/companies/{employer}", json={"name": "变更公司"}, headers=headers(1))
    assert relabel.status_code == 200
    [changed] = prompt(update(client, subject, 1, confirm(draft, first)))["matches"]
    assert (changed["id"], changed["name"], changed["company_name"], changed["archived"]) == (
        candidate, "目标名称", "变更公司", False,
    )
    assert update(client, subject, 1, {"city": "上海"}).status_code == 200
    assert update(client, subject, 1, confirm(draft, first)).status_code == 412
    second = prompt(update(client, subject, 2, draft))
    accepted = update(client, subject, 2, confirm(draft, second))
    assert accepted.status_code == 200 and read(client, subject)["name"] == "目标名称"

    both = prompt(update(client, other, 1, draft))
    assert [item["id"] for item in both["matches"]] == [candidate, subject]
    assert update(client, candidate, 1, {"name": "改为甲"}).status_code == 200
    assert update(client, subject, 3, {"name": "改为乙"}).status_code == 200
    empty = prompt(update(client, other, 1, confirm(draft, both)))
    assert empty["matches"] == []
    assert update(client, other, 1, confirm(draft, empty)).status_code == 200


def test_successful_token_cannot_be_consumed_again_if_matches_return_to_same_set(client):
    candidate = create(client, name="同名岗位", new_company={"name": "示例"})
    employer = read(client, candidate)["company_id"]
    draft = {"name": "同名岗位", "company_id": employer}
    first = prompt(client.post(API + "/jobs", json=draft, headers=headers()))
    payload = confirm(draft, first)
    key = uuid4()
    committed = client.post(API + "/jobs", json=payload, headers=headers(key=key))
    assert committed.status_code == 201
    new_id = committed.json()["resource_id"]
    assert update(client, new_id, 1, {"name": "归为另一名称"}).status_code == 200
    replay = client.post(API + "/jobs", json=payload, headers=headers(key=key))
    assert replay.status_code == 201 and replay.json() == committed.json()
    rejected = client.post(API + "/jobs", json=payload, headers=headers())
    assert prompt(rejected)["matches"] == first["matches"]
    assert "本次确认已使用" in rejected.json()["message"]
    assert client.get(API + "/jobs").json()["total"] == 2


def test_confirmation_is_consumed_atomically_with_new_company_and_receipt(app, client):
    create(client, name="来源岗位", new_company={"name": "同名公司"})
    draft = {"name": "来源岗位", "new_company": {"name": "同名公司", "industry": "独立行业"}}
    payload = confirm(draft, prompt(client.post(API + "/jobs", json=draft, headers=headers())))
    key = uuid4()
    with runtime.write_transaction(app.state.engine) as conn:
        conn.exec_driver_sql("""CREATE TRIGGER synthetic_receipt_fault BEFORE INSERT ON operation_receipt
            BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
    failed = client.post(API + "/jobs", json=payload, headers=headers(key=key))
    assert failed.status_code == 500
    assert client.get(f"{API}/operations/{key}").status_code == 404
    with runtime.write_transaction(app.state.engine) as conn:
        assert [conn.scalar(select(func.count()).select_from(table)) for table in (company, job, receipt)] == [1, 1, 1]
        conn.exec_driver_sql("DROP TRIGGER synthetic_receipt_fault")
    barrier = Barrier(2)

    def submit(key):
        barrier.wait(3)
        return client.post(API + "/jobs", json=payload, headers=headers(key=key))

    with ThreadPoolExecutor(2) as pool:
        requests = [pool.submit(submit, item) for item in [key, uuid4()]]
        responses = [result.result(timeout=8) for result in requests]
    assert sorted(result.status_code for result in responses) == [201, 409]
    with app.state.engine.connect() as conn:
        assert [conn.scalar(select(func.count()).select_from(table)) for table in (company, job, receipt)] == [2, 2, 2]
        assert conn.scalar(select(func.count()).select_from(receipt)
                           .where(receipt.c.confirmation_digest.is_not(None))) == 1
