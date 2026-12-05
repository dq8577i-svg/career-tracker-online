import pytest
from sqlalchemy import select

from src.infrastructure.database.tables import job
from src.modules.jobs.intake import extract
from test_jobs import API, app, client, create, headers, read


def test_normalized_companies_and_jobs_recheck_without_merge(client):
    first = create(client, name="ＡＩ 产品经理", new_company={"name": "远川　科技"})
    first_company = read(client, first)["company_id"]
    search = client.get(API + "/companies", params={"q": "远川  科技"}).json()
    assert [(item["id"], item["job_count"]) for item in search] == [(first_company, 1)]
    draft = {"name": "ai 产品经理", "new_company": {"name": "远川 科技"}}
    conflict = client.post(API + "/jobs", json=draft, headers=headers())
    assert conflict.status_code == 409
    confirmation = conflict.json()["duplicate_confirmation"]
    assert [row["id"] for row in confirmation["company_matches"]] == [first_company]
    assert [row["id"] for row in confirmation["matches"]] == [first]
    second = create(client, **draft, confirm_possible_duplicate=True, duplicate_confirmation_token=confirmation["token"])
    second_company = read(client, second)["company_id"]
    assert second_company != first_company
    review = client.get(API + "/companies/duplicates").json()
    assert [[item["id"] for item in group] for group in review] == [[first_company, second_company]]
    updated = client.post(API + "/jobs", json={"name": "AI 产品经理", "company_id": first_company}, headers=headers())
    assert updated.status_code == 409
    assert [row["id"] for row in updated.json()["duplicate_confirmation"]["matches"]] == [first, second]


def test_local_intake_source_and_integer_salary_roundtrip(app, client):
    raw = "职位：资深产品经理\n公司：本机验证公司\n地点：上海\n来源：官网\n薪资：14-16K·13薪\n岗位职责：推进交付。"
    preview = client.post(API + "/job-intake/preview", json={"text": raw}).json()
    assert preview["fields"]["name"]["value"] == "资深产品经理"
    assert preview["fields"]["source"]["value"] == "官网"
    source = preview["fields"]["company_name"]
    assert raw[source["start"]:source["end"]] == "本机验证公司"
    assert preview["salary"] == {
        "type": "range", "currency": None, "period": None, "months": 13,
        "minimum_major": "14000", "maximum_major": "16000",
    }
    assert client.get(API + "/jobs").json()["total"] == 0
    draft = {"name": "资深产品经理", "new_company": {"name": "本机验证公司"}}
    salary = {"type": "range", "currency": "CNY", "period": "month", "months": 13, "min": "1400000", "max": "1600000"}
    invalid = client.post(API + "/jobs", json={**draft, "salary": {**salary, "min": "1700000"}}, headers=headers())
    assert invalid.status_code == 422
    saved = create(client, **draft, intake_raw_text=raw, salary_raw="14-16K·13薪", salary=salary)
    assert read(client, saved)["salary"] == salary
    assert read(client, saved)["intake_raw_text"] == raw
    with app.state.engine.connect() as connection:
        assert connection.scalar(select(job.c.salary_min).where(job.c.id == saved)) == 1400000
    cleared = client.patch(f"{API}/jobs/{saved}", json={"intake_raw_text": None}, headers=headers(1))
    assert cleared.status_code == 200
    assert read(client, saved)["intake_raw_text"] is None
    assert read(client, saved)["salary"] == salary


def test_ambiguous_labels_and_unsafe_url_are_reported_without_values(client):
    response = client.post(API + "/job-intake/preview", json={
        "text": "公司：甲\n公司：乙\n链接：ftp://example.test\n薪资：面议",
    })
    assert response.status_code == 200
    content = response.json()
    assert set(content["disputed"]) == {"company_name", "source_url"}
    assert "company_name" not in content["fields"] and "source_url" not in content["fields"]
    assert content["salary"] == {"type": "negotiable"}
    compact = client.post(API + "/job-intake/preview", json={"text": "测试工程师\n成都/重庆\n底薪8K+提成"}).json()
    assert compact["fields"]["city"]["value"] == "成都/重庆"
    assert compact["salary"]["type"] == "mixed"
    assert compact["salary"]["minimum_major"] == "8000" and "maximum_major" not in compact["salary"]
    for raw, kind, field in [("最高25K", "upper", "maximum_major"), ("15K以上", "lower", "minimum_major")]:
        salary = client.post(API + "/job-intake/preview", json={"text": "薪资：" + raw}).json()["salary"]
        assert salary["type"] == kind and field in salary and salary["currency"] is None


