"""Authentication lifecycle for an instance."""

from dataclasses import dataclass
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from src.infrastructure.database.runtime import execute_sql


WINDOW = 900
IDLE = 7200
ABSOLUTE = 86400
HASHER = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
DUMMY_HASH = HASHER.hash(token_urlsafe(32))


def now_seconds():
    return int(time.time())


def digest(value):
    return sha256(value.encode()).hexdigest()


def valid_password(encoded, password):
    try:
        return HASHER.verify(encoded, password)
    except (InvalidHashError, VerificationError):
        return False


@dataclass(frozen=True)
class Principal:
    user_id: int
    kind: str
    username: str
    display_name: str | None
    session_digest: str
    epoch: int


def authenticate(connection, raw, now, *, touch=False):
    if not raw or len(raw) > 128:
        return None
    hashed = digest(raw)
    row = execute_sql(
        connection,
        "SELECT u.id,u.kind,u.username_key,u.display_name,s.absolute_until,u.auth_epoch "
        "FROM auth_session s JOIN user_account u ON u.id=s.user_id "
        "WHERE s.digest=? AND u.is_active=1 AND u.auth_epoch=s.auth_epoch AND s.revoked_at IS NULL "
        "AND s.idle_until>? AND s.absolute_until>?", (hashed, now, now),
    ).first()
    if row is None:
        return None
    if touch:
        execute_sql(
        connection,
            "UPDATE auth_session SET idle_until=CASE WHEN idle_until < ? THEN ? ELSE idle_until END WHERE digest=?",
            (min(now + IDLE, row.absolute_until), min(now + IDLE, row.absolute_until), hashed),
        )
    return Principal(row.id, row.kind, row.username_key, row.display_name, hashed, row.auth_epoch)


def failure_wait(connection, account_key, source_key, now):
    execute_sql(connection, "DELETE FROM auth_failure WHERE occurred_at<=?", (now - WINDOW,))
    waits = []
    for column, value, limit in (("account_key", account_key, 5), ("source_key", source_key, 30)):
        boundary = execute_sql(
        connection,
            f"SELECT occurred_at FROM auth_failure WHERE {column}=? "
            "AND occurred_at<=? ORDER BY occurred_at DESC,id DESC LIMIT 1 OFFSET ?",
            (value, now, limit - 1),
        ).scalar_one_or_none()
        if boundary is not None:
            waits.append(boundary + WINDOW - now)
    return max(waits, default=None)


def record_failure(connection, account_key, source_key, now):
    execute_sql(
        connection,
        "INSERT INTO auth_failure(account_key,source_key,occurred_at) VALUES (?,?,?)",
        (account_key, source_key, now),
    )


def login(connection, username, password, mode, source, previous, now):
    account_key, source_key = digest(username), digest(source)
    retry = failure_wait(connection, account_key, source_key, now)
    if retry is not None:
        return None, retry
    account = execute_sql(
        connection,
        "SELECT id,kind,is_active,password_hash,auth_epoch FROM user_account WHERE username_key=?",
        (username,),
    ).first()
    matches = valid_password(account.password_hash if account else DUMMY_HASH, password)
    if not matches or not account or not account.is_active or account.kind != mode:
        record_failure(connection, account_key, source_key, now)
        return None, None
    revoke(connection, previous, now)
    raw = token_urlsafe(32)
    execute_sql(
        connection,
        "INSERT INTO auth_session(digest,user_id,auth_epoch,issued_at,idle_until,absolute_until) VALUES (?,?,?,?,?,?)",
        (digest(raw), account.id, account.auth_epoch, now, now + IDLE, now + ABSOLUTE),
    )
    return raw, None


def revoke(connection, raw, now):
    if raw:
        execute_sql(connection, "UPDATE auth_session SET revoked_at=? WHERE digest=? AND revoked_at IS NULL", (now, digest(raw)))


def revoke_account(connection, user_id, now):
    execute_sql(connection, "UPDATE user_account SET auth_epoch=auth_epoch+1,updated_at=? WHERE id=?", (now, user_id))
    execute_sql(connection, "UPDATE auth_session SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now, user_id))


def initialize(connection, raw, username, password, display_name, now):
    if execute_sql(connection, "SELECT 1 FROM user_account LIMIT 1").first():
        return "initialized"
    ticket = execute_sql(
        connection,
        "SELECT digest FROM local_bootstrap WHERE id=1 AND consumed_at IS NULL AND expires_at>?", (now,),
    ).scalar_one_or_none()
    if ticket is None or not compare_digest(ticket, digest(raw)):
        return "invalid"
    execute_sql(connection, "UPDATE local_bootstrap SET consumed_at=? WHERE id=1", (now,))
    execute_sql(
        connection,
        "INSERT INTO user_account(username_key,password_hash,display_name,kind,created_at,updated_at) "
        "VALUES (?,?,?,'PERSONAL',?,?)", (username, HASHER.hash(password), display_name, now, now),
    )
    return "created"
