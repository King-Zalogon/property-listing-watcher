begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;

select plan(17);

select ok(not exists (
  select 1
   from pg_catalog.pg_class c
   join pg_catalog.pg_namespace n on n.oid = c.relnamespace
   where n.nspname = 'public' and c.relkind in ('r', 'p') and not c.relrowsecurity
     and not exists (
       select 1 from pg_catalog.pg_depend d
        where d.classid = 'pg_catalog.pg_class'::regclass and d.objid = c.oid and d.deptype = 'e'
     )
), 'every public table has row-level security enabled');

select is_empty($$
  select table_name || ':' || privilege_type
    from information_schema.role_table_grants
   where table_schema = 'public' and grantee = 'anon'
   order by table_name, privilege_type
$$, 'anon has no direct table privileges in the exposed public schema');

select ok(not exists (
  select 1 from pg_catalog.pg_policies p
   where p.schemaname = 'public'
     and p.tablename in ('triage', 'search_criteria', 'user_state', 'user_matches')
     and ((p.cmd in ('SELECT', 'UPDATE', 'DELETE', 'ALL')
           and coalesce(p.qual, '') not like '%auth.uid()%')
       or (p.cmd in ('INSERT', 'ALL')
           and coalesce(p.with_check, p.qual, '') not like '%auth.uid()%'))
), 'every personal-data policy is scoped to auth.uid()');

select is_empty($$
  select table_name || ':' || privilege_type
    from information_schema.role_table_grants
   where table_schema = 'public' and grantee = 'authenticated'
     and privilege_type in ('TRUNCATE', 'TRIGGER', 'REFERENCES')
   order by table_name, privilege_type
$$, 'authenticated users cannot truncate tables or create triggers or references');

select ok(not exists (
  select 1 from pg_catalog.pg_proc p
  join pg_catalog.pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'public' and p.prosecdef
    and not exists (select 1 from unnest(coalesce(p.proconfig, '{}')) c where c like 'search_path=%')
), 'every public SECURITY DEFINER function pins its search_path');

select ok(
  not has_table_privilege('anon', 'public.crawler_state_meta', 'select')
  and not has_table_privilege('authenticated', 'public.crawler_state_meta', 'select')
  and not has_table_privilege('anon', 'public.crawler_state_snapshots', 'select')
  and not has_table_privilege('authenticated', 'public.crawler_state_snapshots', 'select')
  and not has_table_privilege('anon', 'public.crawler_state_chunks', 'select')
  and not has_table_privilege('authenticated', 'public.crawler_state_chunks', 'select'),
  'anonymous and authenticated users cannot read private crawler state');
select ok(
  has_table_privilege('service_role', 'public.crawler_state_meta', 'select')
  and has_table_privilege('service_role', 'public.crawler_state_snapshots', 'select')
  and has_table_privilege('service_role', 'public.crawler_state_chunks', 'select'),
  'the laptop service role can read crawler state');

select ok(
  not has_function_privilege('anon', 'public.claim_crawler_state_lease(uuid,integer)', 'execute')
  and not has_function_privilege('authenticated', 'public.claim_crawler_state_lease(uuid,integer)', 'execute')
  and not has_function_privilege('anon', 'public.renew_crawler_state_lease(uuid,integer)', 'execute')
  and not has_function_privilege('authenticated', 'public.renew_crawler_state_lease(uuid,integer)', 'execute')
  and not has_function_privilege('anon', 'public.release_crawler_state_lease(uuid)', 'execute')
  and not has_function_privilege('authenticated', 'public.release_crawler_state_lease(uuid)', 'execute')
  and not has_function_privilege('anon', 'public.publish_crawler_state_snapshot(uuid,uuid,uuid,text,bigint,integer)', 'execute')
  and not has_function_privilege('authenticated', 'public.publish_crawler_state_snapshot(uuid,uuid,uuid,text,bigint,integer)', 'execute'),
  'only the laptop service role can invoke crawler-state functions');
select ok(
  has_function_privilege('service_role', 'public.claim_crawler_state_lease(uuid,integer)', 'execute')
  and has_function_privilege('service_role', 'public.renew_crawler_state_lease(uuid,integer)', 'execute')
  and has_function_privilege('service_role', 'public.release_crawler_state_lease(uuid)', 'execute')
  and has_function_privilege('service_role', 'public.publish_crawler_state_snapshot(uuid,uuid,uuid,text,bigint,integer)', 'execute'),
  'the laptop service role can invoke all crawler-state functions');

select ok(not has_function_privilege('anon', 'public.user_id_for_email(text)', 'execute'),
  'anon cannot resolve account IDs by email');
select ok(not has_function_privilege('authenticated', 'public.user_id_for_email(text)', 'execute'),
  'members cannot resolve account IDs by email');
select ok(has_function_privilege('service_role', 'public.user_id_for_email(text)', 'execute'),
  'the laptop service role can resolve account IDs by email');
select ok(not has_function_privilege('authenticated', 'public.email_for_user_id(uuid)', 'execute'),
  'members cannot resolve account emails');
select ok(not has_function_privilege('anon', 'public.email_for_user_id(uuid)', 'execute'),
  'anonymous callers cannot resolve account emails');
select ok(has_function_privilege('service_role', 'public.email_for_user_id(uuid)', 'execute'),
  'the laptop service role can resolve account emails for digests');
select ok(not has_function_privilege('authenticated', 'public.cloud_usage()', 'execute'),
  'members cannot query private database usage details');
select ok(not has_function_privilege('anon', 'public.cloud_usage()', 'execute'),
  'anonymous callers cannot query private database usage details');

select * from finish();
rollback;