def test_company_decision_and_job_duplicate_are_independent(client):
    first = create(client, name="AI 产品经理", new_company={"name": "小数汇智"}, source="官网",
                   source_job_id="ID-01", source_url="https://example.test/jobs")
    employer = read(client, first)["company_id"]
    create(client, name="产品运营", company_id=employer, source_url="https://example.test/jobs")
    create(client, name="AI 产品经理", new_company={"name": "麦富士"})
    draft = {"name": "数据产品经理", "new_company": {"name": "小数汇智"}}
    reply = client.post(API + "/jobs", json=draft, headers=headers())
    assert reply.status_code == 409 and reply.json()["code"] == "CONFIRM_NEW_COMPANY"
    assert reply.json()["duplicate_confirmation"]["matches"] == []
    new = create(client, **draft, acknowledged_company_ids=[employer])
    assert read(client, new)["company_id"] != employer
    stale = client.post(API + "/jobs", json={**draft, "name": "用户运营", "acknowledged_company_ids": [employer]},
                        headers=headers())
    assert stale.json()["code"] == "CONFIRM_NEW_COMPANY"
    hard = client.post(API + "/jobs", json={**draft, "source": "官网", "source_job_id": "ID-01"},
                       headers=headers())
    assert hard.json()["code"] == "DUPLICATE_JOB"


def test_compact_listing_keeps_jd_sections_and_treats_recruiter_company_as_candidate(client):
    raw = """AI产品经理（Agent方向）

15-25K·13薪
杭州 · 1-3年 · 本科
王女士 · 麦富士 · 招聘专家

职位描述
负责AI产品需求分析及业务系统建设。

岗位职责：
1、负责地址管理业务。

任职要求
具备产品设计及数据分析能力。

地址：杭州市余杭区某产业园"""
    result = client.post(API + "/job-intake/preview", json={"text":raw}).json()
    fields = result["fields"]
    assert (fields["name"]["value"], fields["city"]["value"], fields["salary_raw"]["value"]) == (
        "AI产品经理（Agent方向）", "杭州", "15-25K·13薪",
    )
    [candidate] = result["company_candidates"]
    assert candidate["value"] == raw[candidate["start"]:candidate["end"]] == "麦富士"
    assert "company_name" not in fields
    jd = fields["jd"]["value"]
    assert all(part in jd for part in ("职位描述", "负责地址管理业务", "任职要求", "数据分析"))
    assert not any(part in jd for part in ("王女士", "杭州市余杭区", "15-25K"))


def test_boss_style_title_without_salary_requires_header_evidence(client):
    raw = "产品经理\r\n杭州 · 3-5年 · 本科\r\n\r\n职位描述：\r\n岗位职责：\r\n负责产品设计。"
    result = client.post(API + "/job-intake/preview", json={"text": raw}).json()
    fields = result["fields"]
    name = fields["name"]
    assert name["value"] == raw[name["start"]:name["end"]] == "产品经理"
    assert fields["city"]["value"] == "杭州"
    assert "负责产品设计。" in fields["jd"]["value"]
    assert "salary_raw" not in fields

    for ambiguous in (
        "欢迎联系我们的产品经理\n杭州 · 滨江区\n职位描述：\n负责产品设计。",
        "王女士 · 示例公司 · 招聘经理\n杭州 · 3-5年 · 本科\n职位描述：\n负责产品设计。",
        "杭州 · 3-5年 · 本科\n职位描述：\n产品经理",
    ):
        fields = client.post(API + "/job-intake/preview", json={"text": ambiguous}).json()["fields"]
        assert "name" not in fields


def test_boss_text_and_same_line_salary_header(client):
    text = "ai产品经理\n杭州 · 3-5年 · 本科\n\n职位描述：\n岗位责\n负责 AI 应⽤。\n任职要求\n本科及以上。\n\n地址：杭州某园区\n\n招聘者：某先生 · 示例科技 · 人事"
    result = client.post(API + "/job-intake/preview", json={"text": text}).json()
    fields = result["fields"]
    assert fields["name"]["value"] == "ai产品经理"
    assert fields["city"]["value"] == "杭州"
    assert "salary_raw" not in fields and "company_name" not in fields
    [company] = result["company_candidates"]
    assert company["value"] == text[company["start"]:company["end"]] == "示例科技"
    assert "任职要求\n本科及以上。" in fields["jd"]["value"]
    assert "某园区" not in fields["jd"]["value"] and "某先生" not in fields["jd"]["value"]

    header = "产品经理 10-15K\n杭州 · 3-5年 · 本科\n职位描述：负责产品设计。"
    merged = client.post(API + "/job-intake/preview", json={"text": header}).json()["fields"]
    for key, expected in (("name", "产品经理"), ("salary_raw", "10-15K")):
        field = merged[key]
        assert field["value"] == header[field["start"]:field["end"]] == expected


