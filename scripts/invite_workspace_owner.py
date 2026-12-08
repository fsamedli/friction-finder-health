"""Create the first Friction Fixer invitation without sending mail. Keep its URL private."""

import argparse
import base64
import html
import json
import os
import tempfile
from pathlib import Path
from uuid import UUID
from urllib.parse import urlsplit, urlunsplit, quote

import httpx
import psycopg
from dotenv import dotenv_values

from scripts.provision_workspace import provision

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ID = UUID("3a37f565-0ba4-4f94-9589-3881c2cdd5f6")


def save_link(output, action_url):
    link = html.escape(action_url, quote=True)
    logo = base64.b64encode((ROOT / "web/public/friction-fixer.png").read_bytes()).decode("ascii")
    content = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>Administrator setup · Friction Fixer</title>
<style>
* {box-sizing:border-box}
body {margin:0; min-height:100svh; display:grid; place-items:center; padding:1.25rem;
  background:#f0f6fc; color:#102a49; font-family:system-ui,sans-serif}
main {width:min(100%,29rem); padding:clamp(1.5rem,5vw,2.5rem);
  border:1px solid #cad9e8; border-radius:.5rem; background:white}
.brand {width:185px; max-width:100%; height:auto}
h1 {font-size:clamp(2rem,5vw,2.6rem); line-height:1.06; letter-spacing:-.05em}
p {color:#415b73; line-height:1.55}
a {display:inline-block; margin-top:.65rem; padding:.8rem 1.15rem; border-radius:.25rem;
  font-weight:650; background:#1673c9; color:white; text-decoration:none}
a:focus-visible {outline:3px solid #102a49; outline-offset:4px}
</style></head>
""" + f"""<body><main><img class="brand" alt="Friction Fixer" src="data:image/png;base64,{logo}"><h1>Set up your administrator account.</h1>
<p>Choose a password of at least 12 characters to open the Lanford Health workspace.</p>
<a rel="noreferrer" href="{link}">Set my password</a></main></body></html>
"""
    with tempfile.NamedTemporaryFile(mode="w", dir=output.parent, delete=False) as f:
        f.write(content)
    os.replace(f.name, output)


def bootstrap(email, display=None, refresh=False):
    folder = ROOT / ".local/supabase-account"
    cfg = dotenv_values(folder / "runtime.env")
    pool = urlsplit(cfg["FF_DATABASE_URL"])
    ref = cfg["FF_SUPABASE_URL"].split("//")[1].split(".")[0]
    assert ref == "emcmaohzcnxaljzjclax" and pool.username == "ff_api." + ref
    password = dotenv_values(folder / ".env")["SUPABASE_DB_PASSWORD"]
    owner = urlunsplit(
        (
            pool.scheme,
            "postgres."
            + ref
            + ":"
            + quote(password, safe="")
            + "@"
            + pool.hostname
            + ":"
            + str(pool.port),
            pool.path,
            pool.query,
            "",
        )
    )
    output = folder / "owner-invitation.html"
    with psycopg.connect(owner, connect_timeout=10) as conn:
        conn.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s,0))", ("ff-owner-invite",)
        )
        workspace_exists = conn.execute(
            "select 1 from ff.workspaces where id=%s", (WORKSPACE_ID,)
        ).fetchone()
        user = conn.execute(
            """select u.id, u.invited_at is not null and u.email_confirmed_at is null
                      and coalesce(u.encrypted_password,'') = '', m.role, m.active
               from auth.users u left join ff.workspace_members m
               on m.user_id=u.id and m.workspace_id=%s where lower(u.email)=lower(%s)""",
            (WORKSPACE_ID, email),
        ).fetchone()
        if refresh:
            if not user or user[1:] != (True, "admin", True):
                raise SystemExit(
                    "Only an existing administrator's unused first invitation can be refreshed."
                )
        elif workspace_exists or user or output.exists():
            raise SystemExit(
                "Initial setup already exists. Use --refresh for an unused owner invitation."
            )
        elif not display:
            raise SystemExit("Supply --display-name for the first administrator.")
        key = cfg["FF_SUPABASE_ADMIN_KEY"]
        r = httpx.post(
            cfg["FF_SUPABASE_URL"] + "/auth/v1/admin/generate_link",
            headers={"apikey": key, "Authorization": "Bearer " + key},
            params={"redirect_to": cfg["FF_AUTH_CALLBACK"]},
            json={
                "type": "invite",
                "email": email,
                **({"data": {"display_name": display}} if display else {}),
            },
            timeout=15,
        )
        if not r.is_success:
            raise SystemExit(
                "Supabase declined the invitation (HTTP " + str(r.status_code) + ")."
            )
        data = r.json()
        if refresh and UUID(data["id"]) != user[0]:
            raise RuntimeError("Unexpected invitation identity.")
        if not refresh:
            provision(
                conn,
                WORKSPACE_ID,
                "Lanford Health",
                UUID(data["id"]),
                display,
                json.loads((ROOT / "data/generated/plans_seed.json").read_text()),
            )
    save_link(output, data["action_link"])
    print("Private first-password link saved at", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name")
    parser.add_argument(
        "--refresh", action="store_true", help="Renew an unused owner invitation."
    )
    args = parser.parse_args()
    bootstrap(args.email, args.display_name, args.refresh)
