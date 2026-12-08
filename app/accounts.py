"""Request-scoped Supabase identity, workspace settings and row-level database access."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

import httpx
import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app import config, rehearsal


def enabled():
    mode = os.getenv("FF_ACCOUNT_MODE", "demo")
    if mode not in ("supabase", "demo"):
        raise RuntimeError("FF_ACCOUNT_MODE must be demo or supabase")
    return mode == "supabase"


def public_config():
    if not enabled():
        session = rehearsal.current.get()
        return {"mode": "demo", **({"rehearsal": session.browser_scope} if session else {})}
    url = os.getenv("FF_SUPABASE_URL", "").rstrip("/")
    key = os.getenv("FF_SUPABASE_PUBLISHABLE_KEY", "")
    if (
        not url
        or not key.startswith("sb_publishable_")
        or not os.getenv("FF_DATABASE_URL")
    ):
        raise HTTPException(503, "Workspace sign-in is being configured.")
    cfg = {"mode": "supabase", "url": url, "key": key}
    if rehearsal_url := os.getenv("FF_REHEARSAL_URL"):
        from urllib.parse import urlsplit
        endpoint = urlsplit(rehearsal_url)
        if endpoint.hostname and not endpoint.username and not endpoint.password and (
            endpoint.scheme == "https" or endpoint.scheme == "http" and endpoint.hostname in ("127.0.0.1", "localhost")
        ):
            cfg["rehearsal_url"] = rehearsal_url
    return cfg


@dataclass(frozen=True)
class Workspace:
    user: UUID
    id: UUID
    role: str
    teams: tuple[int, ...]
    name: str
    revision: int
    costs: dict
    file: Path


_active_write = ContextVar("ff_plan_transaction", default=None)

current: ContextVar[Workspace | None] = ContextVar("workspace", default=None)


@lru_cache(maxsize=1)
def pool():
    return ConnectionPool(
        os.environ["FF_DATABASE_URL"],
        min_size=0,
        max_size=8,
        check=ConnectionPool.check_connection,
        timeout=10,
        kwargs={"prepare_threshold": None, "connect_timeout": 8},
    )


@contextmanager
def transaction(user=None, workspace=None):
    if existing := _active_write.get():
        yield existing
        return
    ctx = current.get()
    if ctx:
        user, workspace = ctx.user, ctx.id
    with pool().connection() as conn, conn.transaction():
        # Fail closed if someone configured a migration-owner URL by mistake.
        if conn.execute("select current_user").fetchone()[0] != "ff_api":
            raise HTTPException(503, "Workspace database role is misconfigured.")
        conn.execute(
            "select set_config('ff.user_id',%s,true),set_config('ff.workspace_id',%s,true)",
            (str(user) if user else "", str(workspace) if workspace else ""),
        )
        yield conn


def identify(header):
    scheme, _, token = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in to continue.")
    cfg = public_config()
    try:
        r = httpx.get(
            cfg["url"] + "/auth/v1/user",
            headers={"apikey": cfg["key"], "Authorization": "Bearer " + token},
            timeout=8,
        )
        if r.status_code in (401, 403):
            raise HTTPException(401, "Your session expired. Sign in again.")
        r.raise_for_status()
        return UUID(r.json()["id"])
    except (httpx.HTTPError, KeyError, ValueError):
        raise HTTPException(503, "Sign-in service is unavailable.")


def memberships(user):
    with transaction(user) as conn:
        rows = conn.execute("select * from ff.my_memberships()").fetchall()
        profile = conn.execute(
            "select display_name from ff.profiles where user_id=%s", (user,)
        ).fetchone()
    return {
        "user": str(user),
        "name": profile[0] if profile else "Member",
        "memberships": [
            dict(id=str(i), name=n, role=r, teams=t) for i, n, r, t in rows
        ],
    }


def resolve(user, selected):
    try:
        wid = UUID(selected or "")
    except ValueError:
        raise HTTPException(403, "Select a workspace.")
    with transaction(user, wid) as conn:
        row = conn.execute(
            """select m.workspace_name,m.role,m.team_ids,s.data_revision,s.costs,s.active_file_id
            from ff.my_memberships() m join ff.workspace_settings s using(workspace_id)
            where workspace_id=%s""",
            (wid,),
        ).fetchone()
        if not row:
            raise HTTPException(403, "You do not have access to this workspace.")
        name, role, teams, revision, costs, file_id = row
        path = (
            config.CACHE_DIR
            / "workspaces"
            / str(wid)
            / (str(file_id) if file_id else "no-upload")
        )
        if file_id and not path.exists():
            raw = conn.execute(
                "select content from ff.workspace_files where workspace_id=%s and id=%s",
                (wid, file_id),
            ).fetchone()[0]
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                temp.write(raw)
            os.replace(temp.name, path)
    return Workspace(user, wid, role, tuple(teams), name, revision, costs, path)


def data_key():
    ctx = current.get()
    if ctx:
        return ctx.id, ctx.revision
    demo = rehearsal.current.get()
    return (demo.files.name, demo.revision) if demo else (None, 0)


def use_prepared():
    if ctx := current.get():
        return ctx.revision == 1
    if session := rehearsal.current.get():
        root = Path(session.files.name)
        return not (root / "team_ops_upload.csv").exists() and not (root / "costs.json").exists()
    return True


def private_key(key):
    ctx = current.get()
    return (ctx.id, ctx.user, ctx.revision, key) if ctx else key


def load_plans():
    with transaction() as conn:
        return [
            {**p, "revision": v, "created_by": str(creator)}
            for p, v, creator in conn.execute(
                "select payload,revision,created_by from ff.plans order by created_at,id"
            )
        ]


def save_plan(plan, draft_revision=None):
    ctx = current.get()
    data = dict(plan)
    data.pop("created_by", None)
    version = data.pop("revision", None)
    with transaction() as conn:
        if draft_revision is not None and data["status"] == "approved":
            # Serialize with draft saves, including when no row existed yet.
            conn.execute(
                "select pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"{ctx.id}:{ctx.user}:{data['team_id']}",),
            )
            draft = conn.execute(
                "select revision from ff.drafts where team_id=%s for update",
                (data["team_id"],),
            ).fetchone()
            if (draft[0] if draft else 0) != draft_revision:
                raise HTTPException(
                    409, "Your draft changed in another tab. Reload before approving."
                )
            if draft:
                conn.execute(
                    "delete from ff.drafts where team_id=%s", (data["team_id"],)
                )
        if version is None:
            row = conn.execute(
                """insert into ff.plans(workspace_id,id,created_by,team_id,status,payload)
                  values(%s,%s,%s,%s,%s,%s) returning revision""",
                (
                    ctx.id,
                    data["id"],
                    ctx.user,
                    data["team_id"],
                    data["status"],
                    Jsonb(data),
                ),
            ).fetchone()
        else:
            row = conn.execute(
                """update ff.plans set payload=%s,status=%s where id=%s and workspace_id=%s
                and revision=%s returning revision""",
                (Jsonb(data), data["status"], data["id"], ctx.id, version),
            ).fetchone()
        if not row:
            raise HTTPException(
                409, "This plan changed or you cannot edit it. Reload the plan."
            )
    plan["revision"] = row[0]
    return plan


@contextmanager
def plan_write():
    ctx = current.get()
    if ctx is None:
        yield
        return
    with transaction() as conn:
        conn.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"ff-plans:{ctx.id}",),
        )
        handle = _active_write.set(conn)
        try:
            yield
        finally:
            _active_write.reset(handle)


def require_writer(team_id):
    ctx = current.get()
    if ctx and not (
        ctx.role == "admin" or ctx.role == "manager" and team_id in ctx.teams
    ):
        raise HTTPException(403, "You cannot edit plans for this team.")
