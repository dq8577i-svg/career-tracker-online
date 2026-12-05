from contextlib import asynccontextmanager
from hmac import digest
import logging
from pathlib import Path
from secrets import token_bytes
import sqlite3
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException

from src.app.errors import DomainError
from src.infrastructure.database.runtime import ROOT, database_path, instance_lock, make_engine, schema_is_current
from src.modules.jobs.routes import router as jobs_router
from src.modules.jobs import routes as jobs_routes
from src.modules.jobs.intake import router as intake_router
from src.modules.interviews.routes import router as interview_router
from src.modules.dashboard.routes import router as dashboard_router
from src.modules.export.routes import router as export_router
from src.modules.auth.routes import router as auth_router
from src.modules.auth.body_limit import AuthBodyLimit
from src.modules.auth.service import now_seconds


log = logging.getLogger("uvicorn.error")


def error_response(request, status, code, message, **extra):
    request.state.error_category = code
    return JSONResponse({
        "code": code, "message": message, "request_id": request.state.request_id, **extra,
    }, status_code=status)


def create_app(directory: Path | None, port: int, development: bool = False, *,
               public_origin: str | None = None, signing_key: bytes | None = None, online_engine=None):
    hosts = {f"127.0.0.1:{port}"}
    if development:
        hosts.add("127.0.0.1:5173")

    if public_origin is not None:
        parsed = urlsplit(public_origin)
        if (development or parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or public_origin != f"https://{parsed.netloc}"
                or "," in parsed.netloc or any(char.isspace() for char in parsed.netloc)):
            raise ValueError("Public origin must be a single HTTPS origin")
        if signing_key is None or len(signing_key) < 32:
            raise ValueError("Public mode requires a stable signing key of at least 32 bytes")
        hosts = {parsed.netloc}

    if online_engine is not None and public_origin is None:
        raise ValueError("Online database requires an HTTPS public origin")

    @asynccontextmanager
    async def lifespan(app):
        if online_engine is not None:
            yield
            return
        path = database_path(directory)
        if not path.is_file():
            raise RuntimeError("请先显式初始化并迁移数据库")
        with instance_lock(directory):
            engine = make_engine(path)
            try:
                with engine.connect() as connection:
                    if not schema_is_current(connection):
                        raise RuntimeError("数据库迁移版本与应用不匹配。请停止实例，在核对备份后显式执行迁移")
                app.state.engine = engine
                yield
            finally:
                engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    if online_engine is not None:
        app.state.engine = online_engine
    app.state.online_demo = online_engine is not None
    app.state.confirmation_secret = token_bytes(32) if signing_key is None else digest(signing_key, b"confirmation", "sha256")
    app.state.export_secret = token_bytes(32) if signing_key is None else digest(signing_key, b"export", "sha256")
    app.state.auth_secret = token_bytes(32) if signing_key is None else digest(signing_key, b"auth", "sha256")
    app.state.auth_clock = now_seconds
    app.state.secure_cookies = public_origin is not None
    app.state.auth_cookie_name = "__Host-career_session" if public_origin else f"career_session_{port}"

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        request.state.request_id = uuid4().hex
        started = perf_counter()
        host = request.headers.get("host")
        origin = request.headers.get("origin")
        write = request.method not in {"GET", "HEAD", "OPTIONS"}
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if host not in hosts:
            response = error_response(request, 400, "MALFORMED_REQUEST", "无效的访问地址")
        elif write and (origin != (public_origin or f"http://{host}") or request.headers.get("sec-fetch-site") == "cross-site"):
            response = error_response(request, 403, "INVALID_ORIGIN", "请求来源无效")
        elif write and content_type != "application/json":
            response = error_response(request, 400, "MALFORMED_REQUEST", "需要 JSON 请求")
        else:
            try:
                response = await call_next(request)
            except Exception:
                response = error_response(request, 500, "INTERNAL_ERROR", "操作失败，请重试")

        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not development:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'"
            )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            route = getattr(request.scope.get("route"), "path", "unmatched")
            log.info(
                "request_id=%s operation=%s status=%d duration_ms=%.1f error=%s",
                request.state.request_id, route, response.status_code, (perf_counter() - started) * 1000,
                getattr(request.state, "error_category", "-"),
            )
        return response

    @app.exception_handler(DomainError)
    async def domain_error(request, error):
        extra = {"duplicate": error.duplicate} if error.duplicate is not None else {}
        if error.duplicate_confirmation is not None:
            extra["duplicate_confirmation"] = error.duplicate_confirmation
        return error_response(request, error.status, error.code, error.message, **extra)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        if any(item["type"] == "json_invalid" for item in error.errors()):
            return error_response(request, 400, "MALFORMED_REQUEST", "JSON 格式无效")
        return error_response(request, 422, "VALIDATION_ERROR", "请检查输入字段与格式")

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        if error.status_code == 404:
            return error_response(request, 404, "NOT_FOUND", "找不到该页面或资源")
        return error_response(request, error.status_code, "MALFORMED_REQUEST", "请求无法处理")

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, error):
        if isinstance(error, OperationalError):
            code = getattr(error.orig, "sqlite_errorcode", 0) or 0
            if code & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or getattr(error.orig, "sqlstate", None) == "55P03":
                return error_response(request, 503, "DB_BUSY", "数据库暂忙，可沿用原请求重试")
            return error_response(request, 503, "UNAVAILABLE", "数据库暂不可用")
        return error_response(request, 500, "INTERNAL_ERROR", "保存失败，请重试")

    @app.get("/api/health")
    def health():
        try:
            with app.state.engine.connect() as connection:
                ready = schema_is_current(connection)
        except (SQLAlchemyError, DomainError):
            ready = False
        if not ready:
            return JSONResponse({"status": "unavailable"}, 503)
        return {"status": "ok"}

    if getattr(jobs_routes, "BUSINESS_AUTH_ENABLED", False):
        app.include_router(jobs_router)
        app.include_router(intake_router)
        app.include_router(interview_router)
        app.include_router(dashboard_router)
        app.include_router(export_router)
    app.include_router(auth_router)

    dist = ROOT / "dist"
    if (dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/")
        @app.get("/workspace")
        @app.get("/login")
        @app.get("/setup")
        @app.get("/settings")
        @app.get("/jobs")
        @app.get("/pipeline")
        @app.get("/interviews")
        @app.get("/jobs/{job_id:int}")
        def index():
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    app.add_middleware(AuthBodyLimit)
    return app
