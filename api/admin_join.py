"""Redeem a private workspace invitation using a username and a personal password."""

import hashlib
import json
import os
import re

import httpx
import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool

from api.access_requests import RequestWindow
from app import accounts

router = APIRouter()
JOIN_PATH = "/api/admin-join"
window = RequestWindow()
USERNAME_DOMAIN = "users.frictionfixer.invalid"


def create_account(token, username, password):
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    try:
        with accounts.transaction() as conn:
            invitation = conn.execute("select ff.admin_join_id(%s)", (digest,)).fetchone()[0]
    except (psycopg.Error, PoolTimeout):
        raise HTTPException(503, "Workspace setup is temporarily unavailable.")
    if not invitation:
        raise HTTPException(403, "This link is no longer active. Ask for a fresh invitation.")

    address = f"{username}@{USERNAME_DOMAIN}"
    key = os.environ["FF_SUPABASE_ADMIN_KEY"]
    try:
        result = httpx.post(
            accounts.public_config()["url"] + "/auth/v1/admin/users",
            headers={"apikey": key, "Authorization": "Bearer " + key},
            json={
                "email": address, "email_confirm": True, "password": password,
                "user_metadata": {"display_name": username},
                "app_metadata": {"ff_admin_join_id": str(invitation)},
            },
            timeout=15,
        )
    except httpx.RequestError:
        raise HTTPException(503, "Could not confirm setup. Try signing in with your chosen login.")
    if result.is_success:
        return JSONResponse({"username": username}, status_code=201, headers={"Cache-Control": "no-store"})
    error = result.json() if result.headers.get("content-type", "").startswith("application/json") else {}
    code = error.get("error_code") or error.get("code")
    if code in ("email_exists", "user_already_exists"):
        raise HTTPException(409, "That username is taken. Choose another or sign in.")
    if code == "weak_password":
        raise HTTPException(422, "Choose a longer password or a different passphrase.")
    raise HTTPException(503, "Could not complete setup. Try again or ask for a fresh link.")


@router.post(JOIN_PATH, status_code=201)
async def join(request: Request):
    if not accounts.enabled():
        raise HTTPException(404)
    window.admit(request.client.host if request.client else "unknown")
    # Parse explicitly so validation errors never echo the password or invitation.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise HTTPException(413, "Form is too large.")
        body.extend(chunk)
    try:
        fields = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, "Invalid form.")
    if not isinstance(fields, dict):
        raise HTTPException(400, "Invalid form.")
    token, username, password = (fields.get(k) for k in ("token", "username", "password"))
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(403, "Open the complete invitation link.")
    if not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9_]{3,32}", username):
        raise HTTPException(422, "Use 3–32 letters, numbers or underscores for your username.")
    if not isinstance(password, str) or len(password) < 12 or len(password.encode("utf-8", errors="replace")) > 72 or not password.isprintable():
        raise HTTPException(422, "Use a passphrase of at least 12 printable characters and at most 72 bytes.")
    return await run_in_threadpool(create_account, token, username.lower(), password)
