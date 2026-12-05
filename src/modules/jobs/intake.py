import re
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import Field

from src.modules.jobs.models import Input, validated_url
from src.modules.jobs.routes import engine_for


router = APIRouter(prefix="/api/v1")
LABELS = {
    "name": ("岗位名称", "岗位", "职位", "职位名称"),
    "company_name": ("公司名称", "公司", "用人单位"),
    "city": ("工作地点", "地点", "城市"),
    "salary_raw": ("薪资", "薪酬", "待遇"),
    "source": ("来源", "招聘平台"),
    "source_url": ("来源链接", "职位链接", "链接"),
}
CITIES = frozenset("北京 上海 广州 深圳 杭州 成都 重庆 苏州 南京 武汉 西安 天津 远程".split())
SALARY = re.compile(r"面议|(?:底薪|最高)?\d+(?:[-–]\d+)?(?:[kK]|万/年|元/天)(?:·\d+薪|以上|\+提成)?")
CURRENCY = re.compile(r"^(?:人民币|CNY|￥|¥)\s*", re.I)
SIMPLE_PAY = re.compile(r"(\d{1,7})(?:[-–](\d{1,7}))?([kK万]?)(?:元)?(?:/(小时|时|日|天|月|年))?(?:[·×](\d{1,2})薪)?")


class IntakeText(Input):
    text: Annotated[str, Field(min_length=1, max_length=50000)]


def salary_candidate(raw):
    pay_type = None
    if raw.startswith("最高"):
        pay_type, raw = "upper", raw.removeprefix("最高").strip()
    elif raw.endswith("以上"):
        pay_type, raw = "lower", raw.removesuffix("以上").strip()
    elif raw.startswith("底薪") and raw.endswith("+提成"):
        pay_type, raw = "mixed", raw.removeprefix("底薪").removesuffix("+提成").strip()
    explicit_currency = bool(CURRENCY.match(raw))
    raw = CURRENCY.sub("", raw).strip()
    if raw == "面议":
        return {"type": "negotiable"}
    match = SIMPLE_PAY.fullmatch(raw)
    if not match:
        return None
    left, right, scale, period, months = match.groups()
    factor = {"": 1, "k": 1000, "万": 10000}[scale.lower()]
    lo, hi = int(left) * factor, int(right or left) * factor
    if lo > hi or (right and pay_type) or (months and not 1 <= int(months) <= 24):
        return None
    result = {
        "type": pay_type or ("range" if right else "fixed"),
        "currency": "CNY" if explicit_currency else None,
        "period": {"小时": "hour", "时": "hour", "日": "day", "天": "day", "月": "month", "年": "year"}.get(period),
        "months": int(months) if months else None,
    }
    if pay_type != "upper":
        result["minimum_major"] = str(lo)
    if pay_type not in {"lower", "mixed"}:
        result["maximum_major"] = str(hi)
    return result


JD_HEADER = re.compile(r"^[ \t]*(?:#{1,6}\s+)?(?:岗位描述|职位描述|工作内容|岗位职责|工作职责|任职要求|职位要求|任职资格)[ \t]*(?:[：:]|$)")
METADATA = re.compile(
    r"^[ \t]*(?:工作地址|办公地址|详细地址|地址|上班地点|工作地点|招聘者|招聘顾问|"
    r"招聘联系人|联系人|联系电话|联系方式|福利待遇|职位福利|公司介绍)[ \t]*(?:[：:]|$)"
)
RECRUITER = re.compile(
    r"^.{1,25}?[·•｜|]\s*(?P<company>[^·•｜|：:]{2,80}?)\s*[·•｜|]\s*"
    r"(?:招聘专家|招聘顾问|招聘经理|招聘专员|招聘者|人事|HR(?:BP)?|猎头)\s*$", re.I
)
LABELED_RECRUITER = re.compile(r"^招聘者\s*[：:][^·•｜|]+[·•｜|]\s*(?P<company>[^·•｜|：:]+?)\s*[·•｜|]\s*\S.*$")
RECRUITER_AFFILIATION = re.compile(r"^(?P<company>[^·•｜|：:]+?)\s*[·•｜|]\s*(?:HR(?:BP)?|人事|招聘经理)\s*$", re.I)
RECRUITER_HEADING = re.compile(r"^#{1,6}\s+.+(?:刚刚活跃|今日活跃|近期活跃)\s*$")
PAGE_CONTROL = re.compile(
    r"(?:(?:取消)?收藏(?:[该此]?(?:岗位|职位))?|(?:立即|在线)(?:沟通|投递|申请)|"
    r"复制(?:岗位|职位)(?:信息|链接)|查看(?:岗位|职位)详情|公司评论)[ \t·•｜|/、]*"
)
SOURCE_HEADER = re.compile(rf"(?:{'|'.join(LABELS['source'])})\s*[：:]\s*\S")
MARKDOWN_TITLE = re.compile(r"^\*\*(?P<name>[^*]+)\*\*\s*(?P<pay>.*)$")
MARKDOWN_CITY = re.compile(r"^\s*-\s+\[(?P<city>[^\]]+)\]\(https?://[^)]*\)")
PRIVATE_DIGIT = re.compile(r"[\ue000-\uf8ff]")
COMPENSATION = re.compile(r"^\s*薪资待遇\s*[：:]\s*(?P<inline>.*)$")
ADDITIONAL_PAY = re.compile(r"\s*\+\s*(?:年终奖|奖金|绩效(?:奖金)?|提成(?:奖金)?|(?:[一二三四五六七八九十\d]+期)提成(?:奖金)?)")
ROLE = re.compile(
    r"(?:经理|工程师|实习生|顾问|设计师|运营|架构师|分析师|专员|助理|负责人)"
    r"(?:\s*[（(][^）)]{1,32}[）)])?$"
)
TITLE_AND_SALARY = re.compile(rf"[ \t]*(?P<name>[^：:]{{1,80}}?)[ \t]+(?P<salary_raw>{SALARY.pattern})[ \t]*")
HEADER_SEPARATOR = re.compile(r"[·•｜|]")
JOB_REQUIREMENT = re.compile(
    r"(?:\d+(?:\s*[-–—~至]\s*\d+)?\s*年(?:以上|以下)?|经验不限|在校生|应届生|"
    r"学历不限|高中|中专|大专|本科|硕士|博士)(?:及以上|及以下)?"
)


