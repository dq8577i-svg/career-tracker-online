from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import hmac
import json
import re
from time import time


VALIDITY_SECONDS = 300
TOKEN_PATTERN = re.compile(
    r"([0-9]{1,12})\.([0-9]{1,12})\.([a-f0-9-]{36})\.([a-f0-9]{64})\.([a-f0-9]{64})"
)


def confirmation_digest(token):
    return sha256(token.encode()).hexdigest()


def utc_text(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class DuplicateConfirmation:
    secret: bytes
    action: str
    version: int | None
    key: str
    confirmed: bool
    token: str | None

    def scope(self, draft, matches, companies):
        facts = [self.action, self.version, draft, matches, companies]
        payload = json.dumps(facts, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        return sha256(payload).hexdigest()

    def signature(self, fields):
        return hmac.new(self.secret, f"possible-duplicate-v2:{fields}".encode(), sha256).hexdigest()

    def issue(self, draft, matches, companies):
        issued = int(time())
        expires = issued + VALIDITY_SECONDS
        fields = f"{issued}.{expires}.{self.key}.{self.scope(draft, matches, companies)}"
        return {
            "token": f"{fields}.{self.signature(fields)}",
            "matches": matches,
            "company_matches": companies,
            "issued_at": utc_text(issued),
            "expires_at": utc_text(expires),
        }

    def rejection(self, draft, matches, companies):
        if not self.confirmed or not self.token:
            return "发现疑似重复岗位，请核对本次列表并确认"
        parsed = TOKEN_PATTERN.fullmatch(self.token)
        if not parsed or not hmac.compare_digest(parsed[5], self.signature(self.token.rsplit(".", 1)[0])):
            return "确认令牌已失效，请重新确认"
        issued, expires, prompt_key, scope, _ = parsed.groups()
        if not int(issued) <= time() < int(expires) or prompt_key == self.key:
            return "确认令牌已失效，请重新确认"
        if not hmac.compare_digest(scope, self.scope(draft, matches, companies)):
            return "匹配结果或草稿已变化，请重新确认"
        return None
