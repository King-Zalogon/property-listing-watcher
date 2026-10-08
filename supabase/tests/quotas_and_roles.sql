begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;

select plan(19);

create or replace function pg_temp.add_auth_user(p_id uuid, p_email text)
returns void language sql as $$
  insert into auth.users (
    id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at
  ) values (
    p_id, 'authenticated', 'authenticated', p_email, '', now(), '{}', '{}', now(), now()
  ) on conflict (id) do nothing;
$$;

select pg_temp.add_auth_user('00000000-0000-0000-0000-000000000011', 'owner@example.test');
select pg_temp.add_auth_user('00000000-0000-0000-0000-000000000012', 'member@example.test');
insert into public.viewers(email) values ('owner@example.test'), ('member@example.test');
insert into public.sync_meta(key, value) values ('owner_id', '00000000-0000-0000-0000-000000000011');
insert into public.site_requests(url, status) values ('https://review.example.test/', 'needs_review');

set local role authenticated;
set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000012","role":"authenticated","email":"member@example.test"}';

insert into public.search_criteria(name)
select 'member search ' || n from generate_series(1, 10) n;
select is((select count(*)::integer from public.search_criteria), 10,
  'a member may create ten active searches');
select throws_ok($$insert into public.search_criteria(name) values ('eleventh search')$$,
  '23514', 'the database rejects an eleventh active search');
update public.search_criteria set deleted = true where id = (select min(id) from public.search_criteria);
insert into public.search_criteria(name) values ('replacement search');
select is((select count(*)::integer from public.search_criteria where not deleted), 10,
  'deleting a search frees one quota slot');

select throws_ok($$insert into public.site_requests(url, requested_by)
  values ('https://one.example.test', '00000000-0000-0000-0000-000000000012')$$,
  '42501', 'a non-admin cannot forge the requested_by column');
insert into public.site_requests(url) values ('https://www.duplicates.example.test/');
select is(public.url_key('https://www.Duplicates.example.test/'), 'duplicates.example.test',
  'the URL key canonicalizes scheme-independent host case, www, and trailing slash');
select throws_ok($$insert into public.site_requests(url) values ('http://duplicates.example.test')$$,
  '23505', 'an equivalent open URL cannot be requested twice');
insert into public.site_requests(url, note) values
  ('https://request-1.example.test', ''), ('https://request-2.example.test', ''),
  ('https://request-3.example.test', ''), ('https://request-4.example.test', '');
select is((select count(*)::integer from public.site_requests where status in ('pending', 'processing')), 5,
  'a member may have five open requests');
select throws_ok($$insert into public.site_requests(url) values ('https://request-6.example.test')$$,
  '23514', 'the database rejects a sixth open request');
select throws_ok($$insert into public.site_requests(url) values ('https://user:pass@example.test/')$$,
  '23514', 'the database rejects URLs containing embedded credentials');
select throws_ok($$insert into public.site_requests(url) values ('javascript:alert(1)')$$,
  '23514', 'the database rejects non-HTTP request URLs');

reset role;
update public.site_requests set status = 'onboarded'
where requested_by = '00000000-0000-0000-0000-000000000012' and status = 'pending';
set local "request.jwt.claims" = '{"role":"service_role"}';
insert into public.site_requests(url, status, requested_by, requested_at)
select 'https://daily-' || n || '.example.test', 'onboarded',
       '00000000-0000-0000-0000-000000000012', now() - interval '1 hour'
  from generate_series(1, 20) n;
set local role authenticated;
set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000012","role":"authenticated","email":"member@example.test"}';
select throws_ok($$insert into public.site_requests(url) values ('https://daily-limit.example.test')$$,
  '23514', 'the database enforces the per-person daily site-request limit');
select throws_ok($$insert into public.run_requests(status) values ('pending')$$,
  '42501', 'a regular member cannot request a shared crawler run');

update public.site_requests set decision = 'approve' where url = 'https://review.example.test/';
select is((select decision from public.site_requests where url = 'https://review.example.test/'), null::text,
  'a member cannot decide a site request awaiting review');

set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000011","role":"authenticated","email":"owner@example.test"}';
select is((select public.is_admin()), true, 'the configured laptop owner is an administrator');
insert into public.site_requests(url) values ('https://admin-exempt.example.test');
select is((select count(*)::integer from public.site_requests
  where requested_by = '00000000-0000-0000-0000-000000000011' and status = 'pending'), 1,
  'administrators are exempt from member site-request quotas');
update public.site_requests set decision = 'approve' where url = 'https://review.example.test/';
select is((select decision from public.site_requests where url = 'https://review.example.test/'), 'approve'::text,
  'an administrator may decide a site request');
insert into public.run_requests(status) values ('pending');
select is((select count(*)::integer from public.run_requests where status = 'pending'), 1,
  'an administrator may request a run');
set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000012","role":"authenticated","email":"member@example.test"}';
delete from public.run_requests where status = 'pending';
select is((select count(*)::integer from public.run_requests where status = 'pending'), 1,
  'a regular member cannot cancel an administrator run request');
set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000011","role":"authenticated","email":"owner@example.test"}';
reset role;
update public.run_requests set status = 'done', finished_at = now();
set local role authenticated;
select throws_ok($$insert into public.run_requests(status) values ('pending')$$,
  '23514', 'the database enforces the five-minute run cooldown');

select * from finish();
rollback;
