-- Show an administrator just the accounts that already belong to their selected workspace.
create function ff.admin_directory() returns table (
 user_id uuid, display_name text, email text, role text, active boolean,
 setup_complete boolean, team_ids integer[]
) language sql stable security definer set search_path=pg_catalog as $$
 select m.user_id, coalesce(p.display_name,'Member'), u.email::text, m.role, m.active,
        u.email_confirmed_at is not null,
        array(select a.team_id from ff.team_assignments a where
               a.workspace_id=m.workspace_id and a.user_id=m.user_id order by a.team_id)
 from ff.workspace_members m
 join auth.users u on u.id=m.user_id
 left join ff.profiles p on p.user_id=m.user_id
 where m.workspace_id=ff.selected_workspace() and ff.is_admin(m.workspace_id)
 order by m.active desc, lower(u.email), m.user_id;
$$;
revoke all on function ff.admin_directory() from public, anon, authenticated;
grant execute on function ff.admin_directory() to ff_api;
