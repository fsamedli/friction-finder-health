"""Exercise the application with real GoTrue passwords and Postgres RLS, using local Docker only."""

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
import os
import secrets
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from api.main import app
from scripts.provision_workspace import provision

ROOT = Path(__file__).resolve().parents[2]


def test_real_login_workspace_and_private_plans(monkeypatch, tmp_path):
    if os.environ.get("FF_RUN_ACCOUNT_TEST") != "1":
        pytest.skip("Requires the dedicated local Supabase stack")
    status = json.loads(
        subprocess.run(
            ["supabase", "status", "-o", "json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert status["API_URL"] == "http://127.0.0.1:55321"
    cfg = dotenv_values(ROOT / ".local/account-test/runtime.env")
    assert (
        cfg["FF_SUPABASE_URL"] == status["API_URL"]
        and ":55322/" in cfg["FF_DATABASE_URL"]
    )
    for key, value in cfg.items():
        monkeypatch.setenv(key, value)
    from app import config

    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    from app import accounts as A

    A.pool.cache_clear()
    auth_url = status["API_URL"] + "/auth/v1"
    key = status["SECRET_KEY"]
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    credentials = []
    identities = []
    workspaces = []
    auth_users = []
    client = TestClient(app, raise_server_exceptions=False)
    try:
        for i in range(2):
            email = f"ff-{uuid4().hex}@example.invalid"
            password = secrets.token_urlsafe(24)
            r = httpx.post(
                auth_url + "/admin/users",
                headers=admin,
                json={"email": email, "password": password, "email_confirm": True},
            )
            assert r.status_code in (200, 201)
            uid = UUID(r.json()["id"])
            wid = uuid4()
            credentials.append((email, password))
            auth_users.append(uid)
            workspaces.append(wid)
            login = httpx.post(
                auth_url + "/token?grant_type=password",
                headers={"apikey": status["PUBLISHABLE_KEY"]},
                json={"email": email, "password": password},
            )
            assert login.status_code == 200
            h = {
                "Authorization": "Bearer " + login.json()["access_token"],
                "X-Workspace-Id": str(wid),
            }
            identities.append((uid, h))
            with psycopg.connect(status["DB_URL"]) as conn:
                provision(conn, wid, f"Test unit {i}", uid, "Test member", [])
        uid, h = identities[0]
        other, oh = identities[1]
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/api/plans").status_code == 401
        assert client.get("/api/session", headers=h).json()["memberships"][0][
            "id"
        ] == str(workspaces[0])
        assert (
            client.get(
                "/api/plans", headers={**h, "X-Workspace-Id": str(workspaces[1])}
            ).status_code
            == 403
        )
        # Requests belong to the server's configured inbox. Anonymous forms cannot
        # nominate a workspace, read submissions, create users or grant membership.
        monkeypatch.setenv("FF_INTAKE_WORKSPACE_ID", str(workspaces[0]))
        form = {
            "kind": "demo",
            "email": " Visitor@example.invalid ",
            "name": " Alex ",
            "organization": " Test unit ",
        }
        assert (
            client.post(
                "/api/access-requests",
                json={**form, "workspace_id": str(workspaces[1])},
            ).status_code
            == 422
        )
        for address in (form["email"], form["email"].lower().strip()):
            receipt = client.post(
                "/api/access-requests", json={**form, "email": address}
            )
            assert receipt.status_code == 202 and receipt.json() == {"received": True}
        with ThreadPoolExecutor(max_workers=4) as workers:
            concurrent = list(
                workers.map(
                    lambda _: client.post("/api/access-requests", json=form), range(4)
                )
            )
        assert all(r.status_code == 202 for r in concurrent)
        assert client.get("/api/members/requests").status_code == 401
        inbox = client.get("/api/members/requests", headers=h).json()["items"]
        assert (
            len(inbox) == 1
            and inbox[0]["name"] == "Alex"
            and inbox[0]["email"] == "visitor@example.invalid"
        )
        assert client.get("/api/members/requests", headers=oh).json()["items"] == []
        review = "/api/members/requests/" + inbox[0]["id"] + "/review"
        assert client.post(review, headers=oh).status_code == 404
        assert client.post(review, headers=h).status_code == 200
        assert client.get("/api/members/requests", headers=h).json()["items"] == []
        assert (
            len(
                client.get("/api/members/requests?reviewed=true", headers=h).json()[
                    "items"
                ]
            )
            == 1
        )
        assert client.patch(
            "/api/profile", headers=h, json={"name": " First admin "}
        ).json() == {"name": "First admin"}
        assert client.get("/api/session", headers=h).json()["name"] == "First admin"
        existing = client.post(
            "/api/members/invite",
            headers=h,
            json={"email": credentials[1][0], "role": "hr"},
        )
        assert existing.status_code == 409
        email = f"ff-{uuid4().hex}@example.invalid"
        invitation = client.post(
            "/api/members/invite",
            headers=h,
            json={"email": email, "role": "manager", "teams": [4]},
        )
        assert invitation.status_code == 200
        with psycopg.connect(status["DB_URL"]) as conn:
            auth_users.append(
                conn.execute(
                    "select id from auth.users where email=%s", (email,)
                ).fetchone()[0]
            )
        verification = httpx.get(invitation.json()["link"], follow_redirects=False)
        dest = urlsplit(verification.headers["location"])
        assert (dest.hostname, dest.port, dest.path) == (
            "127.0.0.1",
            8031,
            "/auth/callback",
        )
        manager = {
            **h,
            "Authorization": "Bearer " + parse_qs(dest.fragment)["access_token"][0],
        }
        assert (
            client.post(
                "/api/members/" + str(uid) + "/renew-invitation", headers=h
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/members/" + str(other) + "/renew-invitation", headers=h
            ).status_code
            == 409
        )
        assert client.get("/api/members", headers=manager).status_code == 403
        assert client.get("/api/members/requests", headers=manager).status_code == 403
        directory = client.get("/api/members", headers=h).json()
        assert {row["email"] for row in directory} == {credentials[0][0], email}
        invitee = next(row for row in directory if row["email"] == email)
        access = {
            "role": "manager",
            "active": False,
            "teams": [4],
            "previous_role": "manager",
            "previous_active": True,
            "previous_teams": [4],
        }
        target = "/api/members/" + invitee["user_id"]
        assert client.put(target, headers=oh, json=access).status_code == 404
        assert (
            client.put("/api/members/" + str(uid), headers=h, json=access).status_code
            == 409
        )
        assert client.put(target, headers=h, json=access).status_code == 200
        assert client.get("/api/plans", headers=manager).status_code == 403
        assert client.put(target, headers=h, json=access).status_code == 409
        assert (
            client.put(
                target,
                headers=h,
                json={**access, "active": True, "previous_active": False},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/members/invite",
                headers=manager,
                json={"email": email, "role": "admin"},
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/drafts/5",
                headers=manager,
                json={"revision": 0, "payload": {"obstacle": "Other team"}},
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/drafts/4",
                headers=h,
                json={"revision": 0, "payload": {"obstacle": "Private"}},
            ).status_code
            == 200
        )
        assert (
            client.get("/api/drafts/4", headers=h).json()["payload"]["obstacle"]
            == "Private"
        )
        assert client.get("/api/drafts/4", headers=oh).json()["payload"] is None
        assert client.get("/api/drafts/4", headers=manager).json()["payload"] is None
        plan = {
            "team_id": 4,
            "item": "q02",
            "kpi": "late_doses",
            "focus": "Private action",
            "actions": [
                {"text": "Check cabinet", "owner": "Test manager", "due": "2026-09-30"}
            ],
            "start": "2026-09-21",
            "status": "approved",
            "draft_revision": 1,
            "request_id": str(uuid4()),
        }
        r = client.post("/api/plans", json=plan, headers=h)
        assert r.status_code == 200, r.text[:300]
        pid = r.json()["id"]
        replay = client.post("/api/plans", json=plan, headers=h)
        assert (
            replay.status_code == 200
            and replay.json()["duplicate"]
            and replay.json()["id"] == pid
        )
        assert client.get("/api/plans/" + pid, headers=oh).status_code == 404
        assert client.get("/api/drafts/4", headers=h).json()["revision"] == 0
        assert (
            client.patch(
                "/api/plans/" + pid + "/actions/a1?expected_revision=1",
                headers=h,
                json={"status": "done"},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                "/api/plans/" + pid + "/actions/a1?expected_revision=1",
                headers=h,
                json={"status": "todo"},
            ).status_code
            == 409
        )
        assert (
            TestClient(app)
            .get("/api/plans/" + pid, headers=h)
            .json()["actions"][0]["status"]
            == "done"
        )
        assert client.get("/api/report/" + pid, headers=oh).status_code == 404
        assert client.get("/api/report/" + pid, headers=h).status_code == 200
        assert client.delete("/api/demo", headers=h).status_code == 403
        original = client.get("/api/costs", headers=oh).json()["late_dose"]["value"]
        assert (
            client.put(
                "/api/costs", headers=h, json={"late_dose": original + 10}
            ).status_code
            == 200
        )
        assert (
            client.get("/api/costs", headers=oh).json()["late_dose"]["value"]
            == original
        )
        assert (
            client.get("/api/costs", headers=h).json()["late_dose"]["value"]
            == original + 10
        )
        template = client.get("/api/ops-upload/template", headers=h).content
        # Distinct operating counts must produce distinct answers even when two
        # workspaces ask for the same team and date at the same time.
        rows = list(csv.DictReader(io.StringIO(template.decode())))
        changed_csv = io.StringIO()
        writer = csv.DictWriter(changed_csv, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({**row, "late_doses": 0} for row in rows)
        template = changed_csv.getvalue().encode()
        assert (
            client.post(
                "/api/ops-upload",
                headers=h,
                files={"file": ("test.csv", template, "text/csv")},
            ).status_code
            == 200
        )
        assert client.get("/api/ops-upload", headers=h).json()["active"] is True
        assert client.get("/api/ops-upload", headers=oh).json()["active"] is False
        evidence_path = "/api/why/4?as_of=2026-09-15"
        with ThreadPoolExecutor(max_workers=2) as workers:
            evidence = list(
                workers.map(
                    lambda head: client.get(evidence_path, headers=head).json(), [h, oh]
                )
            )
        assert all(row["late_doses"] == 0 for row in evidence[0]["kpi_trend"])
        assert any(row["late_doses"] > 0 for row in evidence[1]["kpi_trend"])
        assert client.delete("/api/ops-upload", headers=h).status_code == 200
        if origin := os.environ.get("FF_BROWSER_TEST_ORIGIN"):
            with psycopg.connect(status["DB_URL"]) as conn:
                conn.execute(
                    "insert into ff.workspace_members(workspace_id,user_id,role) values(%s,%s,'hr')",
                    (workspaces[1], uid),
                )
            r = subprocess.run(
                ["node", "web/scripts/accounts-login.mjs"],
                cwd=ROOT,
                text=True,
                input=json.dumps(
                    {
                        "origin": origin,
                        "email": credentials[0][0],
                        "password": credentials[0][1],
                        "planId": pid,
                        "workspaces": [str(w) for w in workspaces],
                        "otherEmail": credentials[1][0],
                        "otherPassword": credentials[1][1],
                    }
                ),
                capture_output=True,
                timeout=90,
            )
            assert r.returncode == 0, r.stderr[:1500]
        with psycopg.connect(status["DB_URL"]) as conn:
            conn.execute(
                "update ff.workspace_members set role='hr' where user_id=%s", (uid,)
            )
        assert client.put("/api/costs", headers=h, json={}).status_code == 403
        with psycopg.connect(status["DB_URL"]) as conn:
            assert (
                conn.execute(
                    "select count(*) from ff.plan_events where workspace_id=%s and actor_id=%s",
                    (workspaces[0], uid),
                ).fetchone()[0]
                == 2
            )
            conn.execute(
                "update ff.workspace_members set active=false where user_id=%s", (uid,)
            )
        assert client.get("/api/plans", headers=h).status_code == 403
    finally:
        # Rolled-up action history is deliberately immutable. Remove only these isolated local
        # fixtures in a single owner transaction without firing the update/delete guard.
        with psycopg.connect(status["DB_URL"]) as conn:
            conn.execute(
                "alter table ff.plan_events disable trigger protect_plan_history"
            )
            conn.execute(
                "delete from ff.plan_events where workspace_id=any(%s::uuid[])",
                (workspaces,),
            )
            conn.execute(
                "alter table ff.plan_events enable trigger protect_plan_history"
            )
            conn.execute(
                "delete from ff.review_snapshots where workspace_id=any(%s::uuid[])",
                (workspaces,),
            )
            conn.execute(
                "delete from ff.workspaces where id=any(%s::uuid[])", (workspaces,)
            )
        for uid in auth_users:
            httpx.delete(
                auth_url + "/admin/users/" + str(uid), headers=admin
            ).raise_for_status()
        A.pool().close()
        A.pool.cache_clear()
