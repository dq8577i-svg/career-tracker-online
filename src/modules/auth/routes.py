"""Local account endpoints. Business authorization is applied separately."""

import hmac
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from src.app.errors import DomainError
from src.infrastructure.database.runtime import execute_sql, write_transaction
from src.modules.auth import service
from src.modules.jobs.models import Input

router = APIRouter(prefix="/api/v1/auth")
Password = Annotated[str, Field(min_length=12, max_length=128)]
Mode = Literal["PERSONAL", "DEMO"]


class Login(Input):
    username: Annotated[str, Field(min_length=1, max_length=80)]
    password: Annotated[str, Field(min_length=1, max_length=128)]
    mode: Mode = "PERSONAL"


class Setup(Input):
    username: Annotated[str, Field(min_length=3, max_length=80)]
    password: Password
    bootstrap_token: Annotated[str, Field(min_length=1, max_length=128)]
    display_name: Annotated[str, Field(max_length=80)] | None = None


class PasswordChange(Input):
    current_password: Annotated[str, Field(min_length=1, max_length=128)]
    new_password: Password


def clock(request):
    return request.app.state.auth_clock()


def csrf(request, principal):
    return hmac.digest(request.app.state.auth_secret, principal.session_digest.encode(), "sha256").hex()


def identity(request, connection, *, touch=False, protect=False):
    principal = service.authenticate(connection, request.cookies.get(request.app.state.auth_cookie_name), clock(request), touch=touch)
    if principal is None:
        raise DomainError(401, "AUTH_REQUIRED", "请登录工作台")
    if protect and not hmac.compare_digest(request.headers.get("X-CSRF-Token", "").encode(), csrf(request, principal).encode()):
        raise DomainError(403, "INVALID_CSRF", "请求来源无效")
    return principal


def projection(principal):
    return {"username": principal.username, "display_name": principal.display_name, "kind": principal.kind}


def source(request):
    return request.client.host if request.client else "unknown"


def limited(request, retry):
    return JSONResponse({"code": "RATE_LIMIT", "message": "请稍后重试", "request_id": request.state.request_id},
                        status_code=429, headers={"Retry-After": str(retry)})


@router.get("/availability")
def availability(request: Request):
    with request.app.state.engine.connect() as connection:
        setup, demo = execute_sql(
        connection,
            "SELECT NOT EXISTS(SELECT 1 FROM user_account), "
            "EXISTS(SELECT 1 FROM user_account WHERE kind='DEMO' AND is_active=1)"
        ).one()
    return {"setup_available": bool(setup) and not request.app.state.online_demo, "demo_available": bool(demo), "mode": "local"}


@router.post("/setup", status_code=201)
def setup(body: Setup, request: Request):
    if request.app.state.online_demo:
        raise DomainError(404, "NOT_FOUND", "Setup is disabled for the online demo")
    username = body.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,32}", username):
        raise DomainError(422, "VALIDATION_ERROR", "请检查输入字段与格式")
    with write_transaction(request.app.state.engine) as connection:
        now = clock(request)
        bucket, address = service.digest("setup:" + source(request)), service.digest("setup-source:" + source(request))
        retry = service.failure_wait(connection, bucket, address, now)
        if retry is not None:
            return limited(request, retry)
        result = service.initialize(connection, body.bootstrap_token, username, body.password, body.display_name, now)
        if result == "invalid":
            service.record_failure(connection, bucket, address, now)
    if result == "initialized":
        raise DomainError(409, "ALREADY_INITIALIZED", "工作台已初始化")
    if result != "created":
        raise DomainError(422, "INVALID_BOOTSTRAP", "初始化凭证无效或已过期")
    return {"status": "created"}


@router.post("/login")
def login(body: Login, request: Request):
    if request.app.state.online_demo and body.mode != "DEMO":
        raise DomainError(401, "INVALID_CREDENTIALS", "Use a provisioned demo account")
    with write_transaction(request.app.state.engine) as connection:
        now = clock(request)
        raw, retry = service.login(connection, body.username.strip().lower(), body.password, body.mode,
                                   source(request), request.cookies.get(request.app.state.auth_cookie_name), now)
        principal = service.authenticate(connection, raw, now) if raw else None
    if retry is not None:
        return limited(request, retry)
    if principal is None:
        raise DomainError(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    response = JSONResponse(projection(principal))
    response.set_cookie(request.app.state.auth_cookie_name, raw, max_age=service.ABSOLUTE, httponly=True, samesite="lax", secure=request.app.state.secure_cookies)
    return response


@router.get("/session")
def session(request: Request):
    with write_transaction(request.app.state.engine) as connection:
        principal = identity(request, connection, touch=True)
        return {**projection(principal), "csrf_token": csrf(request, principal)}


@router.post("/logout", status_code=204)
def logout(request: Request):
    with write_transaction(request.app.state.engine) as connection:
        raw = request.cookies.get(request.app.state.auth_cookie_name)
        if service.authenticate(connection, raw, clock(request)):
            identity(request, connection, protect=True)
            service.revoke(connection, raw, clock(request))
    response = Response(status_code=204)
    response.delete_cookie(request.app.state.auth_cookie_name, httponly=True, samesite="lax", secure=request.app.state.secure_cookies)
    return response


@router.post("/password", status_code=204)
def change_password(body: PasswordChange, request: Request):
    with write_transaction(request.app.state.engine) as connection:
        principal = identity(request, connection, protect=True)
        if principal.kind != "PERSONAL":
            raise DomainError(403, "FORBIDDEN", "此账户不支持改密")
        now = clock(request)
        bucket, address = service.digest(f"password:{principal.user_id}"), service.digest("password-source:" + source(request))
        retry = service.failure_wait(connection, bucket, address, now)
        if retry is not None:
            return limited(request, retry)
        encoded = execute_sql(connection, "SELECT password_hash FROM user_account WHERE id=?", (principal.user_id,)).scalar_one()
        matches = service.valid_password(encoded, body.current_password)
        if matches:
            execute_sql(connection, "UPDATE user_account SET password_hash=? WHERE id=?",
                                       (service.HASHER.hash(body.new_password), principal.user_id))
            service.revoke_account(connection, principal.user_id, now)
        else:
            service.record_failure(connection, bucket, address, now)
    if not matches:
        raise DomainError(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    response = Response(status_code=204)
    response.delete_cookie(request.app.state.auth_cookie_name, httponly=True, samesite="lax", secure=request.app.state.secure_cookies)
    return response
