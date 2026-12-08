-- A generated Auth invitation may outlive an API timeout or a rolled-back membership
-- write. Resume only an unused invitation stamped by this server for this workspace.
create or replace function ff.reserve_new_invitation(address text) returns boolean
language plpgsql security definer set search_path=pg_catalog as $$
declare
 candidate auth.users%rowtype;
begin
 if not ff.is_admin(ff.selected_workspace()) then
   raise exception 'Administrator access is required' using errcode='42501';
 end if;
 perform pg_advisory_xact_lock(hashtextextended('ff-invite:' || lower(trim(address)), 0));
 select * into candidate from auth.users where lower(email)=lower(trim(address));
 if not found then return true; end if;
 return coalesce(candidate.raw_user_meta_data->>'ff_inviting_workspace' = ff.selected_workspace()::text, false)
   and candidate.invited_at is not null and candidate.email_confirmed_at is null
   and candidate.last_sign_in_at is null and coalesce(candidate.encrypted_password,'')=''
   and not exists (select 1 from ff.workspace_members m where m.user_id=candidate.id);
end $$;

-- Only a never-accepted invitation to a single active membership can be renewed.
create function ff.pending_invitee(target uuid) returns text
language sql stable security definer set search_path=pg_catalog as $$
 select u.email::text from auth.users u
 join ff.workspace_members m on m.user_id=u.id and m.workspace_id=ff.selected_workspace()
 where u.id=target and m.active and ff.is_admin(m.workspace_id)
   and u.invited_at is not null and u.email_confirmed_at is null
   and u.last_sign_in_at is null and coalesce(u.encrypted_password,'')=''
   and not exists (select 1 from ff.workspace_members other
                    where other.user_id=target and other.workspace_id<>m.workspace_id);
$$;
revoke all on function ff.pending_invitee(uuid) from public, anon, authenticated;
grant execute on function ff.pending_invitee(uuid) to ff_api;
