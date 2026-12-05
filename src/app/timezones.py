from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.app.errors import DomainError


def parse_zone(value):
    try:
        return ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise DomainError(422, "VALIDATION_ERROR", "请输入有效的 IANA 时区") from error
