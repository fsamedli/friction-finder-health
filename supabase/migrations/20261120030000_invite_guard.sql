-- A manually shared invitation may only onboard a new Auth identity. Never let a
-- workspace administrator mint a sign-in link for an existing account.
create function ff.reserve_new_invitation(address text) returns boolean
language plpgsql security definer set search_path=pg_catalog as $$
begin
 if not ff.is_admin(ff.selected_workspace()) then
   raise exception 'Administrator access is required' using errcode='42501';
 end if;
 perform pg_advisory_xact_lock(hashtextextended('ff-invite:' || lower(trim(address)), 0));
 return not exists (select 1 from auth.users where lower(email)=lower(trim(address)));
end $$;
revoke all on function ff.reserve_new_invitation(text) from public,anon,authenticated;
grant execute on function ff.reserve_new_invitation(text) to ff_api;
