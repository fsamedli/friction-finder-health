-- The public form reaches this private inbox only through FastAPI.
create table ff.access_requests (
 id uuid primary key default gen_random_uuid(),
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 kind text not null check (kind in ('demo', 'invitation')),
 email text not null check (email = lower(trim(email)) and length(email) between 3 and 254),
 name text not null check (length(trim(name)) between 1 and 100),
 organization text not null check (length(trim(organization)) between 1 and 160),
 created_at timestamptz not null default now(),
 reviewed_at timestamptz,
 unique (workspace_id, email, kind)
);
create index access_requests_inbox on ff.access_requests(workspace_id, created_at desc, id);
alter table ff.access_requests enable row level security;
grant select, update(reviewed_at) on ff.access_requests to ff_api;
create policy admin_inbox on ff.access_requests for select to ff_api
 using (ff.is_admin(workspace_id));
create policy review_request on ff.access_requests for update to ff_api
 using (ff.is_admin(workspace_id)) with check (ff.is_admin(workspace_id));

-- Server chooses the destination. Retry receipts do not reveal whether an address exists.
create function ff.submit_access_request(destination uuid, request_kind text, address text, contact text, company text)
returns void language sql security definer set search_path = pg_catalog as $$
 insert into ff.access_requests(workspace_id,kind,email,name,organization)
 values(destination, request_kind, lower(trim(address)), trim(contact), trim(company))
 on conflict (workspace_id,email,kind) do nothing;
$$;
revoke all on function ff.submit_access_request(uuid,text,text,text,text) from public, anon, authenticated;
grant execute on function ff.submit_access_request(uuid,text,text,text,text) to ff_api;
