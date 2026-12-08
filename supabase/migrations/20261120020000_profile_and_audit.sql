-- LuxeGetir: extend the Auth identity with a profile, without granting membership on signup.
alter table ff.profiles add column updated_at timestamptz not null default now();
create function ff.touch_profile() returns trigger language plpgsql set search_path = pg_catalog as $$
begin new.updated_at := now(); return new; end $$;
create trigger touch_profile before update on ff.profiles for each row execute function ff.touch_profile();

create function ff.initialize_profile() returns trigger language plpgsql security definer set search_path = pg_catalog as $$
begin
 insert into ff.profiles(user_id, display_name)
 values (new.id, left(coalesce(nullif(trim(new.raw_user_meta_data->>'display_name'),''), nullif(split_part(new.email,'@',1),''),'Member'),160))
 on conflict (user_id) do nothing;
 return new;
end $$;
create trigger ff_initialize_profile after insert on auth.users for each row execute function ff.initialize_profile();

-- SOVA: protect the ledger at the table as well as through restricted grants.
create function ff.reject_event_change() returns trigger language plpgsql set search_path = pg_catalog as $$
begin raise exception 'Plan history is append-only' using errcode='42501'; end $$;
create trigger protect_plan_history before update or delete on ff.plan_events for each row execute function ff.reject_event_change();
revoke execute on function ff.initialize_profile(), ff.touch_profile(), ff.reject_event_change() from public, anon, authenticated;
create unique index plan_request_once on ff.plans(workspace_id,created_by,(payload->>'request_id'))
 where nullif(payload->>'request_id','') is not null;
