from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.modules.jobs.process_rules import DEFAULT_BUSINESS_TIME_ZONE, precise_date, timestamp


Status = Literal["SAVED", "APPLIED", "INTERVIEWING", "OFFER", "ACCEPTED", "REJECTED", "WITHDRAWN"]
PositiveInt = Annotated[int, Field(ge=1, le=2**63 - 1)]
Text100 = Annotated[str, Field(max_length=100)]
Url = Annotated[str, Field(max_length=2048)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @field_validator("*")
    @classmethod
    def reject_nul(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("不允许空字符")
        return value


def required_name(value):
    if value is None or not value.strip():
        raise ValueError("名称不能为空")
    return value.strip()


def validated_url(value):
    if value is None:
        return None
    if any(char.isspace() or ord(char) < 32 for char in value) or "\\" in value:
        raise ValueError("请输入 HTTP 或 HTTPS 地址")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("请输入 HTTP 或 HTTPS 地址")
    _ = parts.port
    return value


class CompanyEdit(Input):
    name: Annotated[str, Field(min_length=1, max_length=160)] | None = None
    industry: Annotated[str, Field(max_length=120)] | None = None
    website: Url | None = None
    notes: Annotated[str, Field(max_length=4000)] | None = None

    _name = field_validator("name")(required_name)
    _website = field_validator("website")(validated_url)


class CompanyInput(CompanyEdit):
    name: Annotated[str, Field(min_length=1, max_length=160)]


class Salary(Input):
    min: Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,17})$")] | None = None
    max: Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,17})$")] | None = None
    currency: Literal["CNY", "USD", "HKD", "EUR", "GBP", "JPY"] | None = None
    period: Literal["hour", "day", "month", "year"] | None = None
    months: Annotated[int, Field(ge=1, le=24)] | None = None
    type: Literal["range", "fixed", "lower", "upper", "negotiable", "mixed", "unknown"]

    @model_validator(mode="after")
    def check_amounts(self):
        low, high = (int(value) if value is not None else None for value in (self.min, self.max))
        if (low is not None or high is not None) and not self.currency:
            raise ValueError("录入金额时需明确确认币种")
        if low is not None and high is not None and low > high:
            raise ValueError("最低薪资不得高于最高薪资")
        checks = {
            "range": low is not None and high is not None,
            "fixed": low is not None and low == high,
            "lower": low is not None and high is None,
            "upper": low is None and high is not None,
            "negotiable": low is None and high is None,
            "unknown": low is None and high is None,
            "mixed": high is None,
        }
        if not checks[self.type]:
            raise ValueError("薪资金额与薪资类型不一致")
        return self


class JobEdit(Input):
    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    city: Text100 | None = None
    source: Text100 | None = None
    source_job_id: Annotated[str, Field(max_length=255)] | None = None
    source_url: Url | None = None
    jd: Annotated[str, Field(max_length=50000)] | None = None
    salary_raw: Annotated[str, Field(max_length=160)] | None = None
    salary: Salary | None = None
    intake_raw_text: Annotated[str, Field(max_length=50000)] | None = None
    personal_notes: Annotated[str, Field(max_length=4000)] | None = None
    confirm_possible_duplicate: bool = False
    duplicate_confirmation_token: Annotated[str, Field(min_length=1, max_length=256)] | None = None

    _name = field_validator("name")(required_name)
    _source_url = field_validator("source_url")(validated_url)

    @field_validator("city", "source", "source_job_id")
    @classmethod
    def empty_to_null(cls, value):
        return (value.strip() or None) if value is not None else None


class FactTime(Input):
    timestamp: str | None = None
    date: str | None = None

    @field_validator("timestamp")
    @classmethod
    def timestamp_format(cls, value):
        return timestamp(value) if value is not None else None

    @field_validator("date")
    @classmethod
    def date_format(cls, value):
        return precise_date(value) if value is not None else None

    @model_validator(mode="after")
    def one_precision(self):
        if self.timestamp and self.date:
            raise ValueError("日期与时间戳仅能填写一项")
        return self


class BusinessDateInput(Input):
    time_zone: Annotated[str, Field(min_length=1, max_length=100)] = DEFAULT_BUSINESS_TIME_ZONE


class HistoricalFact(BusinessDateInput):
    applied: FactTime | None = None
    channel: Text100 | None = None
    basis: Annotated[str, Field(max_length=1000)]

    _basis = field_validator("basis")(required_name)

    @field_validator("channel")
    @classmethod
    def clean_channel(cls, value):
        return (value.strip() or None) if value is not None else None


class InitialHistory(HistoricalFact):
    status: Status
    occurred: FactTime | None = None
    application_confirmed: bool = False


class ChangeState(BusinessDateInput):
    target: Status
    occurred_at: str
    application_channel: Text100 | None = None
    reason: Annotated[str, Field(max_length=1000)] | None = None

    _occurred = field_validator("occurred_at")(timestamp)

    @field_validator("application_channel", "reason")
    @classmethod
    def clean_text(cls, value):
        return (value.strip() or None) if value is not None else None


class Correction(Input):
    event_id: PositiveInt
    target: Status
    reason: Annotated[str, Field(min_length=1, max_length=1000)]

    _reason = field_validator("reason")(required_name)


class JobCreate(JobEdit):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    company_id: PositiveInt | None = None
    new_company: CompanyInput | None = None
    acknowledged_company_ids: Annotated[list[PositiveInt], Field(max_length=100)] | None = None
    initial: InitialHistory | None = None

    @model_validator(mode="after")
    def choose_one_company(self):
        if (self.company_id is None) == (self.new_company is None):
            raise ValueError("请选择一个已有公司，或填写一个新公司")
        if len(self.model_fields_set & {"company_id", "new_company"}) != 1:
            raise ValueError("已有公司和新公司只能提交一个")
        if self.acknowledged_company_ids is not None and self.new_company is None:
            raise ValueError("公司确认只适用于新建公司")
        return self


# Query strings need coercion for the typed booleans and page numbers.
class JobScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: Annotated[str, Field(max_length=200)] = ""
    status: Status | None = None
    city: Text100 | None = None
    source: Text100 | None = None
    city_missing: bool = False
    source_missing: bool = False
    archive: Literal["active", "archived", "all"] = "active"
    sort: Literal["updated_desc", "created_desc", "name_asc"] = "updated_desc"
    @model_validator(mode="after")
    def check_missing_choices(self):
        if (self.city_missing and self.city is not None) or (self.source_missing and self.source is not None):
            raise ValueError("空值筛选不能和具体值同时启用")
        return self


class JobFilters(JobScope):
    page: Annotated[int, Field(ge=1, le=(2**63 - 1) // 20)] = 1
    page_size: int = Field(default=20, ge=20, le=20)
