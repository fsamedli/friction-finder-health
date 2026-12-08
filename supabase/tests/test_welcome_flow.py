"""Local browser journey through both requests, manual invite, password recovery and revocation."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from dotenv import dotenv_values

from scripts.provision_workspace import provision

ROOT = Path(__file__).resolve().parents[2]


def test_welcome_to_member_and_recovery(tmp_path):
    if os.getenv("FF_RUN_ACCOUNT_TEST") != "1":
        pytest.skip("Requires the dedicated local Supabase project and Chrome")
    status = json.loads(
        subprocess.check_output(
            ["supabase", "status", "-o", "json"], cwd=ROOT, stderr=subprocess.DEVNULL
        )
    )
    cfg = dotenv_values(ROOT / ".local/account-test/runtime.env")
    assert status["API_URL"] == cfg["FF_SUPABASE_URL"] == "http://127.0.0.1:55321"
    assert ":55322/" in status["DB_URL"] and ":55322/" in cfg["FF_DATABASE_URL"]
    origin = "http://localhost:5173"  # An allowed callback in supabase/config.toml.
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 5173))
    wid = uuid4()
    email = f"welcome-admin-{wid.hex}@example.invalid"
    visitor = f"welcome-guest-{wid.hex}@example.invalid"
    secret = secrets.token_urlsafe(24)
    admin = {
        "apikey": status["SECRET_KEY"],
        "Authorization": "Bearer " + status["SECRET_KEY"],
    }
    auth = status["API_URL"] + "/auth/v1/admin/users"
    created = httpx.post(
        auth,
        headers=admin,
        json={"email": email, "password": secret, "email_confirm": True},
    )
    created.raise_for_status()
    uid = created.json()["id"]
    server = None
    try:
        with psycopg.connect(status["DB_URL"]) as conn:
            provision(
                conn, wid, "Local intake rehearsal", uid, "Test administrator", []
            )
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "5173",
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={
                **os.environ,
                **cfg,
                "FF_INTAKE_WORKSPACE_ID": str(wid),
                "FF_AUTH_CALLBACK": origin + "/auth/callback",
                "FF_CACHE_DIR": str(tmp_path / "cache"),
            },
        )
        for _ in range(60):
            try:
                if httpx.get(origin + "/api/auth/config", timeout=2).is_success:
                    break
            except httpx.ConnectError:
                pass
            time.sleep(0.2)
        assert server.poll() is None
        result = subprocess.run(
            ["node", "web/scripts/welcome-flow.mjs"],
            cwd=ROOT,
            capture_output=True,
            input=json.dumps(
                {
                    "origin": origin,
                    "email": email,
                    "password": secret,
                    "visitor": visitor,
                    "mail": "http://127.0.0.1:55324",
                }
            ),
            text=True,
            timeout=180,
        )
        print(result.stdout)
        # URLs in an unexpected Playwright error may contain one-time credentials.
        if result.returncode:
            import re

            safe = re.sub(r"https?://[^\s]+", "[url]", result.stderr)
            pytest.fail(safe[:2600])
    finally:
        if server:
            server.terminate()
            server.wait(timeout=15)
        with psycopg.connect(status["DB_URL"]) as conn:
            ids = conn.execute(
                "select id from auth.users where email=any(%s)", ([email, visitor],)
            ).fetchall()
            conn.execute("delete from ff.workspaces where id=%s", (wid,))
        for (user_id,) in ids:
            httpx.delete(auth + "/" + str(user_id), headers=admin).raise_for_status()
