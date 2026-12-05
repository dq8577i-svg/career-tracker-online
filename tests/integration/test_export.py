import csv
from io import StringIO

from src.infrastructure.database import runtime
from src.infrastructure.database.tables import company, job
from src.modules.export import routes
from test_jobs import API, app, client


NOW = "2026-01-01T18:00:00.000Z"


def test_export_cross_page_fields_byte_format_time_zone_and_reconfirmation(app, client, monkeypatch):
    with runtime.write_transaction(app.state.engine) as connection:
        employer = connection.execute(company.insert().values(owner_id=1,
            name='合成,"组织"', created_at=NOW, updated_at=NOW,
        ).returning(company.c.id)).scalar_one()
        for index in range(23):
            connection.execute(job.insert().values(owner_id=1,
                name=" =1+1" if index == 0 else f"合成岗位 {index}", company_id=employer,
                city="上海", status="APPLIED", application_confirmed=1,
                applied_at=NOW if index == 0 else None, applied_date="2026-01-04" if index == 1 else None,
                created_at=NOW, business_updated_at=NOW, jd="排除原文", salary_raw="排除薪资", personal_notes="排除备注",
            ))
        connection.execute(job.insert().values(owner_id=1,
            name="归档岗位", company_id=employer, city="上海", archived_at=NOW, created_at=NOW, business_updated_at=NOW,
        ))
    def preview(filters):
        return client.post(API + "/jobs-export/preview?time_zone=Asia%2FShanghai", json=filters).json()

    def download(token):
        return client.post(API + "/jobs-export/download", json={"token": token})

    current = preview({"city": "上海"})
    assert current["total"] == 23
    response = download(current["token"])
    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in response.content
    rows = list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0] == routes.COLUMNS == current["columns"]
    assert len(rows) == 24 and all(len(row) == 9 for row in rows)
    assert rows[1] == ["' =1+1", '合成,"组织"', "上海", "", "", "已投递", "2026-01-02", "", "否"]
    assert rows[2][6] == "2026-01-04"
    assert "排除" not in response.content.decode()
    with runtime.write_transaction(app.state.engine) as connection:
        connection.execute(job.update().where(job.c.id == 1).values(name="更新"))
    assert download(current["token"]).json()["code"] == "PREVIEW_CHANGED"
    archived = preview({"archive": "archived"})
    assert archived["total"] == 1
    assert "归档岗位" in download(archived["token"]).content.decode()
    assert client.post(API + "/jobs-export/preview?time_zone=Invalid", json={}).status_code == 422
    monkeypatch.setattr(routes, "utc_now", lambda: "2100-01-01T00:00:00.000Z")
    assert download(archived["token"]).status_code == 410
