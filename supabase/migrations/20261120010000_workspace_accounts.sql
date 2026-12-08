-- Friction Fixer: private application records. Browser roles cannot bypass FastAPI.
create schema ff;
revoke all on schema ff from public, anon, authenticated;
alter default privileges in schema ff revoke execute on functions from public;

-- Login/password are provisioned separately, never committed in a migration.
create role ff_api nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;
grant ff_api to postgres with set true;
grant usage on schema ff to ff_api;

create function ff.actor_id() returns uuid language sql stable
set search_path = pg_catalog as $$
 select nullif(current_setting('ff.user_id', true), '')::uuid
$$;
create function ff.selected_workspace() returns uuid language sql stable
set search_path = pg_catalog as $$
 select nullif(current_setting('ff.workspace_id', true), '')::uuid
$$;

create table ff.profiles (
 user_id uuid primary key references auth.users(id) on delete cascade,
 display_name text not null check (length(display_name) between 1 and 160),
 created_at timestamptz not null default now()
);
create table ff.workspaces (
 id uuid primary key default gen_random_uuid(),
 name text not null check (length(name) between 1 and 160),
 dataset_id text not null default 'lanford-synthetic-v1' check (dataset_id = 'lanford-synthetic-v1'),
 fictional boolean not null default true check (fictional),
 created_at timestamptz not null default now()
);
create table ff.workspace_members (
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade,
 role text not null check (role in ('manager','hr','admin')),
 active boolean not null default true,
 created_at timestamptz not null default now(),
 primary key (workspace_id,user_id)
);
create index on ff.workspace_members(user_id,workspace_id) where active;
create table ff.team_assignments (
 workspace_id uuid not null,
 user_id uuid not null,
 team_id integer not null check (team_id > 0),
 primary key(workspace_id,user_id,team_id),
 foreign key(workspace_id,user_id) references ff.workspace_members(workspace_id,user_id) on delete cascade
);

-- SECURITY DEFINER helpers avoid recursive membership RLS. No dynamic SQL;
-- fixed search path and no EXECUTE grant to browser roles.
create function ff.member_role(w uuid) returns text language sql stable security definer
set search_path = pg_catalog, ff as $$
 select m.role from ff.workspace_members m
 where m.workspace_id = w and w = ff.selected_workspace()
   and m.user_id = ff.actor_id() and m.active
$$;
create function ff.can_read(w uuid) returns boolean language sql stable security definer
set search_path = pg_catalog, ff as $$ select ff.member_role(w) is not null $$;
create function ff.is_admin(w uuid) returns boolean language sql stable security definer
set search_path = pg_catalog, ff as $$ select coalesce(ff.member_role(w) = 'admin',false) $$;
create function ff.can_write_team(w uuid,t integer) returns boolean language sql stable security definer
set search_path = pg_catalog, ff as $$
 select ff.is_admin(w) or (ff.member_role(w) = 'manager' and exists (
  select 1 from ff.team_assignments a where a.workspace_id=w and a.user_id=ff.actor_id() and a.team_id=t))
$$;
-- The session bootstrap needs memberships before a workspace is selected.
create function ff.my_memberships()
returns table(workspace_id uuid, workspace_name text, role text, team_ids integer[])
language sql stable security definer set search_path = pg_catalog, ff as $$
 select m.workspace_id,w.name,m.role,
  coalesce((select array_agg(a.team_id order by a.team_id) from ff.team_assignments a
   where a.workspace_id=m.workspace_id and a.user_id=m.user_id),'{}'::integer[])
 from ff.workspace_members m join ff.workspaces w on w.id=m.workspace_id
 where m.user_id=ff.actor_id() and m.active order by w.name,m.workspace_id
$$;

