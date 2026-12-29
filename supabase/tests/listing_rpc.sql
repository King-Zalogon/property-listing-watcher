begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;

select plan(9);

create or replace function pg_temp.add_auth_user(p_id uuid, p_email text)
returns void language sql as $$
  insert into auth.users (
    id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at
  ) values (
    p_id, 'authenticated', 'authenticated', p_email, '', now(), '{}', '{}', now(), now()
  ) on conflict (id) do nothing;
$$;

select pg_temp.add_auth_user('00000000-0000-0000-0000-000000000021', 'owner@example.test');
select pg_temp.add_auth_user('00000000-0000-0000-0000-000000000022', 'member@example.test');
insert into public.viewers(email) values ('owner@example.test'), ('member@example.test');
insert into public.sites(id, name) values (1, 'test agency');
insert into public.listings(id, site_id, publication_id, status, neighborhood, first_seen) values
  (1, 1, 'one', 'active', 'Belgrano', now() - interval '15 minutes'),
  (2, 1, 'two', 'reserved', 'Belgrano', now() - interval '30 minutes'),
  (3, 1, 'three', 'active', 'Palermo', now() - interval '1 day');
insert into public.user_matches(user_id, listing_id, searches) values
  ('00000000-0000-0000-0000-000000000021', 2, '{owner}'),
  ('00000000-0000-0000-0000-000000000022', 1, '{member}'),
  ('00000000-0000-0000-0000-000000000022', 3, '{member}');
insert into public.triage(listing_id, user_id, dismissed_at) values
  (3, '00000000-0000-0000-0000-000000000022', now());
insert into public.price_points(listing_id, at, price, currency) values
  (1, now() - interval '2 days', 100000, 'USD'), (1, now() - interval '1 day', 90000, 'USD'),
  (2, now() - interval '2 days', 100000, 'USD'), (2, now() - interval '1 day', 80000, 'USD');

set local role authenticated;
set local "request.jwt.claims" =
  '{"sub":"00000000-0000-0000-0000-000000000022","role":"authenticated","email":"member@example.test"}';

select results_eq(
  $$select id, total from public.all_listings_page(p_limit => 2, p_offset => 0)$$,
  $$values (1::bigint, 3::bigint), (2::bigint, 3::bigint)$$,
  'the page RPC caps output to the requested size and reports the filtered total');
select is((select sum(n)::bigint from public.listing_facets()), 3::bigint,
  'listing facets count only active and reserved catalog rows');
select is(public.new_matches_since(now() - interval '1 hour'), 1,
  'the new-match badge excludes dismissed matches and counts only my new open matches');
select results_eq($$select listing_id from public.my_price_drops()$$,
  $$values (1::bigint)$$, 'the price-drop RPC is restricted to my matches');
select is((select count(*)::integer from public.user_matches), 2,
  'the member sees their own match membership only');
select results_eq($$select is_match from public.all_listings_page(p_limit => 10)$$,
  $$values (true), (false), (true)$$, 'page match markers reflect this user only');
select is(has_function_privilege('anon', 'public.all_listings_page(text,boolean,bigint,text,text,text,integer,integer,jsonb)', 'execute'),
  false, 'anonymous callers cannot invoke the paged listing RPC');
select is(has_function_privilege('anon', 'public.new_matches_since(timestamp with time zone)', 'execute'),
  false, 'anonymous callers cannot invoke the new-match RPC');
select is(has_function_privilege('authenticated', 'public.email_for_user_id(uuid)', 'execute'),
  false, 'members cannot look up another account email');

select * from finish();
rollback;