def test_boss_rich_copy_preserves_jd_and_flags_unknown_salary(client):
    raw = (
        "**海外应用运营**\ue032-\ue036K\n\n- [杭州](https://example.com/city)\n- 本科\n"
        "### 职位描述\n- 社区类\n**公司评论复制岗位信息**\n负责海外增长。\n"
        "核心职责\n运营活动。\n任职要求：\n本科。\n加分项\n海外市场经验。\n"
        "[image](https://example.com/avatar)\n## 某女士刚刚活跃\n示例信息技术 · HR\n**工作地址**\n某园区"
    )
    response = client.post(API + "/job-intake/preview", json={"text": raw})
    assert response.status_code == 200
    report = response.json()
    fields = report["fields"]
    for key, expected in (("name", "海外应用运营"), ("city", "杭州")):
        field = fields[key]
        assert field["value"] == raw[field["start"]:field["end"]] == expected
    assert report["disputed"] == ["salary_raw"]
    assert report["salary"] is None and "salary_raw" not in fields
    assert report["company_candidates"][0]["value"] == "示例信息技术"
    jd = fields["jd"]["value"]
    assert all(part in jd for part in ("负责海外增长", "核心职责", "海外市场经验"))
    assert not any(part in jd for part in ("公司评论", "[image]", "某女士", "某园区"))


def test_boss_title_and_compensation_with_recruiter_role(client):
    raw = (
        "AI产品经理-互动体验\n杭州 · 3-5年 · 本科\n\n职位描述：\n负责运营。\n"
        "薪资待遇：\n10-12k+年终奖+三期提成奖金+ 入职缴纳五险一金；\n"
        "地址：某园区\n招聘者：某先生 · 示例科技 · 品牌部总监"
    )
    report = client.post(API + "/job-intake/preview", json={"text": raw}).json()
    assert report["fields"]["name"]["value"] == "AI产品经理-互动体验"
    assert report["fields"]["salary_raw"]["value"] == "10-12k+年终奖+三期提成奖金"
    assert report["salary"]["minimum_major"] == "10000"
    assert report["salary"]["maximum_major"] == "12000"
    assert report["company_candidates"][0]["value"] == "示例科技"
    assert "示例科技" not in report["fields"]["jd"]["value"]


@pytest.mark.parametrize("prefix", ["", "来源：BOSS\n", "招聘平台: BOSS\n来源：BOSS\n"])
def test_title_after_source_metadata_has_exact_source_span(prefix):
    raw = prefix + "  会员产品经理  \n杭州 · 本科\n职位描述：\n负责示例产品。"
    field = extract(raw)["fields"]["name"]
    assert field["value"] == raw[field["start"]:field["end"]] == "会员产品经理"


@pytest.mark.parametrize(("header", "body", "expected", "disputed"), [
    ("", "薪资待遇：10-12K", "10-12K", False),
    ("", "薪资待遇：\n  10-12K\n薪资待遇：10-12k", "10-12K", False),
    ("", "薪资待遇：10-12K\n薪资待遇：18-20K", None, True),
    ("薪资：10-12K\n", "薪资待遇：18-20K", None, True),
    ("", "", None, False),
])
def test_salary_candidates_need_a_unique_supported_value(header, body, expected, disputed):
    raw = "产品经理\n杭州 · 本科\n" + header + "职位描述：\n负责示例产品。\n" + body
    report = extract(raw)
    field = report["fields"].get("salary_raw")
    assert ("salary_raw" in report["disputed"]) is disputed
    if expected is None:
        assert field is None and report["salary"] is None
    else:
        assert field["value"] == raw[field["start"]:field["end"]] == expected


@pytest.mark.parametrize(("title", "location", "expected"), [
    ("**收藏职位**", "- [杭州](https://example.test/city)", None),
    ("**立即沟通 / 收藏该岗位** 10-12K", "- [杭州](https://example.test/city)", None),
    ("收藏岗位", "杭州 · 本科", None),
    ("**收藏功能产品经理**", "- [杭州](https://example.test/city)", "收藏功能产品经理"),
    ("**岗位信息**", "- [杭州](https://example.test/city)", None),
    ("产品经理", "欢迎投递", None),
])
def test_platform_actions_and_unconfirmed_headings_are_not_job_titles(title, location, expected):
    raw = f"{title}\n{location}\n### 职位描述\n负责示例产品。"
    field = extract(raw)["fields"].get("name")
    if expected is None:
        assert field is None
    else:
        assert field["value"] == raw[field["start"]:field["end"]] == expected
