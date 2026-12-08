begin;
create extension if not exists pgtap with schema extensions;
-- Test-only access to pgTAP; rolled back with the synthetic fixtures below.
grant usage on schema extensions to ff_api;
set search_path = public, extensions;
select no_plan();

-- These are disposable Auth records inside this rolled-back transaction.
insert into auth.users (id, email) values
 ('00000000-0000-4000-8000-000000000001', 'admin-a@example.invalid'),
 ('00000000-0000-4000-8000-000000000002', 'manager-a@example.invalid'),
 ('00000000-0000-4000-8000-000000000003', 'manager-b@example.invalid'),
 ('00000000-0000-4000-8000-000000000004', 'hr-a@example.invalid');
insert into ff.profiles (user_id, display_name) select id, email from auth.users where email like '%@example.invalid' on conflict do nothing;
insert into ff.workspaces (id, name) values
 ('10000000-0000-4000-8000-000000000001', 'Synthetic workspace A'),
 ('10000000-0000-4000-8000-000000000002', 'Synthetic workspace B');
insert into ff.workspace_members (workspace_id, user_id, role) values
 ('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000001','admin'),
 ('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','manager'),
 ('10000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000003','manager'),
 ('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000004','hr');
insert into ff.team_assignments (workspace_id,user_id,team_id) values
 ('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002',4),
 ('10000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000003',4);
insert into ff.plans (workspace_id,id,created_by,team_id,status,payload) values
 ('10000000-0000-4000-8000-000000000001','plan-a','00000000-0000-4000-8000-000000000002',4,'approved','{"focus":"A only"}'),
 ('10000000-0000-4000-8000-000000000002','plan-b','00000000-0000-4000-8000-000000000003',4,'approved','{"focus":"B only"}');
insert into ff.drafts (workspace_id,user_id,team_id,payload) values
 ('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002',4,'{"focus":"Private draft"}');
insert into ff.workspace_settings (workspace_id,costs) values
 ('10000000-0000-4000-8000-000000000001','{"late_dose":40}'),
 ('10000000-0000-4000-8000-000000000002','{"late_dose":80}');
insert into ff.investigations(workspace_id,id,created_by,question,status,data_revision,result) values
 ('10000000-0000-4000-8000-000000000001','inv-a','00000000-0000-4000-8000-000000000002','A question','completed',1,'{"answer":"A"}'),
 ('10000000-0000-4000-8000-000000000002','inv-b','00000000-0000-4000-8000-000000000003','B question','completed',1,'{"answer":"B"}');
insert into ff.workspace_files(workspace_id,id,uploaded_by,kind,filename,content) values
 ('10000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000001','operating_counts','a.csv',convert_to('A only','UTF8')),
 ('10000000-0000-4000-8000-000000000002','20000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000003','operating_counts','b.csv',convert_to('B only','UTF8'));
insert into ff.review_snapshots(workspace_id,plan_id,data_revision,as_of,result) values
 ('10000000-0000-4000-8000-000000000001','plan-a',1,'2026-11-30','{"result":"A"}'),
 ('10000000-0000-4000-8000-000000000002','plan-b',1,'2026-11-30','{"result":"B"}');
insert into ff.feedback(workspace_id,user_id,target_kind,target_id,payload) values
 ('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','plan','plan-a','{"useful":true}'),
 ('10000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000003','plan','plan-b','{"useful":false}');

-- Browser credentials cannot bypass Python validation through Data API/SQL.
set local role authenticated;
select throws_ok('select * from ff.plans','42501',null,'Browser role cannot read private business tables');
select throws_ok('insert into ff.plans default values','42501',null,'Browser role cannot insert business records');
select throws_ok('select * from ff.my_memberships()','42501',null,'Browser role cannot invoke backend-only functions');
reset role;
set local role anon;
select throws_ok('select * from ff.workspace_members','42501',null,'Anonymous role cannot read memberships');
reset role;

