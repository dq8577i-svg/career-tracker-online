import logging

from test_jobs import API, app, client, headers


def test_local_origin_json_and_log_redaction(client, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        record = {"name": "O'Reilly 私有合成", "jd": "合成正文不进日志", "new_company": {"name": "合成公司"}}
        foreign = client.post(API + "/jobs", json=record, headers={**headers(), "Origin": "https://example.test"})
        assert foreign.status_code == 403 and foreign.json()["code"] == "INVALID_ORIGIN"
        wrong_media = client.post(API + "/jobs", data={"name": "合成"}, headers=headers())
        assert wrong_media.status_code == 400
        created = client.post(API + "/jobs", json=record, headers={**headers(), "Origin": "http://127.0.0.1:8765"})
        assert created.status_code == 201
        matched = client.get(API + "/jobs", params={"q": "O'Reilly 私有合成"})
        assert matched.json()["total"] == 1
        assert client.get(API + "/jobs", params={"q": "%"}).json()["total"] == 0
        assert client.get(API + "/jobs", headers={"Host": "example.test"}).status_code == 400
        assert client.get("/career.sqlite3").status_code == 404
        assert client.get("/instance.lock").status_code == 404
    assert "error=INVALID_ORIGIN" in caplog.text
    assert "O'Reilly 私有合成" not in caplog.text
    assert "合成正文不进日志" not in caplog.text
