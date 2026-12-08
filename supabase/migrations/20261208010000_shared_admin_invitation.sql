-- Only the operator can issue or revoke a shared invitation. Store a SHA-256 hash.
create table ff.admin_join_links (
    id uuid primary key default gen_random_uuid(),
    token_hash text not null unique check (token_hash ~ '^[0-9a-f]{64}$'),
    workspace_id uuid not null references ff.workspaces(id) on delete cascade,
    expires_at timestamptz not null
);
revoke all on ff.admin_join_links from public, anon, authenticated, ff_api;

create function ff.admin_join_id(digest text) returns uuid
language sql stable security definer set search_path = pg_catalog as $$
    select id from ff.admin_join_links
    where token_hash = digest and expires_at > statement_timestamp()
$$;
revoke all on function ff.admin_join_id(text) from public, anon, authenticated;
grant execute on function ff.admin_join_id(text) to ff_api;

-- Auth's admin API alone sets app_metadata. Recheck expiry when creating the identity
-- so membership and account creation commit together, even after a network retry.
create function ff.join_invited_admin() returns trigger
language plpgsql security definer set search_path = pg_catalog as $$
declare
    target uuid;
begin
    select workspace_id into strict target from ff.admin_join_links
      where id = (new.raw_app_meta_data->>'ff_admin_join_id')::uuid
        and expires_at > clock_timestamp() for share;
    insert into ff.workspace_members(workspace_id, user_id, role)
      values (target, new.id, 'admin');
    return new;
end $$;
revoke all on function ff.join_invited_admin() from public, anon, authenticated, ff_api;
create trigger ff_join_invited_admin after insert on auth.users for each row
    when (new.raw_app_meta_data ? 'ff_admin_join_id')
    execute function ff.join_invited_admin();