-- The trusted backend sets verified transaction-local context, never browser claims.
set local role ff_api;
select set_config('ff.user_id','00000000-0000-4000-8000-000000000002',true);
select set_config('ff.workspace_id','10000000-0000-4000-8000-000000000001',true);
select results_eq('select id from ff.plans order by id',array['plan-a'],'Manager sees only workspace A plans');
select is((select count(*)::int from ff.workspaces),1,'Only selected authorized workspace is visible');
select is((select count(*)::int from ff.drafts),1,'Author can read own draft');
select is((select count(*)::int from ff.profiles),1,'Only own account profile is readable');
select results_eq('select id from ff.investigations',array['inv-a'],'Investigations stay in their workspace and author context');
select results_eq('select filename from ff.workspace_files',array['a.csv'],'Uploaded data stays in its workspace');
select results_eq('select plan_id from ff.review_snapshots',array['plan-a'],'Review history stays in its workspace');
select is((select count(*)::int from ff.feedback),1,'Feedback is limited to own workspace and author');
select throws_ok($$insert into ff.workspace_files(workspace_id,uploaded_by,kind,filename,content) values('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','operating_counts','forged.csv',convert_to('forged','UTF8'))$$,'42501',null,'Manager cannot upload operating data');
select throws_ok($$insert into ff.feedback(workspace_id,user_id,target_kind,target_id,payload) values('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000001','plan','plan-a','{}')$$,'42501',null,'Feedback author cannot be forged');
select throws_ok($$insert into ff.investigations(workspace_id,id,created_by,question,status,data_revision) values('10000000-0000-4000-8000-000000000002','forged-inv','00000000-0000-4000-8000-000000000002','Foreign','running',1)$$,'42501',null,'Investigation cannot be inserted into a foreign workspace');
select lives_ok($$update ff.plans set payload='{"focus":"Edited A"}' where id='plan-a'$$,'Manager updates assigned-team plan');
select is((select actor_id::text from ff.plan_events where plan_id='plan-a'),'00000000-0000-4000-8000-000000000002','Audit actor comes from verified context');
select throws_ok($$update ff.plans set created_by='00000000-0000-4000-8000-000000000001' where id='plan-a'$$,'42501',null,'Plan creator cannot be changed after creation');
select is((select count(*)::int from ff.plans where id='plan-b'),0,'Guessed foreign plan ID returns no data');
with changed as (update ff.plans set payload='{}' where id='plan-b' returning id) select is((select count(*)::int from changed),0,'Foreign plan cannot be updated');
select throws_ok($$insert into ff.plans(workspace_id,id,created_by,team_id,status,payload) values('10000000-0000-4000-8000-000000000002','forged','00000000-0000-4000-8000-000000000002',4,'approved','{}')$$,'42501',null,'Forged workspace insert rejected');
select throws_ok($$insert into ff.plans(workspace_id,id,created_by,team_id,status,payload) values('10000000-0000-4000-8000-000000000001','unassigned','00000000-0000-4000-8000-000000000002',5,'approved','{}')$$,'42501',null,'Manager cannot create a plan for an unassigned team');
select throws_ok($$insert into ff.plans(workspace_id,id,created_by,team_id,status,payload) values('10000000-0000-4000-8000-000000000001','forged-author','00000000-0000-4000-8000-000000000001',4,'approved','{}')$$,'42501',null,'Caller cannot forge a creator');
with changed as (update ff.workspace_members set role='admin' where user_id='00000000-0000-4000-8000-000000000002' returning user_id) select is((select count(*)::int from changed),0,'Manager cannot self-promote');
with changed as (update ff.workspace_settings set costs='{}' returning workspace_id) select is((select count(*)::int from changed),0,'Manager cannot edit costs');
select throws_ok($$insert into ff.team_assignments(workspace_id,user_id,team_id) values('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002',5)$$,'42501',null,'Manager cannot expand assignments');
select throws_ok('delete from ff.plan_events','42501',null,'Backend cannot delete audit history');
select throws_ok('update ff.plan_events set event_type = ''forged''','42501',null,'Backend cannot rewrite audit history');

