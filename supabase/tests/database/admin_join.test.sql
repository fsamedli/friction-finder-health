begin;
create extension if not exists pgtap with schema extensions;
set search_path = public, extensions;
select plan(3);

insert into ff.workspaces(id, name)
values ('10000000-0000-4000-8000-000000000082', 'Join regression');
insert into ff.admin_join_links(id, workspace_id, token_hash, expires_at)
values ('20000000-0000-4000-8000-000000000082',
        '10000000-0000-4000-8000-000000000082', repeat('1',64), now() + interval '1 hour');

-- GoTrue may write admin metadata on insert or on its subsequent update.
insert into auth.users(id, email, raw_app_meta_data) values
('30000000-0000-4000-8000-000000000082', 'first@example.invalid',
 '{"ff_admin_join_id":"20000000-0000-4000-8000-000000000082"}'),
('30000000-0000-4000-8000-000000000083', 'second@example.invalid', '{}');
select is((select count(*) from ff.workspace_members where workspace_id='10000000-0000-4000-8000-000000000082' and role='admin'),1::bigint,'Insert creates one admin');
update auth.users set raw_app_meta_data='{"ff_admin_join_id":"20000000-0000-4000-8000-000000000082"}'
where id='30000000-0000-4000-8000-000000000083';
select is((select count(*) from ff.workspace_members where workspace_id='10000000-0000-4000-8000-000000000082' and role='admin'),2::bigint,'Later metadata assignment also creates membership');
update ff.workspace_members set active=false where user_id='30000000-0000-4000-8000-000000000083';
update auth.users set raw_app_meta_data=raw_app_meta_data where id='30000000-0000-4000-8000-000000000083';
select is((select active from ff.workspace_members where user_id='30000000-0000-4000-8000-000000000083'),false,'Later Auth updates preserve a disabled membership');
select * from finish();
rollback;
