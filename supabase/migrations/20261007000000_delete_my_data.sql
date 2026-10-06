-- Privacy (Issue #166, docs/MULTI_USER.md).
--
-- "Delete my data": a member removes everything Property Watcher keeps about them, without touching anyone
-- else's rows: their triage (seen / dismissed / notes), their searches, their per-person state and their
-- matches. Site requests they made are shared work (the site may already be onboarded), so they are kept but
-- detached (requested_by = null), the same as when an account is removed (on delete set null).
--
-- The owner's searches and triage are a mirror of the laptop: deleting them here would only be pushed back at
-- the next sync, so the owner is refused with a message saying so. Strangers and anonymous callers are refused.
-- The account itself belongs to Zalonline / Supabase Auth; removing it there cascades to the same rows.
create or replace function public.delete_my_data() returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare
  me uuid := auth.uid();
  n_triage integer;
  n_searches integer;
  n_state integer;
  n_matches integer;
  n_requests integer;
begin
  if me is null or not public.is_viewer() then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  if public.is_pw_owner() then
    raise exception 'the owner''s searches and notes live on the laptop; delete them there'
      using errcode = '42501';
  end if;
  delete from public.triage where user_id = me;
  get diagnostics n_triage = row_count;
  delete from public.search_criteria where user_id = me;
  get diagnostics n_searches = row_count;
  delete from public.user_matches where user_id = me;
  get diagnostics n_matches = row_count;
  delete from public.user_state where user_id = me;
  get diagnostics n_state = row_count;
  update public.site_requests set requested_by = null where requested_by = me;
  get diagnostics n_requests = row_count;
  return jsonb_build_object('triage', n_triage, 'searches', n_searches, 'matches', n_matches,
                            'state', n_state, 'requests_detached', n_requests);
end;
$$;
revoke all on function public.delete_my_data() from public, anon;
grant execute on function public.delete_my_data() to authenticated;

-- Free-tier check for `manage.py cloud_check` (the laptop, service_role only): the database size and the
-- largest tables, so the owner sees the 500 MB limit coming. No row contents, sizes only.
create or replace function public.cloud_usage() returns jsonb
language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'database_bytes', pg_catalog.pg_database_size(pg_catalog.current_database()),
    'tables', coalesce((
      select jsonb_agg(jsonb_build_object('table', t.relname, 'bytes', t.bytes, 'rows', t.rows)
                       order by t.bytes desc)
        from (select c.relname::text as relname, pg_catalog.pg_total_relation_size(c.oid) as bytes,
                     greatest(c.reltuples, 0)::bigint as rows
                from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid = c.relnamespace
               where n.nspname = 'public' and c.relkind = 'r'
               order by pg_catalog.pg_total_relation_size(c.oid) desc limit 8) t), '[]'::jsonb))
$$;
revoke all on function public.cloud_usage() from public, anon, authenticated;
grant execute on function public.cloud_usage() to service_role;
