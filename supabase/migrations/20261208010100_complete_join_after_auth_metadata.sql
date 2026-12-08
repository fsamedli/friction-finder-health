-- Hosted GoTrue can insert the user before attaching admin-supplied app metadata.
create trigger ff_complete_invited_admin
after update of raw_app_meta_data on auth.users for each row
when (
    not coalesce(old.raw_app_meta_data ? 'ff_admin_join_id', false)
    and new.raw_app_meta_data ? 'ff_admin_join_id'
)
execute function ff.join_invited_admin();
