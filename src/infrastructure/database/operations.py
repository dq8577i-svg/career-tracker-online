from datetime import UTC, datetime
from hashlib import sha256
import json

from sqlalchemy import select

from src.app.errors import DomainError
from src.infrastructure.database.runtime import execute_sql, write_transaction
from src.infrastructure.database.tables import owner, receipt


def utc_now():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def perform_write(engine, key, action, payload, version, resource_type, http_status, mutate, *, confirmation_digest=None):
    fingerprint = sha256(json.dumps(
        [action, payload, version], sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()
    with write_transaction(engine) as connection:
        account = owner(connection)
        prior = connection.execute(select(receipt).where(receipt.c.owner_id == account, receipt.c.key == key)).mappings().one_or_none()
        if prior is not None:
            if prior["fingerprint"] != fingerprint:
                raise DomainError(409, "KEY_REUSED", "此请求标识已用于另一项操作")
            return prior["http_status"], json.loads(prior["response_snapshot"])
        if execute_sql(connection, "SELECT 1 FROM legacy_operation_receipt WHERE owner_id=? AND key=?", (account, key)).first():
            raise DomainError(409, "KEY_REUSED", "旧版请求标识需重新生成")
        now = utc_now()
        result = mutate(connection, now)
        connection.execute(receipt.insert().values(
            key=key, owner_id=account,
            fingerprint=fingerprint,
            http_status=http_status,
            resource_type=resource_type,
            resource_id=result["resource_id"],
            response_snapshot=json.dumps(result, separators=(",", ":")),
            created_at=now,
            confirmation_digest=confirmation_digest,
        ))
    return http_status, result


def get_receipt(engine, key):
    with engine.connect() as connection:
        row = connection.execute(select(receipt).where(receipt.c.owner_id == owner(connection), receipt.c.key == key)).mappings().one_or_none()
    if row is None:
        raise DomainError(404, "NOT_FOUND", "尚未找到该操作收据")
    return {
        "status": row["http_status"],
        "resource_type": row["resource_type"],
        "result": json.loads(row["response_snapshot"]),
    }
