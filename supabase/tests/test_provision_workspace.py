"""Real PostgreSQL tests; run with FF_TEST_DATABASE_URL for the dedicated local project.

All fixtures use a single rolled-back transaction. No real accounts or email are created.
"""
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import pytest

psycopg = pytest.importorskip('psycopg')
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def connection():
    url = os.environ.get('FF_TEST_DATABASE_URL')
    if not url:
        pytest.skip('Set FF_TEST_DATABASE_URL for the isolated local Supabase project')
    con = psycopg.connect(url)
    try:
        yield con
    finally:
        con.rollback()
        con.close()


def provision(*args, **kwargs):
    # Load at call time so a missing implementation is an individual test failure.
    spec = importlib.util.spec_from_file_location('provision_workspace', ROOT / 'scripts/provision_workspace.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.provision(*args, **kwargs)


def user(con):
    uid = uuid4()
    con.execute('insert into auth.users(id,email) values(%s,%s)', (uid, f'{uid}@example.invalid'))
    return uid


def test_retry_preserves_membership_and_plan_edits(connection):
    uid, wid = user(connection), uuid4()
    seed = [{'id': 'plan-test', 'team_id': 4, 'status': 'approved', 'focus': 'Fixture'}]
    provision(connection, wid, 'Synthetic test', uid, 'Test admin', seed)
    connection.execute("update ff.plans set payload = '{\"focus\":\"User edited\"}' where workspace_id=%s", (wid,))
    connection.execute('update ff.workspace_members set active=false where workspace_id=%s', (wid,))
    provision(connection, wid, 'Synthetic test', uid, 'Test admin', seed)
    assert connection.execute('select count(*) from ff.workspaces where id=%s', (wid,)).fetchone()[0] == 1
    assert connection.execute('select count(*) from ff.plans where workspace_id=%s', (wid,)).fetchone()[0] == 1
    assert connection.execute('select payload from ff.plans where workspace_id=%s', (wid,)).fetchone()[0] == {'focus': 'User edited'}
    assert connection.execute('select active from ff.workspace_members where workspace_id=%s', (wid,)).fetchone()[0] is False


def test_missing_auth_user_creates_nothing(connection):
    wid = uuid4()
    with pytest.raises(ValueError, match='Auth user'):
        provision(connection, wid, 'Synthetic test', uuid4(), 'Test admin', [])
    assert connection.execute('select count(*) from ff.workspaces where id=%s', (wid,)).fetchone()[0] == 0


def test_existing_workspace_name_is_not_overwritten(connection):
    uid, wid = user(connection), uuid4()
    provision(connection, wid, 'Original workspace', uid, 'Test admin', [])
    with pytest.raises(ValueError, match='different name'):
        provision(connection, wid, 'Wrong workspace', uid, 'Test admin', [])
    assert connection.execute('select name from ff.workspaces where id=%s', (wid,)).fetchone()[0] == 'Original workspace'


def test_second_user_cannot_be_bootstrapped_into_existing_workspace(connection):
    owner, stranger, wid = user(connection), user(connection), uuid4()
    provision(connection, wid, 'Original workspace', owner, 'Owner', [])
    with pytest.raises(ValueError, match='existing workspace'):
        provision(connection, wid, 'Original workspace', stranger, 'Stranger', [])
    assert connection.execute('select count(*) from ff.workspace_members where workspace_id=%s', (wid,)).fetchone()[0] == 1


def test_invalid_seed_rolls_back_new_workspace(connection):
    uid, wid = user(connection), uuid4()
    with pytest.raises(ValueError, match='seed'):
        provision(connection, wid, 'Synthetic test', uid, 'Test admin', [{'id': 'broken', 'team_id': -1}])
    assert connection.execute('select count(*) from ff.workspaces where id=%s', (wid,)).fetchone()[0] == 0
