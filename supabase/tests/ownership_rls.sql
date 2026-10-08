begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;

select plan(13);

create or replace function pg_temp.add_auth_user(p_id uuid, p_email text)
returns void language sql as $$
  insert into auth.users (
    id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at
  ) values (
    p_id, 'authenticated', 'authenticated', p_email, '', now(), '{}', '{}', now(), now()
  ) on conflict (id) do nothing;
$$;

select pg_temp.add_auth_user('00000000-0000-0000-0000-000000000001', 'owner@example.test');
select pg_temp.add_auth_user('00000000-0000-0000-0000-000000000002', 'member@example.test');
insert into public.viewers(email) values ('owner@example.test'), ('member@example.test');
insert into public.sync_meta(key, value) values ('owner_id', '00000000-0000-0000-0000-000000000001');
insert into public.sites(id, name) values (1, 'test site');
insert into public.listings(id, site_id, publication_id) values (1, 1, 'one');
insert into public.triage(listing_id, user_id, note) values
  (1, '00000000-0000-0000-0000-000000000001', 'owner note'),
  (1, '00000000-0000-0000-0000-000000000002', 'member note');
insert into public.search_criteria(id, user_id, name) values
  (-1, '00000000-0000-0000-0000-000000000001', 'owner search'),
  (-2, '00000000-0000-0000-0000-000000000002', 'member search');
insert into public.user_state(user_id, prefs) values
  ('00000000-0000-0000-0000-000000000001', '{"digest":false}'),
  ('00000000-0000-0000-0000-000000000002', '{"digest":true}');
insert into public.user_matches(user_id, listing_id, searches) values
  ('00000000-0000-0000-0000-000000000001', 1, '{owner}'),
  ('00000000-0000-0000-0000-000000000002', 1, '{member}');

set local role authenticated;
set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000002","role":"authenticated","email":"member@example.test"}';

select results_eq($$select note from public.triage$$, $$values ('member note'::text)$$,
  'a member reads their own triage only');
select results_eq($$select name from public.search_criteria$$, $$values ('member search'::text)$$,
  'a member reads their own searches only');
select results_eq($$select prefs->>'digest' from public.user_state$$, $$values ('true'::text)$$,
  'a member reads their own preferences only');
update public.user_state set prefs = '{"digest":false}' where user_id = auth.uid();
select is((select prefs->>'digest' from public.user_state), 'false'::text,
  'a member can change their own digest preference');
select results_eq($$select searches from public.user_matches$$, $$values (array['member']::text[])$$,
  'a member reads only their computed matches');
select is((select count(*)::integer from public.listings), 1,
  'the shared listing catalog remains visible to viewers');
select is(has_column_privilege('authenticated', 'public.triage', 'user_id', 'insert'), false,
  'a web user cannot choose the triage owner');
select is(has_column_privilege('authenticated', 'public.search_criteria', 'user_id', 'insert'), false,
  'a web user cannot choose the search owner');
select is(has_column_privilege('authenticated', 'public.user_state', 'digest_sent_at', 'update'), false,
  'a web user cannot forge the laptop-only digest send timestamp');
select is(has_table_privilege('authenticated', 'public.user_matches', 'insert'), false,
  'a web user cannot write computed matches');

set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000003","role":"authenticated","email":"stranger@example.test"}';
select is((select count(*)::integer from public.listings), 0,
  'a signed-in non-viewer cannot read the shared catalog');
select is((select public.is_admin()), false,
  'a signed-in non-viewer is not an administrator');
select is(has_function_privilege('anon', 'public.delete_my_data()', 'execute'), false,
  'anonymous users cannot invoke account deletion');

select * from finish();
rollback;
