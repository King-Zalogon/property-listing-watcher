-- Per-user data ownership (Issue #156, epic #153; design in docs/MULTI_USER.md).
--
-- Until now the filters (search_criteria) and the seen/dismissed/note flags (triage) were shared by
-- every viewer. They now belong to a person (auth.uid()): a user reads and edits only their own rows,
-- while the catalog (sites, listings, price points, runs) stays shared. Existing rows go to the owner.
--
-- The laptop uses the service_role key (bypasses RLS) and writes rows for the owner explicitly.

-- Resolve an e-mail to its auth user id (the laptop calls this with PW_OWNER_EMAIL). service_role only.
create or replace function public.user_id_for_email(p_email text) returns uuid
  language sql stable security definer set search_path = '' as $$
    select u.id from auth.users u where lower(u.email) = lower(p_email) limit 1
$$;
revoke all on function public.user_id_for_email(text) from public, anon, authenticated;
grant execute on function public.user_id_for_email(text) to service_role;

alter table public.search_criteria add column user_id uuid;
alter table public.triage          add column user_id uuid;
alter table public.site_requests   add column requested_by uuid;

-- Backfill: the portal owner when Zalonline's tables exist, else the earliest viewer that has an account.
do $$
declare
  owner_id uuid;
begin
  if to_regclass('public.portal_profiles') is not null then
    execute 'select user_id from public.portal_profiles where role = ''owner'' order by user_id limit 1'
      into owner_id;
  end if;
  if owner_id is null then
    select u.id into owner_id
      from public.viewers v join auth.users u on lower(u.email) = lower(v.email)
      order by u.created_at, u.id limit 1;
  end if;

  update public.search_criteria set user_id = owner_id where user_id is null and owner_id is not null;
  update public.triage          set user_id = owner_id where user_id is null and owner_id is not null;
  update public.site_requests   set requested_by = owner_id
    where requested_by is null and source = 'web' and owner_id is not null;

  if exists (select 1 from public.search_criteria where user_id is null)
     or exists (select 1 from public.triage where user_id is null) then
    raise exception
      'per-user ownership: rows exist but no owner account was found (portal owner, or a viewer with an account). '
      'Create the owner account, add it to viewers, and apply this migration again.';
  end if;
end;
$$;

alter table public.search_criteria alter column user_id set not null;
alter table public.search_criteria alter column user_id set default auth.uid();
alter table public.triage          alter column user_id set not null;
alter table public.triage          alter column user_id set default auth.uid();
alter table public.site_requests   alter column requested_by set default auth.uid();

-- One triage row per person and listing.
alter table public.triage drop constraint triage_pkey;
alter table public.triage add primary key (listing_id, user_id);

-- Removing a person (in Zalonline / Supabase Auth) removes their data.
do $$
begin
  if to_regclass('auth.users') is not null then
    alter table public.search_criteria add constraint search_criteria_user_fk
      foreign key (user_id) references auth.users (id) on delete cascade;
    alter table public.triage add constraint triage_user_fk
      foreign key (user_id) references auth.users (id) on delete cascade;
    alter table public.site_requests add constraint site_requests_requester_fk
      foreign key (requested_by) references auth.users (id) on delete set null;
  end if;
end;
$$;

create index search_criteria_user_idx on public.search_criteria (user_id);
create index triage_user_idx on public.triage (user_id);

-- Per-person state: last visit and preferences (alerts, language...). Written by the viewer.
create table public.user_state (
  user_id       uuid primary key default auth.uid(),
  last_visit_at timestamptz,
  prefs         jsonb not null default '{}' check (pg_column_size(prefs) <= 4096),
  updated_at    timestamptz not null default now()
);
create trigger user_state_touch before insert or update on public.user_state
  for each row execute function public.touch_updated_at();

do $$
begin
  if to_regclass('auth.users') is not null then
    alter table public.user_state add constraint user_state_user_fk
      foreign key (user_id) references auth.users (id) on delete cascade;
  end if;
end;
$$;

-- ---------------------------------------------------------------- security
alter table public.user_state enable row level security;
revoke all on public.user_state from anon, authenticated;
grant all on public.user_state to service_role;
grant select on public.user_state to authenticated;
grant insert (last_visit_at, prefs) on public.user_state to authenticated;
grant update (last_visit_at, prefs) on public.user_state to authenticated;

create policy own_read on public.user_state for select to authenticated
  using (public.is_viewer() and user_id = auth.uid());
create policy own_insert on public.user_state for insert to authenticated
  with check (public.is_viewer() and user_id = auth.uid());
create policy own_update on public.user_state for update to authenticated
  using (public.is_viewer() and user_id = auth.uid())
  with check (public.is_viewer() and user_id = auth.uid());

-- triage: own rows only; the owner column can be neither chosen nor changed from the web.
drop policy viewer_read on public.triage;
drop policy viewer_insert on public.triage;
drop policy viewer_update on public.triage;
revoke insert, update on public.triage from authenticated;
grant insert (listing_id, seen, dismissed_at, note) on public.triage to authenticated;
grant update (listing_id, seen, dismissed_at, note) on public.triage to authenticated;

create policy own_read on public.triage for select to authenticated
  using (public.is_viewer() and user_id = auth.uid());
create policy own_insert on public.triage for insert to authenticated
  with check (public.is_viewer() and user_id = auth.uid());
create policy own_update on public.triage for update to authenticated
  using (public.is_viewer() and user_id = auth.uid())
  with check (public.is_viewer() and user_id = auth.uid());

-- search_criteria: same. (user_id was never in the viewer's column grants, so it cannot be forged.)
drop policy viewer_read on public.search_criteria;
drop policy viewer_create on public.search_criteria;
drop policy viewer_edit on public.search_criteria;

create policy own_read on public.search_criteria for select to authenticated
  using (public.is_viewer() and user_id = auth.uid());
create policy own_create on public.search_criteria for insert to authenticated
  with check (public.is_viewer() and id < 0 and user_id = auth.uid());
create policy own_edit on public.search_criteria for update to authenticated
  using (public.is_viewer() and user_id = auth.uid())
  with check (public.is_viewer() and user_id = auth.uid());
