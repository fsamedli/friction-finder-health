"""Public interest form with a private, workspace-scoped administrator inbox."""

import os
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request
from psycopg.rows import dict_row
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field

from app import accounts

router = APIRouter()
PUBLIC_PATH = "/api/access-requests"


class RequestWindow:
    """Keep a bounded one-minute burst limit per peer on this API worker."""

    def __init__(self):
        self.lock = Lock()
        self.minute = -1
        self.counts = {}

    def admit(self, peer):
        minute = int(monotonic() // 60)
        with self.lock:
            if self.minute != minute:
                self.counts.clear()
                self.minute = minute
            count = self.counts.get(peer, 0)
            if count >= 12 or (not count and len(self.counts) >= 4096):
                raise HTTPException(
                    429,
                    "Too many requests. Try again in a minute.",
                    headers={"Retry-After": "60"},
                )
            self.counts[peer] = count + 1


window = RequestWindow()


class AccessRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    kind: Literal["demo", "invitation"]
    email: str = Field(
        min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
    )
    name: str = Field(min_length=1, max_length=100)
    organization: str = Field(min_length=1, max_length=160)


@router.post(PUBLIC_PATH, status_code=202)
def submit(body: AccessRequest, request: Request):
    try:
        destination = UUID(os.environ.get("FF_INTAKE_WORKSPACE_ID", ""))
    except ValueError:
        raise HTTPException(503, "Requests are unavailable in this environment.")
    if not accounts.enabled():
        raise HTTPException(503, "Requests are unavailable in this environment.")
    window.admit(request.client.host if request.client else "unknown")
    try:
        with accounts.transaction() as conn:
            conn.execute(
                "select ff.submit_access_request(%s,%s,%s,%s,%s)",
                (destination, body.kind, body.email, body.name, body.organization),
            )
    except (psycopg.Error, PoolTimeout):
        raise HTTPException(503, "Your request could not be saved. Please try again.")
    return {"received": True}


def require_admin():
    ctx = accounts.current.get()
    if not ctx or ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator access is required.")


@router.get("/api/members/requests")
def inbox(reviewed: bool = False, offset: int = Query(default=0, ge=0)):
    require_admin()
    with accounts.transaction() as conn, conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """select id, kind, email, name, organization, created_at, reviewed_at
               from ff.access_requests where (reviewed_at is not null) = %s
               order by created_at desc, id limit 26 offset %s""",
            (reviewed, offset),
        )
        rows = cursor.fetchall()
    return {"items": rows[:25], "more": len(rows) > 25}


@router.post("/api/members/requests/{request_id}/review")
def review(request_id: UUID):
    require_admin()
    with accounts.transaction() as conn:
        updated = conn.execute(
            """update ff.access_requests set reviewed_at = coalesce(reviewed_at, now())
               where id=%s returning id""",
            (request_id,),
        ).fetchone()
    if not updated:
        raise HTTPException(404, "Request unavailable.")
    return {"reviewed": True}