def header_cities(line):
    cities = HEADER_SEPARATOR.split(line, maxsplit=1)[0].strip()
    return cities if all(part.strip() in CITIES for part in re.split(r"[/／]", cities)) else None


def has_location_and_requirements(line):
    _, *details = HEADER_SEPARATOR.split(line)
    return header_cities(line) and any(JOB_REQUIREMENT.fullmatch(detail.strip()) for detail in details)


def is_page_control(text):
    text = text.strip().strip("*").strip()
    offset = 0
    while match := PAGE_CONTROL.match(text, offset):
        offset = match.end()
        if offset == len(text):
            return True
    return False


def extract(text):
    fields = {}
    disputed = []
    candidates = []
    lines = list(re.finditer(r"(?m)^[^\r\n]+", text))
    headings = [i for i, line in enumerate(lines) if JD_HEADER.match(line[0])]
    info = lines[:headings[0]] if headings else lines
    title_index = next((i for i, line in enumerate(info)
                        if line[0].strip() and not SOURCE_HEADER.match(line[0].strip())), len(info))
    title_line = info[title_index] if title_index < len(info) else None
    pay_candidates = {}
    undecoded_pay = False

    def value_entry(value, start, end):
        return {"value": value, "start": start, "end": end}

    def record_salary(raw, start, base=None):
        nonlocal undecoded_pay
        value = raw.strip()
        if PRIVATE_DIGIT.search(value):
            undecoded_pay = True
        elif value:
            start += len(raw) - len(raw.lstrip())
            key = value.casefold()
            entry, previous_base = pay_candidates.get(key, (value_entry(value, start, start + len(value)), None))
            pay_candidates[key] = (entry, previous_base or base)

    for field, labels in LABELS.items():
        label = "|".join(labels)
        matches = list(re.finditer(rf"(?m)^[ \t]*(?:{label})[ \t]*[：:][ \t]*([^\r\n]+)", text[:info[-1].end()] if headings and info else "" if headings else text))
        if field == "salary_raw":
            for match in matches:
                record_salary(match[1], match.start(1))
            continue
        values = {match[1].strip() for match in matches if match[1].strip()}
        if len(values) > 1:
            disputed.append(field)
        elif values:
            match = next(m for m in matches if m[1].strip())
            fields[field] = value_entry(match[1].strip(), match.start(1), match.end(1))

    if headings:
        segments = []
        active = False
        for line in lines[headings[0]:]:
            stripped = line[0].strip()
            if RECRUITER_HEADING.fullmatch(stripped) or re.fullmatch(r"\*\*工作地址\*\*", stripped):
                break
            if JD_HEADER.match(line[0]):
                active = True
            elif METADATA.match(line[0]) or RECRUITER.fullmatch(stripped):
                active = False
            if active and not is_page_control(stripped) and not stripped.startswith("[image]("):
                segments.append(line)
        if segments:
            start, end = segments[0].start(), segments[-1].end()
            parts = [segments[0][0]]
            for previous, current in zip(segments, segments[1:]):
                gap = text[previous.end():current.start()]
                parts.extend([gap if not gap.strip() else "\n\n", current[0]])
            fields["jd"] = value_entry("".join(parts), start, end)

    standalone = [line for line in info if line[0].strip() and not re.search("[：:]", line[0])]
    salaries = [line for line in standalone if SALARY.fullmatch(line[0].strip())]
    for line in salaries:
        record_salary(line[0], line.start())
    # Copies can omit salary. A following location/experience/education row also anchors the title.
    location_predecessors = {
        previous.start() for previous, current in zip(info, info[1:])
        if has_location_and_requirements(current[0])
    }
    inline = TITLE_AND_SALARY.fullmatch(title_line[0]) if title_line else None
    if inline:
        if is_page_control(inline["name"]) or not (ROLE.search(inline["name"]) or title_line.start() in location_predecessors):
            inline = None
        else:
            record_salary(inline["salary_raw"], title_line.start() + inline.start("salary_raw"))
    positions = [
        line for line in standalone[:5]
        if len(line[0].strip()) <= 80 and not RECRUITER.fullmatch(line[0].strip())
        and not header_cities(line[0]) and not SALARY.fullmatch(line[0].strip()) and not is_page_control(line[0])
        and not (inline and line is title_line)
        and (
            (line.start() in location_predecessors and (line is title_line or ROLE.search(line[0].strip())))
            or (ROLE.search(line[0].strip()) and any(0 < salary.start() - line.start() < 120 for salary in salaries))
        )
    ]
    for field, pool in (
        ("city", [line for line in standalone if header_cities(line[0])]),
        ("company_name", [line for line in standalone if line[0].strip().endswith(("有限公司", "工作室"))]),
        ("name", positions),
    ):
        possibilities = {
            header_cities(line[0]) if field == "city" else line[0].strip(): (
                (line.end() - len(line[0].lstrip()), line.start() + len(line[0].rstrip()))
                if field == "name" else (line.start(), line.end())
            )
            for line in pool
        }
        if inline and field == "name":
            offset = title_line.start() + inline.start(field)
            name = inline[field].strip()
            offset += len(inline[field]) - len(inline[field].lstrip())
            possibilities[name] = (offset, offset + len(name))
        if field not in fields and field not in disputed:
            if len(possibilities) == 1:
                value, (start, end) = next(iter(possibilities.items()))
                fields[field] = value_entry(value, start, end)
            elif len(possibilities) > 1:
                disputed.append(field)

    if title_line and (title := MARKDOWN_TITLE.fullmatch(title_line[0])):
        city_lines = [(line, match) for line in info[title_index + 1:title_index + 5] if (match := MARKDOWN_CITY.match(line[0]))]
        if len(city_lines) == 1 and city_lines[0][1]["city"] in CITIES:
            line, city = city_lines[0]
            raw = title["pay"].strip()
            if "city" not in fields and "city" not in disputed:
                fields["city"] = value_entry(city["city"], line.start() + city.start("city"), line.start() + city.end("city"))
            name = title["name"].strip()
            has_pay = bool(SALARY.fullmatch(raw) or PRIVATE_DIGIT.search(raw))
            if name and not is_page_control(name) and (ROLE.search(name) or has_pay):
                if "name" not in fields and "name" not in disputed:
                    start = title_line.start() + title.start("name") + len(title["name"]) - len(title["name"].lstrip())
                    fields["name"] = value_entry(name, start, start + len(name))
                if has_pay:
                    record_salary(title["pay"], title_line.start() + title.start("pay"))

    compensation_base = None
    if headings:
        for index, line in enumerate(lines):
            label = COMPENSATION.match(line[0])
            if not label:
                continue
            if label["inline"]:
                start = line.start() + label.start("inline")
                value = label["inline"]
            elif index + 1 < len(lines):
                following = lines[index + 1]
                value = following[0].lstrip()
                start = following.end() - len(value)
            else:
                continue
            base = SALARY.match(value)
            if base:
                end = base.end()
                while bonus := ADDITIONAL_PAY.match(value, end):
                    end = bonus.end()
                if end == len(value) or value[end] in " +，,；;。":
                    record_salary(value[:end], start, base[0])
            elif PRIVATE_DIGIT.search(value):
                record_salary(value, start)

    if len(pay_candidates) > 1 or undecoded_pay:
        disputed.append("salary_raw")
    elif pay_candidates:
        fields["salary_raw"], compensation_base = next(iter(pay_candidates.values()))

    if "company_name" not in fields:
        seen = set()
        for index, line in enumerate(lines):
            text_line = line[0].strip()
            match = LABELED_RECRUITER.fullmatch(text_line) or RECRUITER.fullmatch(text_line)
            if not match and index and RECRUITER_HEADING.fullmatch(lines[index - 1][0].strip()):
                match = RECRUITER_AFFILIATION.fullmatch(text_line)
            if match and match["company"].strip() not in seen:
                company = match["company"].strip()
                seen.add(company)
                offset = line.start() + line[0].index(text_line)
                start = offset + match.start("company") + len(match["company"]) - len(match["company"].lstrip())
                candidates.append(value_entry(company, start, start + len(company)))

    if "source_url" in fields:
        try:
            validated_url(fields["source_url"]["value"])
        except ValueError:
            del fields["source_url"]
            disputed.append("source_url")
    pay = fields.get("salary_raw")
    return {"fields": fields, "disputed": disputed, "company_candidates": candidates,
            "salary": salary_candidate(compensation_base or pay["value"]) if pay else None}


@router.post("/job-intake/preview", dependencies=[Depends(engine_for)])
def preview(body: IntakeText):
    return extract(body.text)