create table ff.plans (
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 id text not null check (length(id) between 1 and 100),
 created_by uuid not null references auth.users(id),
 team_id integer not null check (team_id > 0),
 status text not null check (status in ('draft','approved')),
 payload jsonb not null check (jsonb_typeof(payload)='object'),
 revision bigint not null default 1 check (revision > 0),
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(),
 primary key(workspace_id,id)
);
create table ff.plan_events (
 id uuid primary key default gen_random_uuid(),
 workspace_id uuid not null,
 plan_id text not null,
 actor_id uuid not null references auth.users(id),
 event_type text not null,
 details jsonb not null default '{}',
 created_at timestamptz not null default now(),
 foreign key(workspace_id,plan_id) references ff.plans(workspace_id,id)
);
create index on ff.plan_events(workspace_id,plan_id,created_at);
create table ff.drafts (
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade,
 team_id integer not null check (team_id > 0),
 payload jsonb not null check (jsonb_typeof(payload)='object'),
 revision bigint not null default 1 check (revision > 0),
 updated_at timestamptz not null default now(),
 primary key(workspace_id,user_id,team_id)
);
create table ff.investigations (
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 id text not null check (length(id) between 1 and 100),
 created_by uuid not null references auth.users(id),
 conversation_id text,
 question text not null,
 status text not null check (status in ('running','completed','failed','interrupted')),
 data_revision bigint not null check (data_revision > 0),
 result jsonb,
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(),
 primary key(workspace_id,id)
);
create index on ff.investigations(workspace_id,created_by,conversation_id);
create table ff.review_snapshots (
 workspace_id uuid not null,
 plan_id text not null,
 data_revision bigint not null check (data_revision > 0),
 as_of date not null,
 result jsonb not null check (jsonb_typeof(result)='object'),
 calculated_at timestamptz not null default now(),
 primary key(workspace_id,plan_id,data_revision,as_of),
 foreign key(workspace_id,plan_id) references ff.plans(workspace_id,id)
);
create table ff.workspace_files (
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 id uuid not null default gen_random_uuid(),
 uploaded_by uuid not null references auth.users(id),
 kind text not null check (kind='operating_counts'),
 filename text not null check (length(filename) between 1 and 255),
 content bytea not null check (octet_length(content) between 1 and 2097152),
 checksum text generated always as (encode(sha256(content),'hex')) stored,
 created_at timestamptz not null default now(),
 primary key(workspace_id,id)
);
create table ff.workspace_settings (
 workspace_id uuid primary key references ff.workspaces(id) on delete cascade,
 costs jsonb not null default '{}' check (jsonb_typeof(costs)='object'),
 data_revision bigint not null default 1 check (data_revision > 0),
 active_file_id uuid,
 foreign key(workspace_id,active_file_id) references ff.workspace_files(workspace_id,id)
);
create table ff.feedback (
 workspace_id uuid not null references ff.workspaces(id) on delete cascade,
 id uuid not null default gen_random_uuid(),
 user_id uuid not null references auth.users(id),
 target_kind text not null check (target_kind in ('plan','investigation','ask','study')),
 target_id text not null,
 payload jsonb not null check (jsonb_typeof(payload)='object'),
 created_at timestamptz not null default now(),
 primary key(workspace_id,id)
);

alter table ff.profiles enable row level security;
alter table ff.workspaces enable row level security;
alter table ff.workspace_members enable row level security;
alter table ff.team_assignments enable row level security;
alter table ff.plans enable row level security;
alter table ff.plan_events enable row level security;
alter table ff.drafts enable row level security;
alter table ff.investigations enable row level security;
alter table ff.review_snapshots enable row level security;
alter table ff.workspace_files enable row level security;
alter table ff.workspace_settings enable row level security;
alter table ff.feedback enable row level security;

create policy profile_self on ff.profiles for all to ff_api
 using (user_id=ff.actor_id()) with check(user_id=ff.actor_id());
create policy workspace_read on ff.workspaces for select to ff_api using(ff.can_read(id));
create policy workspace_update on ff.workspaces for update to ff_api using(ff.is_admin(id)) with check(ff.is_admin(id));
create policy members_read on ff.workspace_members for select to ff_api using(ff.can_read(workspace_id));
create policy members_insert on ff.workspace_members for insert to ff_api with check(ff.is_admin(workspace_id));
create policy members_update on ff.workspace_members for update to ff_api using(ff.is_admin(workspace_id)) with check(ff.is_admin(workspace_id));
create policy assignments_read on ff.team_assignments for select to ff_api using(ff.can_read(workspace_id));
create policy assignments_write on ff.team_assignments for all to ff_api using(ff.is_admin(workspace_id)) with check(ff.is_admin(workspace_id));

create policy plans_read on ff.plans for select to ff_api
 using(ff.can_read(workspace_id) and (status='approved' or created_by=ff.actor_id()));
create policy plans_insert on ff.plans for insert to ff_api
 with check(ff.can_write_team(workspace_id,team_id) and created_by=ff.actor_id());
create policy plans_update on ff.plans for update to ff_api
 using(ff.can_write_team(workspace_id,team_id) and (status='approved' or created_by=ff.actor_id()))
 with check(ff.can_write_team(workspace_id,team_id) and (status='approved' or created_by=ff.actor_id()));
