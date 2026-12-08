begin;
create extension if not exists pgtap with schema extensions;
grant usage on schema extensions to ff_api;
set search_path = public, extensions;
select no_plan();

insert into auth.users(id,email) values
 ('20000000-0000-4000-8000-000000000001','intake-admin@example.invalid'),
 ('20000000-0000-4000-8000-000000000002','intake-manager@example.invalid');
insert into ff.workspaces(id,name) values
 ('30000000-0000-4000-8000-000000000001','Inbox A'),
 ('30000000-0000-4000-8000-000000000002','Inbox B');
insert into ff.workspace_members(workspace_id,user_id,role) values
 ('30000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000001','admin'),
 ('30000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000002','manager');

insert into auth.users(id,email,invited_at,raw_user_meta_data) values
 ('20000000-0000-4000-8000-000000000005','pending@example.invalid',now(),'{"ff_inviting_workspace":"30000000-0000-4000-8000-000000000001"}'),
 ('20000000-0000-4000-8000-000000000006','elsewhere@example.invalid',now(),'{"ff_inviting_workspace":"30000000-0000-4000-8000-000000000002"}');

set local role anon;
select throws_ok('select * from ff.access_requests','42501',null,'Anonymous browser cannot read inquiries');
reset role;
set local role authenticated;
select throws_ok($$select ff.submit_access_request(gen_random_uuid(),'demo','a@example.invalid','A','B')$$,'42501',null,'Browser roles cannot target arbitrary inboxes');
reset role;
set local role ff_api;
select lives_ok($$select ff.submit_access_request('30000000-0000-4000-8000-000000000001','demo','  TEST@example.invalid ',' First contact ','Company')$$,'Server accepts a public inquiry');
select lives_ok($$select ff.submit_access_request('30000000-0000-4000-8000-000000000001','demo','test@example.invalid','Replacement','Other company')$$,'Duplicate submission gets the same receipt');
select lives_ok($$select ff.submit_access_request('30000000-0000-4000-8000-000000000001','invitation','test@example.invalid','First contact','Company')$$,'Same contact may request an invitation separately');
select ff.submit_access_request('30000000-0000-4000-8000-000000000002','demo','b@example.invalid','B','Company');
select is((select count(*)::int from ff.access_requests),0,'Submission context cannot read requests');
select set_config('ff.user_id','20000000-0000-4000-8000-000000000002',true);
select set_config('ff.workspace_id','30000000-0000-4000-8000-000000000001',true);
select is((select count(*)::int from ff.access_requests),0,'Manager cannot see requests');
select is((select count(*)::int from ff.admin_directory()),0,'Manager cannot see the account directory');
with changed as (update ff.access_requests set reviewed_at=now() returning id)
 select is((select count(*)::int from changed),0,'Manager cannot review a request');
select set_config('ff.user_id','20000000-0000-4000-8000-000000000001',true);
select ok(ff.reserve_new_invitation('pending@example.invalid'),'Admin can resume an interrupted first invitation in own workspace');
select ok(not ff.reserve_new_invitation('elsewhere@example.invalid'),'An interruption in another workspace stays private');
select ok(not ff.reserve_new_invitation('intake-admin@example.invalid'),'An existing member cannot be added as a new invitee');
select is(ff.pending_invitee('20000000-0000-4000-8000-000000000001'),null::text,'Established identities cannot obtain an invitation link');
select is((select count(*)::int from ff.admin_directory()),2,'Administrator sees the two workspace members');
select is((select count(*)::int from ff.access_requests),2,'Admin sees only the two distinct requests in own workspace');
select is((select name from ff.access_requests where kind='demo'),'First contact','Retry preserves first submission');
select lives_ok($$update ff.access_requests set reviewed_at=now() where kind='demo'$$,'Admin can mark their own request reviewed');
select throws_ok($$update ff.access_requests set email='other@example.invalid'$$,'42501',null,'Admin cannot rewrite contact details');
select is((select count(*)::int from ff.access_requests where reviewed_at is not null),1,'Review state persists');
select set_config('ff.workspace_id','30000000-0000-4000-8000-000000000002',true);
select is((select count(*)::int from ff.admin_directory()),0,'Selecting another workspace reveals no members');
select is((select count(*)::int from ff.access_requests),0,'Selecting another inbox does not confer access');
reset role;
select is((select count(*)::int from auth.users where email='test@example.invalid'),0,'Submitting a request creates no account');
select * from finish();
rollback;