select set_config('ff.workspace_id','10000000-0000-4000-8000-000000000002',true);
select is((select count(*)::int from ff.plans),0,'Changing workspace selector cannot grant membership');
select is((select count(*)::int from ff.workspace_files),0,'Forged workspace selector cannot expose files');
select is((select count(*)::int from ff.investigations),0,'Forged workspace selector cannot expose investigations');
select is((select count(*)::int from ff.review_snapshots),0,'Forged workspace selector cannot expose review history');
select set_config('ff.user_id','',true);
select is((select count(*)::int from ff.plans),0,'No verified actor fails closed');

select set_config('ff.user_id','00000000-0000-4000-8000-000000000003',true);
select results_eq('select id from ff.plans order by id',array['plan-b'],'Second account sees only workspace B');
select is((select costs->>'late_dose' from ff.workspace_settings),'80','Second workspace retains its own cost setting');

select set_config('ff.user_id','00000000-0000-4000-8000-000000000004',true);
select set_config('ff.workspace_id','10000000-0000-4000-8000-000000000001',true);
select is((select count(*)::int from ff.plans),1,'HR may read approved workspace plans');
with changed as (update ff.plans set payload='{}' returning id) select is((select count(*)::int from changed),0,'HR cannot change manager plans');
select is((select count(*)::int from ff.drafts),0,'HR cannot read another user private draft');
select is((select count(*)::int from ff.investigations),0,'HR cannot read another user private investigation');

select set_config('ff.user_id','00000000-0000-4000-8000-000000000001',true);
select lives_ok($$update ff.workspace_settings set costs='{"late_dose":45}'$$,'Admin can update workspace settings');
select is((select count(*)::int from ff.drafts),0,'Admin cannot read another user private draft');
select is((select count(*)::int from ff.investigations),0,'Admin cannot read another user private investigation');
select throws_ok($$update ff.workspace_settings set active_file_id='20000000-0000-4000-8000-000000000002'$$,'23503',null,'Cannot activate another workspace uploaded file');
select throws_ok($$insert into ff.workspace_files(workspace_id,uploaded_by,kind,filename,content) values('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000001','operating_counts','oversize.csv',convert_to(repeat('a',2097153),'UTF8'))$$,'23514',null,'Uploaded CSV limit is enforced by the database');
select throws_ok($$insert into ff.review_snapshots(workspace_id,plan_id,data_revision,as_of,result) values('10000000-0000-4000-8000-000000000001','plan-b',1,'2026-11-30','{}')$$,'23503',null,'Cross-workspace plan reference rejected');
select lives_ok($$update ff.workspace_members set active=false where user_id='00000000-0000-4000-8000-000000000002'$$,'Admin can revoke membership');
select set_config('ff.user_id','00000000-0000-4000-8000-000000000002',true);
select is((select count(*)::int from ff.plans),0,'Revoked member immediately loses plan access');

reset role;
select ok(not (select rolbypassrls from pg_roles where rolname='ff_api'),'Backend role cannot bypass RLS');
select ok(not (select rolsuper or rolcreaterole or rolcreatedb from pg_roles where rolname='ff_api'),'Backend role cannot administer the database');
select ok(not has_table_privilege(r.role,c.oid,'select,insert,update,delete'),r.role||' has no direct access to '||c.relname)
 from pg_class c join pg_namespace n on n.oid=c.relnamespace
 cross join (values ('anon'),('authenticated')) r(role)
 where n.nspname='ff' and c.relkind='r' order by c.relname,r.role;
select is((select count(*)::integer from ff.profiles where user_id='00000000-0000-4000-8000-000000000002'),1,'Auth user has one profile');
select throws_ok('update ff.plan_events set event_type=event_type','42501',null,'Ledger row is immutable even through the owner');
select * from finish();
rollback;
