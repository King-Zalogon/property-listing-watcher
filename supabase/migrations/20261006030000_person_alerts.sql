-- Alerts per person (Issue #164, docs/MULTI_USER.md).
--
-- In the page: a count of what is new since the previous visit, on the Matches tab. By e-mail, opt-in: one
-- digest per run with counts only (never listing details). The person's choices live in user_state.prefs (their
-- own row); the laptop remembers when it last sent (digest_sent_at, never writable from the web).

alter table public.user_state add column digest_sent_at timestamptz;

-- How many of MY open matches appeared after ``p_since`` (and are not dismissed): the badge on the Matches tab.
-- Runs as the caller, so RLS limits user_matches and triage to their own rows.
create or replace function public.new_matches_since(p_since timestamptz) returns integer
language sql stable security invoker set search_path = '' as $$
  select count(*)::integer
    from public.user_matches m
    join public.listings l on l.id = m.listing_id
    left join public.triage t on t.listing_id = l.id and t.user_id = auth.uid()
   where m.user_id = auth.uid() and p_since is not null and l.first_seen > p_since
     and l.status in ('active', 'reserved') and t.dismissed_at is null
$$;
revoke all on function public.new_matches_since(timestamptz) from public, anon;
grant execute on function public.new_matches_since(timestamptz) to authenticated;

-- The e-mail of an account, for the digest. The laptop (service_role) only: no member can read another's.
create or replace function public.email_for_user_id(p_user uuid) returns text
language sql stable security definer set search_path = '' as $$
  select u.email from auth.users u where u.id = p_user
$$;
revoke all on function public.email_for_user_id(uuid) from public, anon, authenticated;
grant execute on function public.email_for_user_id(uuid) to service_role;
