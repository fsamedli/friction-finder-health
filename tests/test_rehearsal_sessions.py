import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.main import app
from app import rehearsal


def test_two_rehearsals_keep_edits_and_reset_separate(monkeypatch):
    monkeypatch.setenv("FF_REHEARSAL_SESSIONS", "1")
    monkeypatch.setenv("FF_ACCOUNT_MODE", "demo")
    monkeypatch.delenv("FF_DATABASE_URL", raising=False)
    monkeypatch.delenv("FF_SUPABASE_ADMIN_KEY", raising=False)
    monkeypatch.setattr(rehearsal, "_sessions", {})
    first, second = TestClient(app), TestClient(app)
    try:
        assert first.get("/api/plans").status_code == 401
        a = first.get("/api/auth/config")
        b = second.get("/api/auth/config")
        assert a.json()["rehearsal"] != b.json()["rehearsal"]
        assert "HttpOnly" in a.headers["set-cookie"]
        assert a.json()["rehearsal"] != first.cookies.get(rehearsal.COOKIE)
        original = second.get("/api/costs").json()["quit"]["value"]
        for client, delta in ((first, 5), (second, 10)):
            assert client.put("/api/costs", json={"quit": original + delta}).is_success
        assert first.get("/api/costs").json()["quit"]["value"] == original + 5
        assert second.get("/api/costs").json()["quit"]["value"] == original + 10
        template = first.get("/api/ops-upload/template").content
        assert first.post(
            "/api/ops-upload", files={"file": ("counts.csv", template, "text/csv")}
        ).is_success
        assert first.get("/api/ops-upload").json()["active"]
        assert not second.get("/api/ops-upload").json()["active"]
        plan = {
            "team_id": 4,
            "item": "q02",
            "kpi": "late_doses",
            "focus": "Rehearsal only",
            "actions": [
                {
                    "text": "Check the cabinet",
                    "owner": "Test manager",
                    "due": "2026-10-01",
                }
            ],
            "start": "2026-09-21",
            "status": "approved",
        }
        response = second.post("/api/plans", json=plan)
        assert response.is_success
        plan_id = response.json()["id"]
        assert first.get("/api/plans/" + plan_id).status_code == 404
        assert second.get("/api/report/" + plan_id).status_code == 200
        assert first.get("/api/report/" + plan_id).status_code == 404
        assert first.delete("/api/demo").is_success
        assert first.get("/api/costs").json()["quit"]["value"] == original
        assert not first.get("/api/ops-upload").json()["active"]
        assert second.get("/api/costs").json()["quit"]["value"] == original + 10
        assert second.get("/api/plans/" + plan_id).status_code == 200
        prepared = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "data/prepared/investigations.json"
            ).read_text()
        )
        q, team, day, _ = next(
            k for k in prepared if k.endswith("|first") and k.split("|")[1].isdigit()
        ).split("|")
        response = first.post(
            "/api/investigate",
            json={"question": q, "context": {"team_id": int(team), "as_of": day}},
        )
        assert response.is_success and response.json().get("prepared")
        assert (
            rehearsal._sessions[first.cookies.get(rehearsal.COOKIE)].model_requests == 0
        )
        url = "/api/investigate/" + response.json()["id"]
        assert first.get(url).is_success and second.get(url).status_code == 404
        assert (
            first.delete("/api/demo").is_success and first.get(url).status_code == 404
        )
        unknown = TestClient(app)
        unknown.cookies.set(rehearsal.COOKIE, "unknown-test-session")
        assert unknown.get("/api/plans").status_code == 401
        assert unknown.get("/api/auth/config").json()["rehearsal"] not in (
            a.json()["rehearsal"],
            b.json()["rehearsal"],
        )
        monkeypatch.setattr(rehearsal, "MAX_SESSION_INPUT", 1)
        assert first.put("/api/costs", json={"quit": original}).status_code == 413
        assert first.get("/api/plans").status_code == 200
        monkeypatch.setenv("FF_ACCOUNT_MODE", "supabase")
        assert first.get("/api/auth/config").status_code == 503
    finally:
        for session in rehearsal._sessions.values():
            session.files.cleanup()


def test_rehearsal_session_slots_reopen_after_idle_expiry(monkeypatch):
    monkeypatch.setattr(rehearsal, "_sessions", {})
    monkeypatch.setattr(rehearsal, "MAX_SESSIONS", 1)
    monkeypatch.setattr(rehearsal, "monotonic", lambda: 10)
    session, token, status = rehearsal._checkout(None, True)
    try:
        assert status == 200
        assert rehearsal._checkout(None, True)[2] == 429
        session.in_use = 0
        monkeypatch.setattr(rehearsal, "monotonic", lambda: 10 + rehearsal.IDLE_SECONDS)
        replacement, new_token, status = rehearsal._checkout(None, True)
        assert status == 200 and token != new_token
        assert not Path(session.files.name).exists()
        assert replacement.browser_scope != session.browser_scope
    finally:
        for active in rehearsal._sessions.values():
            active.files.cleanup()


def test_ready_answers_leave_rehearsal_model_allowance_available(monkeypatch):
    from app import config, llm

    monkeypatch.setattr(config, "has_key", lambda: True)
    monkeypatch.setattr(llm, "_client", object())
    session = rehearsal.Session()
    handle = rehearsal.current.set(session)
    try:
        # Browsing, prepared answers and deterministic calculations never call llm.client.
        for _ in range(30):
            assert llm.client() is llm._client
        import pytest

        with pytest.raises(llm.LLMUnavailable, match="allowance"):
            llm.client()
    finally:
        rehearsal.current.reset(handle)
        session.files.cleanup()


def test_rules_only_is_specific_to_the_current_request(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app import config

    monkeypatch.setattr(config, "api_key", lambda: "test-placeholder")
    handle = config.rules_only.set(True)
    try:
        assert not config.has_key()
        with ThreadPoolExecutor(max_workers=1) as worker:
            assert worker.submit(config.has_key).result() is True
    finally:
        config.rules_only.reset(handle)
    assert config.has_key()
