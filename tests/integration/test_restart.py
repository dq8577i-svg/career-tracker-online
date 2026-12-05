from contextlib import contextmanager
import os
import socket
import subprocess
import sys
import time
from uuid import uuid4

import httpx
from test_jobs import seed_test_user, sign_in_test_user


@contextmanager
def serve(directory, port):
    server = subprocess.Popen([
        sys.executable, "-m", "src.app", "serve", "--isolated", "--data-dir", str(directory),
        "--port", str(port),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"Origin": f"http://127.0.0.1:{port}"}, trust_env=False, timeout=2) as client:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and server.poll() is None:
                try:
                    if client.get("/api/health").json() == {"status": "ok"}:
                        break
                except httpx.TransportError:
                    time.sleep(0.12)
            else:
                details = server.stderr.read().decode(errors="replace") if server.poll() is not None else "startup timeout"
                raise RuntimeError(f"Isolated Uvicorn startup failed: {details}")
            sign_in_test_user(client)
            yield client
    finally:
        if server.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/pid", str(server.pid), "/T", "/F"], capture_output=True, check=True)
            else:
                server.terminate()
            server.wait(timeout=5)
        server.stderr.close()


def unused_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def test_job_persists_across_real_service_restart(tmp_path):
    directory = tmp_path / "service"
    subprocess.run([
        sys.executable, "-m", "src.app", "init", "--isolated", "--data-dir", str(directory),
    ], capture_output=True, check=True, timeout=15)
    seed_test_user(directory)
    port = unused_port()
    key = str(uuid4())
    with serve(directory, port) as client:
        created = client.post("/api/v1/jobs", headers={"Idempotency-Key": key},
            json={"name": "重启验收岗位", "new_company": {"name": "重启验收公司"}, "jd": "合成详情"})
        assert created.status_code == 201
        identifier = created.json()["resource_id"]
        applied = client.post(f"/api/v1/jobs/{identifier}/transitions",
            headers={"Idempotency-Key": str(uuid4()), "X-Expected-Version": "1"},
            json={"target": "APPLIED", "occurred_at": "2026-01-01T00:00:00Z", "application_channel": "合成渠道"})
        assert applied.status_code == 200
        interview = client.post("/api/v1/interviews", headers={"Idempotency-Key": str(uuid4())}, json={
            "job_id": identifier, "expected_job_version": 2, "round": 1, "execution": "COMPLETED",
            "actual_at": "2026-01-01T01:00:00Z", "result": "PASSED", "review": "合成复盘",
        })
        assert interview.status_code == 201
    with serve(directory, unused_port()) as client:
        job = client.get(f"/api/v1/jobs/{identifier}").json()
        assert (job["name"], job["company_name"], job["jd"]) == ("重启验收岗位", "重启验收公司", "合成详情")
        assert job["application_confirmed"] and job["status"] == "APPLIED"
        assert client.get(f"/api/v1/jobs/{identifier}/history").json()[0]["to_status"] == "APPLIED"
        assert client.get(f"/api/v1/jobs/{identifier}/interviews").json()[0]["review"] == "合成复盘"
        assert client.get(f"/api/v1/operations/{key}").json()["result"] == created.json()
