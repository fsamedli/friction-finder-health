"""Disposable browser sessions for the separate, synthetic Lanford rehearsal server."""

import asyncio
import os
import secrets
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

from fastapi.responses import JSONResponse

COOKIE = "ff_rehearsal"
IDLE_SECONDS = 2 * 60 * 60
MAX_SESSIONS = 8
MAX_REQUEST_BYTES = 2 * 1024 * 1024 + 8192  # include the CSV multipart envelope
MAX_SESSION_INPUT = 8 * 1024 * 1024


@dataclass
class Session:
    browser_scope: str = field(default_factory=lambda: secrets.token_hex(12))
    files: TemporaryDirectory = field(
        default_factory=lambda: TemporaryDirectory(prefix="ff-rehearsal-")
    )
    revision: int = 0
    stores: dict = field(default_factory=dict)
    last_seen: float = field(default_factory=monotonic)
    in_use: int = 0
    writes: int = 0
    input_bytes: int = 0
    model_requests: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def reset(self):
        for file in Path(self.files.name).iterdir():
            if file.is_file():
                file.unlink()
        self.stores.clear()
        self.revision += 1


current: ContextVar[Session | None] = ContextVar("rehearsal", default=None)
_sessions = {}
_registry_lock = Lock()


def path(fallback):
    session = current.get()
    return Path(session.files.name) / fallback.name if session else fallback


def store(name, fallback):
    session = current.get()
    return session.stores.setdefault(name, {}) if session else fallback


def enabled():
    return os.getenv("FF_REHEARSAL_SESSIONS") == "1"


def _checkout(token, bootstrap):
    with _registry_lock:
        now = monotonic()
        for key, session in list(_sessions.items()):
            if not session.in_use and now - session.last_seen >= IDLE_SECONDS:
                del _sessions[key]
                session.files.cleanup()
        if token not in _sessions:
            if not bootstrap:
                return None, token, 401
            if len(_sessions) >= MAX_SESSIONS:
                return None, token, 429
            token = secrets.token_urlsafe(32)
            _sessions[token] = Session()
        session = _sessions[token]
        session.last_seen = now
        session.in_use += 1
        return session, token, 200


async def isolate(request, call_next):
    route = request.url.path.rstrip("/")
    if not enabled() or not route.startswith("/api/"):
        return await call_next(request)
    if (
        os.getenv("FF_ACCOUNT_MODE", "demo") != "demo"
        or os.getenv("FF_DATABASE_URL")
        or os.getenv("FF_SUPABASE_ADMIN_KEY")
    ):
        return JSONResponse(
            {"detail": "Use a separate synthetic rehearsal process."}, status_code=503
        )
    session, token, status = _checkout(
        request.cookies.get(COOKIE), route == "/api/auth/config"
    )
    if not session:
        detail = (
            "Reopen the demo to start a fresh rehearsal."
            if status == 401
            else "All rehearsal sessions are in use."
        )
        return JSONResponse({"detail": detail}, status_code=status)
    try:
        async with session.lock:
            mutation = (
                request.method not in ("GET", "HEAD", "OPTIONS")
                and route != "/api/demo"
            )
            if mutation and session.writes >= 200:
                return JSONResponse(
                    {"detail": "This rehearsal has reached its request limit."},
                    status_code=429,
                )
            if mutation:
                declared = request.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_REQUEST_BYTES:
                    return JSONResponse(
                        {"detail": "This rehearsal request is too large."},
                        status_code=413,
                    )
                size = len(await request.body())
                if (
                    size > MAX_REQUEST_BYTES
                    or session.input_bytes + size > MAX_SESSION_INPUT
                ):
                    return JSONResponse(
                        {"detail": "This rehearsal has reached its input size limit."},
                        status_code=413,
                    )
                session.input_bytes += size
                session.writes += 1
            handle = current.set(session)
            try:
                response = await call_next(request)
            finally:
                current.reset(handle)
            response.headers["Cache-Control"] = "private, no-store"
            if request.cookies.get(COOKIE) != token:
                response.set_cookie(
                    COOKIE,
                    token,
                    httponly=True,
                    samesite="lax",
                    secure=request.url.scheme == "https",
                )
            return response
    finally:
        with _registry_lock:
            session.in_use -= 1
            session.last_seen = monotonic()
