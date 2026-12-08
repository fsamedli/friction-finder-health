"""Bootstrap one synthetic workspace for an already-created Supabase Auth user.

Use the migration owner's connection only for this explicit setup operation. The
application must use ff_api instead. This script never creates Auth users or sends
mail; retries preserve existing membership, settings and manager work.
"""
import argparse
import json
import os
from pathlib import Path
from uuid import UUID

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb


def provision(connection, workspace_id: UUID, name: str, admin_user_id: UUID,
              display_name: str, seed: list[dict]) -> bool:
    """Return True on creation, False on retry; join any caller transaction."""
    workspace_id, admin_user_id = UUID(str(workspace_id)), UUID(str(admin_user_id))
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 160:
        raise ValueError('Workspace name must contain 1 to 160 characters')
    if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 160:
        raise ValueError('Display name must contain 1 to 160 characters')
    name, display_name = name.strip(), display_name.strip()
    if not isinstance(seed, list):
        raise ValueError('Plan seed must be a JSON list')
    seen = set()
    for plan in seed:
        if (not isinstance(plan, dict)
                or not isinstance(plan.get('id'), str)
                or not 1 <= len(plan['id']) <= 100
                or plan['id'] in seen
                or type(plan.get('team_id')) is not int or plan['team_id'] <= 0
                or plan.get('status') not in ('draft', 'approved')):
            raise ValueError('Invalid plan seed: unique id, positive team_id and status required')
        try:
            json.dumps(plan, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError('Invalid plan seed: JSON values required') from exc
        seen.add(plan['id'])

    # A savepoint also makes errors safe when called within a larger transaction.
    with connection.transaction():
        connection.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',
                           (f'ff-bootstrap:{workspace_id}',))
        if not connection.execute('select 1 from auth.users where id=%s',
                                  (admin_user_id,)).fetchone():
            raise ValueError('Auth user must exist before provisioning a workspace')
        existing = connection.execute('select name from ff.workspaces where id=%s',
                                      (workspace_id,)).fetchone()
        if existing:
            if existing[0] != name:
                raise ValueError('Workspace already exists with a different name')
            member = connection.execute(
                'select role from ff.workspace_members where workspace_id=%s and user_id=%s',
                (workspace_id, admin_user_id)).fetchone()
            if not member or member[0] != 'admin':
                raise ValueError('Cannot bootstrap another administrator into an existing workspace')
            return False

        connection.execute('insert into ff.workspaces(id,name) values(%s,%s)',
                           (workspace_id, name))
        connection.execute(
            'insert into ff.profiles(user_id,display_name) values(%s,%s) on conflict do nothing',
            (admin_user_id, display_name))
        connection.execute(
            "insert into ff.workspace_members(workspace_id,user_id,role) values(%s,%s,'admin')",
            (workspace_id, admin_user_id))
        connection.execute('insert into ff.workspace_settings(workspace_id) values(%s)',
                           (workspace_id,))
        for plan in seed:
            connection.execute(
                'insert into ff.plans(workspace_id,id,created_by,team_id,status,payload) '
                'values(%s,%s,%s,%s,%s,%s)',
                (workspace_id, plan['id'], admin_user_id, plan['team_id'], plan['status'], Jsonb(plan)))
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace-id', type=UUID, required=True,
                        help='Choose once and reuse the same UUID for retries')
    parser.add_argument('--admin-user-id', type=UUID, required=True,
                        help='An existing Supabase Auth user UUID')
    parser.add_argument('--name', required=True)
    parser.add_argument('--display-name', required=True)
    parser.add_argument('--seed-plans', type=Path, help='Optional synthetic plan JSON list')
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
    database_url = os.environ.get('FF_DATABASE_ADMIN_URL')
    if not database_url:
        parser.error('Set FF_DATABASE_ADMIN_URL in the ignored .env file')
    try:
        seed = json.loads(args.seed_plans.read_text()) if args.seed_plans else []
        with psycopg.connect(database_url, connect_timeout=10) as connection:
            created = provision(connection, args.workspace_id, args.name,
                                args.admin_user_id, args.display_name, seed)
    except (ValueError, OSError, psycopg.Error):
        # Provider exception text can contain credentials or row values.
        parser.exit(1, 'Provisioning did not finish successfully. Check the connection, '
                       'Auth user, workspace identity and seed file; retry with the same workspace ID.\n')
    print('Workspace created.' if created else 'Workspace already exists; preserved existing work.')


if __name__ == '__main__':
    main()
