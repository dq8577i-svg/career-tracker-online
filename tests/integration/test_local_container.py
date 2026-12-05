import os
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from src.app import __main__ as entry
from src.infrastructure.database import runtime
from src.modules.maintenance import __main__ as maintenance
from test_jobs import seed_test_user


def test_container_listener_keeps_exact_published_http_boundary(tmp_path, monkeypatch):
    runtime.migrate(tmp_path, initialize=True)
    seed_test_user(tmp_path)
    monkeypatch.setattr(entry, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(sys, "argv", [
        "career", "serve", "--isolated", "--data-dir", str(tmp_path),
        "--port", "8765", "--published-port", "8877",
    ])
    launched = {}

    def run(app, **kwargs):
        launched.update(app=app, **kwargs)

    monkeypatch.setattr(entry.uvicorn, "run", run)
    entry.main()
    app = launched["app"]
    assert (launched["host"], launched["port"], launched["proxy_headers"]) == ("0.0.0.0", 8765, False)
    assert app.state.auth_cookie_name == "career_session_8877"
    with TestClient(app, base_url="http://127.0.0.1:8877") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 400
        assert client.get("/api/health", headers={"Host": "localhost:8877"}).status_code == 400
        assert client.get("/api/v1/jobs").status_code == 401
        for origin in ("http://127.0.0.1:8765", "https://127.0.0.1:8877"):
            assert client.post("/api/v1/auth/login", headers={"Origin": origin}, json={}).status_code == 403
        origin = {"Origin": "http://127.0.0.1:8877"}
        login = client.post("/api/v1/auth/login", headers=origin, json={
            "username": "test-owner", "password": "synthetic suite phrase",
        })
        assert login.status_code == 200
        cookie = login.headers["set-cookie"]
        assert cookie.startswith("career_session_8877=") and "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert client.get("/api/v1/auth/session").status_code == 200
        assert client.post("/api/v1/jobs", headers=origin, json={}).status_code == 403


@pytest.mark.parametrize(("platform", "arguments"), [
    ("win32", ["serve", "--isolated"]),
    ("linux", ["serve"]),
    ("linux", ["serve", "--isolated", "--dev"]),
    ("linux", ["init", "--isolated"]),
])
def test_published_port_rejects_unsupported_modes(platform, arguments, monkeypatch):
    monkeypatch.setattr(entry, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(sys, "argv", ["career", *arguments, "--published-port", "8877"])
    with pytest.raises(SystemExit) as rejected:
        entry.main()
    assert rejected.value.code == 2


def test_instance_lock_blocks_second_holder_and_releases_after_exit(tmp_path):
    with runtime.instance_lock(tmp_path):
        with pytest.raises(RuntimeError, match="实例正在运行或维护"):
            with runtime.instance_lock(tmp_path):
                pytest.fail("second instance acquired the same lock")
        with runtime.instance_lock(tmp_path, "maintenance.lock"):
            pass
    with runtime.instance_lock(tmp_path):
        pass


@pytest.mark.skipif(os.name == "nt", reason="POSIX path alias check independent of Windows symlink privileges")
def test_maintenance_rejects_posix_symlink_ancestors(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    assert maintenance.safe_path(real) == real
    with pytest.raises(maintenance.MaintenanceError, match="符号链接"):
        maintenance.safe_path(alias / "backup.json")
