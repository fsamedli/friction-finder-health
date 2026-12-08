from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from api.access_requests import PUBLIC_PATH, router as access_router
from api.admin_join import JOIN_PATH, router as join_router
from app import accounts as A

router = APIRouter()
router.include_router(access_router)
router.include_router(join_router)


@router.get("/api/auth/config")
def auth_config():
    return A.public_config()


@router.get("/api/session")
def session(request: Request):
    if not A.enabled():
        return {"mode": "demo"}
    return A.memberships(request.state.user)


async def workspace_access(request, call_next):
    path = request.url.path.rstrip("/")
    public_intake = path in (PUBLIC_PATH, JOIN_PATH) and request.method == "POST"
    if (
        not A.enabled()
        or not path.startswith("/api/")
        or path == "/api/auth/config"
        or public_intake
    ):
        return await call_next(request)
    handle = None
    try:
        user = await run_in_threadpool(A.identify, request.headers.get("authorization"))
        request.state.user = user
        if path != "/api/session":
            ctx = await run_in_threadpool(
                A.resolve, user, request.headers.get("x-workspace-id")
            )
            handle = A.current.set(ctx)
            if path in ("/api/demo", "/api/upload", "/api/study"):
                raise HTTPException(
                    403, "This operation belongs to the rehearsal environment."
                )
            if (
                path in ("/api/quality", "/api/evals/latest")
                or path in ("/api/costs", "/api/ops-upload")
                and request.method != "GET"
            ) and ctx.role != "admin":
                raise HTTPException(403, "Workspace administrator access is required.")
        response = await call_next(request)
    except HTTPException as e:
        response = JSONResponse({"detail": e.detail}, status_code=e.status_code)
    except psycopg.errors.InsufficientPrivilege:
        response = JSONResponse(
            {"detail": "You cannot change this record."}, status_code=403
        )
    except psycopg.errors.UniqueViolation:
        response = JSONResponse(
            {"detail": "This change was already saved. Reload the record."},
            status_code=409,
        )
    except (psycopg.Error, PoolTimeout):
        response = JSONResponse(
            {"detail": "The workspace database is unavailable."}, status_code=503
        )
    finally:
        if handle is not None:
            A.current.reset(handle)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/api/drafts/{team}")
def draft(team: int):
    if not A.current.get():
        raise HTTPException(404)
    with A.transaction() as conn:
        row = conn.execute(
            "select payload,revision from ff.drafts where team_id=%s", (team,)
        ).fetchone()
    return (
        {"payload": row[0], "revision": row[1]}
        if row
        else {"payload": None, "revision": 0}
    )


@router.put("/api/drafts/{team}")
def save_draft(team: int, body: dict):
    ctx = A.current.get()
    if not ctx:
        raise HTTPException(404)
    from psycopg.types.json import Jsonb

    payload = body.get("payload")
    revision = body.get("revision")
    if not isinstance(payload, dict) or type(revision) is not int or revision < 0:
        raise HTTPException(422, "Invalid draft.")
    with A.transaction() as conn:
        conn.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"{ctx.id}:{ctx.user}:{team}",),
        )
        if revision == 0:
            row = conn.execute(
                """insert into ff.drafts(workspace_id,user_id,team_id,payload) values(%s,%s,%s,%s)
                on conflict do nothing returning revision""",
                (ctx.id, ctx.user, team, Jsonb(payload)),
            ).fetchone()
        else:
            row = conn.execute(
                """update ff.drafts set payload=%s,revision=revision+1,updated_at=now()
                where team_id=%s and revision=%s returning revision""",
                (Jsonb(payload), team, revision),
            ).fetchone()
    if not row:
        raise HTTPException(
            409, "Your draft changed in another tab. Reload before saving."
        )
    return {"revision": row[0]}


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=160)


@router.patch("/api/profile")
def update_profile(body: ProfileUpdate):
    ctx = A.current.get()
    if not ctx:
        raise HTTPException(403, "Sign in to edit your profile.")
    with A.transaction() as conn:
        conn.execute(
            """insert into ff.profiles(user_id, display_name) values (%s,%s)
               on conflict (user_id) do update set display_name=excluded.display_name""",
            (ctx.user, body.name),
        )
    return {"name": body.name}


class Invite(BaseModel):
    email: str = Field(
        min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
    )
    role: Literal["manager", "hr", "admin"]
    teams: list[int] = Field(default_factory=list, max_length=100)


def assigned_teams(role, selected):
    import csv
    from app import config

    with (config.DATA_DIR / "teams.csv").open() as f:
        available = {int(row["team_id"]) for row in csv.DictReader(f)}
    teams = set(selected)
    if not teams.issubset(available) or role == "manager" and not teams:
        raise HTTPException(422, "Choose an assigned team for the manager.")
    if role != "manager" and teams:
        raise HTTPException(422, "Only managers have assigned teams.")
    return teams


