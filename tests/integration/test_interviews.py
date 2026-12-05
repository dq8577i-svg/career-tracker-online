from test_jobs import API, app, client, create, headers, read


PAST = "2026-01-01T00:00:00.000Z"
FUTURE = "2080-01-01T00:00:00.000Z"


def add(client, job_id, version, **extra):
    return client.post(API + "/interviews", headers=headers(), json={
        "job_id": job_id, "expected_job_version": version, "round": 1, **extra,
    })


def edit(client, identifier, version, **extra):
    return client.patch(f"{API}/interviews/{identifier}", headers=headers(version), json=extra)


def test_interview_groups_versions_and_independent_status(client):
    job_id = create(client, name="面试岗位", new_company={"name": "示例"})
    assert add(client, 999, 1).status_code == 404
    assert add(client, job_id, 1, result="PASSED").status_code == 422
    assert add(client, job_id, 1, execution="COMPLETED", actual_at=FUTURE).status_code == 422
    unscheduled = add(client, job_id, 1)
    assert unscheduled.status_code == 201
    assert add(client, job_id, 1).json()["code"] == "PARENT_VERSION_CONFLICT"
    scheduled = add(client, job_id, 2, scheduled_at=FUTURE).json()["resource_id"]
    overdue = add(client, job_id, 3, scheduled_at=PAST).json()["resource_id"]
    identifier = unscheduled.json()["resource_id"]
    assert edit(client, identifier, 11, action="cancel").status_code == 412
    assert edit(client, identifier, 1, action="cancel").status_code == 200
    assert edit(client, identifier, 2, scheduled_at=FUTURE).status_code == 409
    replacement = add(client, job_id, 5).json()["resource_id"]
    moved = edit(client, scheduled, 1, scheduled_at="2079-12-12T00:00:00Z")
    assert moved.status_code == 200
    done = edit(client, overdue, 1, action="complete", actual_at=PAST,
                questions="问题一\n问题二", review=" 第一段\n第二段 ")
    assert done.status_code == 200
    assert edit(client, overdue, 2, result="PASSED").status_code == 200
    assert edit(client, overdue, 3, scheduled_at=FUTURE).status_code == 409
    for group, expect in (
        ("upcoming", [scheduled]), ("unscheduled", [replacement]), ("overdue", []),
        ("history", [identifier, overdue]),
    ):
        group_page = client.get(API + "/interviews", params={"group": group, "as_of": "2026-07-01T00:00:00Z"}).json()
        assert [item["id"] for item in group_page["items"]] == expect
        assert group_page["as_of"] == "2026-07-01T00:00:00.000Z"
    detail = client.get(f"{API}/interviews/{overdue}").json()
    assert (detail["result"], detail["questions"], detail["review"]) == ("PASSED", "问题一\n问题二", " 第一段\n第二段 ")
    parent = read(client, job_id)
    assert parent["version"] == 9 and parent["status"] == "SAVED"
    assert client.post(f"{API}/jobs/{job_id}/archive", json={}, headers=headers(parent["version"])).status_code == 200
    assert client.get(API + "/interviews?group=history").json()["total"] == 0
    assert len(client.get(f"{API}/jobs/{job_id}/interviews").json()) == 4
    assert edit(client, overdue, 3, result="FAILED").json()["code"] == "ARCHIVED"
