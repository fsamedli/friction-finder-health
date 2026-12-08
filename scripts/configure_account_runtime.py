"""Prepare owner-only runtime configuration for the explicitly selected project."""

import argparse
import json
import os
import secrets
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, quote

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]


def configure(local=False):
    folder = ROOT / ".local" / ("account-test" if local else "supabase-account")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    dest = folder / "runtime.env"
    if dest.exists():
        return dest
    env = dict(os.environ)

    def cli(*args):
        r = subprocess.run(
            ["supabase", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(r.stdout)

    if local:
        status = cli("status", "-o", "json")
        admin_url = status["DB_URL"]
        url = status["API_URL"]
        key = status["PUBLISHABLE_KEY"]
        secret = status["SECRET_KEY"]
        login = "ff_api"
    else:
        env.pop("SUPABASE_ACCESS_TOKEN", None)
        env.pop("SUPABASE_PROFILE", None)
        env["SUPABASE_HOME"] = str(folder / "home")
        ref = (ROOT / "supabase/.temp/project-ref").read_text().strip()
        # Ensure this checkout cannot silently configure a different organization.
        org = json.loads((folder / "organization.json").read_text())["id"]
        flags = [
            "--profile",
            str(folder / "profile.yaml"),
            "--agent",
            "no",
            "-o",
            "json",
        ]
        projects = cli("projects", "list", *flags)
        assert any(
            p["ref"] == ref
            and p["organization_id"] == org
            and p["name"] == "friction-fixer"
            for p in projects
        )
        from dotenv import dotenv_values

        pw = dotenv_values(folder / ".env")["SUPABASE_DB_PASSWORD"]
        pool = urlsplit((ROOT / "supabase/.temp/pooler-url").read_text().strip())
        assert pool.username == "postgres." + ref and pool.hostname.endswith(
            ".pooler.supabase.com"
        )
        admin_url = urlunsplit(
            (
                "postgresql",
                f"{pool.username}:{quote(pw,safe='')}@{pool.hostname}:{pool.port or 5432}",
                pool.path,
                "sslmode=require",
                "",
            )
        )
        keys = cli("projects", "api-keys", "--reveal", "--project-ref", ref, *flags)
        key = next(k["api_key"] for k in keys if k["type"] == "publishable")
        secret = next(k["api_key"] for k in keys if k["type"] == "secret")
        url = "https://" + ref + ".supabase.co"
        login = "ff_api." + ref
    if not secret.isascii() or not secret.startswith("sb_secret_"):
        raise ValueError("Supabase returned a masked or invalid server key.")
    pwd = secrets.token_urlsafe(36)
    u = urlsplit(admin_url)
    db = urlunsplit(
        (u.scheme, f"{login}:{pwd}@{u.hostname}:{u.port or 5432}", u.path, u.query, "")
    )
    with psycopg.connect(admin_url, connect_timeout=10) as c:
        row = c.execute(
            "select rolcanlogin,rolsuper,rolbypassrls from pg_roles where rolname='ff_api'"
        ).fetchone()
        if row != (False, False, False):
            raise RuntimeError(
                "Expected a new restricted NOLOGIN role. An existing runtime needs its original configuration."
            )
        with os.fdopen(
            os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as f:
            f.write(
                f"FF_ACCOUNT_MODE=supabase\nFF_SUPABASE_URL={url}\nFF_SUPABASE_PUBLISHABLE_KEY={key}\nFF_DATABASE_URL={db}\nFF_SUPABASE_ADMIN_KEY={secret}\nFF_AUTH_CALLBACK=http://127.0.0.1:8031/auth/callback\nFF_INTAKE_WORKSPACE_ID=3a37f565-0ba4-4f94-9589-3881c2cdd5f6\n"
            )
        c.execute(
            sql.SQL("alter role ff_api login password {}").format(sql.Literal(pwd))
        )
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true")
    print(configure(parser.parse_args().local))