def generate_invitation(address, workspace):
    import os
    import httpx

    key = os.getenv("FF_SUPABASE_ADMIN_KEY")
    callback = os.getenv("FF_AUTH_CALLBACK")
    if not key or not callback:
        raise HTTPException(503, "Invitations are not configured.")
    try:
        response = httpx.post(
            A.public_config()["url"] + "/auth/v1/admin/generate_link",
            headers={"apikey": key, "Authorization": "Bearer " + key},
            params={"redirect_to": callback},
            json={
                "type": "invite",
                "email": address,
                "data": {"ff_inviting_workspace": str(workspace)},
            },
            timeout=10,
        )
    except httpx.RequestError:
        raise HTTPException(
            503, "The invitation service is unavailable. You can try again."
        )
    if not response.is_success:
        raise HTTPException(
            409 if response.status_code < 500 else 503,
            "Could not create an invitation for this address.",
        )
    return response.json()


@router.post("/api/members/invite")
def invite(body: Invite):
    ctx = A.current.get()
    if not ctx or ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator access is required.")
    teams = assigned_teams(body.role, body.teams)
    with A.transaction() as conn:
        if not conn.execute(
            "select ff.reserve_new_invitation(%s)", (body.email,)
        ).fetchone()[0]:
            raise HTTPException(
                409,
                "An account already exists. Check your member directory for pending invitations.",
            )
        data = generate_invitation(body.email, ctx.id)
        conn.execute(
            "insert into ff.workspace_members(workspace_id,user_id,role) values(%s,%s,%s)",
            (ctx.id, UUID(data["id"]), body.role),
        )
        for team in teams:
            conn.execute(
                "insert into ff.team_assignments(workspace_id,user_id,team_id) values(%s,%s,%s)",
                (ctx.id, UUID(data["id"]), team),
            )
    return {"link": data["action_link"]}


@router.post("/api/members/{user_id}/renew-invitation")
def renew_invitation(user_id: UUID):
    ctx = A.current.get()
    if not ctx or ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator access is required.")
    with A.transaction() as conn:
        conn.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("ff-members:" + str(ctx.id),),
        )
        address = conn.execute("select ff.pending_invitee(%s)", (user_id,)).fetchone()[
            0
        ]
        if not address:
            raise HTTPException(
                409, "Only an active member's unused invitation can be renewed."
            )
        data = generate_invitation(address, ctx.id)
        if UUID(data["id"]) != user_id:
            raise HTTPException(
                409, "The invitation identity changed. Reload the directory."
            )
    return {"link": data["action_link"]}


@router.get("/api/members/teams")
def team_options():
    ctx = A.current.get()
    if not ctx or ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator access is required.")
    from api.main import _team_labels

    return _team_labels()


@router.get("/api/members")
def list_members():
    ctx = A.current.get()
    if not ctx or ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator access is required.")
    from psycopg.rows import dict_row

    with A.transaction() as conn, conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("select * from ff.admin_directory()")
        return cursor.fetchall()


class MemberUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool
    role: Literal["manager", "hr", "admin"]
    teams: list[int] = Field(default_factory=list, max_length=100)
    previous_role: Literal["manager", "hr", "admin"]
    previous_active: bool
    previous_teams: list[int] = Field(default_factory=list, max_length=100)


@router.put("/api/members/{user_id}")
def update_member(user_id: UUID, body: MemberUpdate):
    ctx = A.current.get()
    if not ctx or ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator access is required.")
    if user_id == ctx.user:
        raise HTTPException(409, "Another administrator must change your access.")
    teams = assigned_teams(body.role, body.teams)
    with A.transaction() as conn:
        # Serialize membership changes so simultaneous admins cannot remove each other.
        conn.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("ff-members:" + str(ctx.id),),
        )
        if not conn.execute("select ff.is_admin(%s)", (ctx.id,)).fetchone()[0]:
            raise HTTPException(403, "Workspace administrator access is required.")
        prior = conn.execute(
            "select role,active,team_ids from ff.admin_directory() where user_id=%s",
            (user_id,),
        ).fetchone()
        if not prior:
            raise HTTPException(404, "Member unavailable.")
        if prior != (
            body.previous_role,
            body.previous_active,
            sorted(set(body.previous_teams)),
        ):
            raise HTTPException(409, "This membership changed. Reload before saving.")
        conn.execute(
            "update ff.workspace_members set role=%s, active=%s where workspace_id=%s and user_id=%s",
            (body.role, body.active, ctx.id, user_id),
        )
        conn.execute(
            "delete from ff.team_assignments where workspace_id=%s and user_id=%s",
            (ctx.id, user_id),
        )
        for team in teams:
            conn.execute(
                "insert into ff.team_assignments(workspace_id,user_id,team_id) values(%s,%s,%s)",
                (ctx.id, user_id, team),
            )
    return {"updated": True}