create policy events_read on ff.plan_events for select to ff_api
 using(ff.can_read(workspace_id) and exists(select 1 from ff.plans p where p.workspace_id=plan_events.workspace_id and p.id=plan_events.plan_id));
create policy drafts_private on ff.drafts for all to ff_api
 using(user_id=ff.actor_id() and ff.can_write_team(workspace_id,team_id))
 with check(user_id=ff.actor_id() and ff.can_write_team(workspace_id,team_id));
create policy investigations_private on ff.investigations for all to ff_api
 using(created_by=ff.actor_id() and ff.can_read(workspace_id))
 with check(created_by=ff.actor_id() and ff.can_read(workspace_id));
create policy reviews_read on ff.review_snapshots for select to ff_api
 using(ff.can_read(workspace_id) and exists(select 1 from ff.plans p where p.workspace_id=review_snapshots.workspace_id and p.id=review_snapshots.plan_id));
create policy reviews_insert on ff.review_snapshots for insert to ff_api with check(ff.can_read(workspace_id));
create policy files_read on ff.workspace_files for select to ff_api using(ff.can_read(workspace_id));
create policy files_insert on ff.workspace_files for insert to ff_api with check(ff.is_admin(workspace_id) and uploaded_by=ff.actor_id());
create policy settings_read on ff.workspace_settings for select to ff_api using(ff.can_read(workspace_id));
create policy settings_insert on ff.workspace_settings for insert to ff_api with check(ff.is_admin(workspace_id));
create policy settings_update on ff.workspace_settings for update to ff_api using(ff.is_admin(workspace_id)) with check(ff.is_admin(workspace_id));
create policy feedback_read on ff.feedback for select to ff_api using(ff.can_read(workspace_id) and (user_id=ff.actor_id() or ff.is_admin(workspace_id)));
create policy feedback_insert on ff.feedback for insert to ff_api with check(ff.can_read(workspace_id) and user_id=ff.actor_id());

grant execute on function ff.actor_id(),ff.selected_workspace(),ff.member_role(uuid),ff.can_read(uuid),ff.is_admin(uuid),ff.can_write_team(uuid,integer),ff.my_memberships() to ff_api;
grant select,insert,update on ff.profiles to ff_api;
grant select on ff.workspaces to ff_api;
grant update(name) on ff.workspaces to ff_api;
grant select,insert,update on ff.workspace_members to ff_api;
grant select,insert,update,delete on ff.team_assignments to ff_api;
grant select,insert,update on ff.plans to ff_api;
grant select on ff.plan_events to ff_api;
grant select,insert,update,delete on ff.drafts to ff_api;
grant select,insert,update on ff.investigations to ff_api;
grant select,insert on ff.review_snapshots to ff_api;
grant select,insert on ff.workspace_files to ff_api;
grant select,insert,update on ff.workspace_settings to ff_api;
grant select,insert on ff.feedback to ff_api;

-- Ownership/team identity cannot be moved after a plan exists, even by an admin.
create function ff.guard_plan_identity() returns trigger language plpgsql
set search_path = pg_catalog,ff as $$
begin
 if (new.workspace_id,new.id,new.created_by,new.team_id) is distinct from
    (old.workspace_id,old.id,old.created_by,old.team_id) then
  raise exception 'Plan identity cannot be changed' using errcode='42501';
 end if;
 new.revision := old.revision + 1;
 new.updated_at := now();
 return new;
end $$;
create trigger plan_identity before update on ff.plans for each row execute function ff.guard_plan_identity();

-- Audit rows are generated from verified context. Normal callers cannot write them.
create function ff.record_plan_event() returns trigger language plpgsql security definer
set search_path = pg_catalog,ff as $$
declare kind text;
begin
 if ff.actor_id() is null then return new; end if; -- owner-only fixture/bootstrap load
 if tg_op='INSERT' then kind := case when new.status='approved' then 'approved' else 'created' end;
 elsif old.status is distinct from new.status and new.status='approved' then kind := 'approved';
 else kind := 'updated'; end if;
 insert into ff.plan_events(workspace_id,plan_id,actor_id,event_type,details)
 values(new.workspace_id,new.id,ff.actor_id(),kind,jsonb_build_object('revision',new.revision,'payload',new.payload));
 return new;
end $$;
create trigger plan_audit after insert or update on ff.plans for each row execute function ff.record_plan_event();
