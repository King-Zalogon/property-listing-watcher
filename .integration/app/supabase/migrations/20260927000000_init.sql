-- Property Watcher cloud schema (Supabase Postgres).
--
-- The laptop is the source of truth: it pushes sites / listings / price
-- history / runs with the service_role key (bypasses RLS). The web viewer
-- signs in as an `authenticated` user and may only read, plus write its own
-- triage (seen / dismissed / note) and request new sites to watch.
-- Access is limited to e-mails listed in public.viewers (managed by the
-- laptop's sync from PW_VIEWER_EMAILS), so an open sign-up can't read data.

create table public.viewers (
  email text primary key
);

create or replace function public.is_viewer() returns boolean
  language sql stable security definer set search_path = public as $$
    select exists (
      select 1 from public.viewers v
      where lower(v.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
    )
$$;

create table public.sites (
  id              bigint primary key,           -- local Site.id
  name            text not null,
  base_url        text not null default '',
  platform        text not null default '',
  enabled         boolean not null default true,
  paused          boolean not null default false,
  last_run_at     timestamptz,
  last_success_at timestamptz,
  note            text not null default '',
  synced_at       timestamptz not null default now()
);

create table public.listings (
  id               bigint primary key,          -- local Listing.id
  site_id          bigint not null references public.sites (id) on delete cascade,
  publication_id   text not null,
  canonical_url    text not null default '',
  operation_type   text not null default '',
  property_type    text not null default '',
  neighborhood     text not null default '',
  address_block    text not null default '',
  source_agency    text not null default '',
  status           text not null default 'active',
  first_seen       timestamptz,
  last_seen        timestamptz,
  native_price     numeric,
  native_currency  text not null default '',
  usd_price        numeric,
  converted        boolean not null default false,
  cost_per_m2      numeric,
  m2               numeric,
  surface_kind     text not null default '',
  rooms            integer,
  -- Derived on the laptop at sync time (matching runs there).
  is_match         boolean not null default false,
  searches         text[] not null default '{}',
  is_new           boolean not null default false,
  price_change_pct double precision,
  vs_area_pct      double precision,
  area_median      numeric,
  area_count       integer,
  synced_at        timestamptz not null default now()
);
create index listings_match_idx on public.listings (is_match, status);

-- Price change points only (not every observation).
create table public.price_points (
  listing_id bigint not null references public.listings (id) on delete cascade,
  at         timestamptz not null,
  price      numeric not null,
  currency   text not null default '',
  primary key (listing_id, at)
);

-- The user's triage, editable from the web and from the laptop; the most
-- recent updated_at wins when the laptop syncs.
create table public.triage (
  listing_id   bigint primary key references public.listings (id) on delete cascade,
  seen         boolean not null default false,
  dismissed_at timestamptz,
  note         text not null default '' check (length(note) <= 2000),
  updated_at   timestamptz not null default now()
);

create table public.runs (
  id          bigint primary key,               -- local WatchRun.id
  started_at  timestamptz not null,
  finished_at timestamptz,
  trigger     text not null default '',
  status      text not null default '',
  summary     text not null default '',
  sites       jsonb not null default '[]'
);

-- "Please watch this agency": created from the web, processed by the laptop.
create table public.site_requests (
  id           bigint generated always as identity primary key,
  url          text not null check (url ~* '^https?://[^ ]+$' and length(url) <= 500),
  note         text not null default '' check (length(note) <= 500),
  status       text not null default 'pending'
               check (status in ('pending', 'processing', 'onboarded', 'needs_review', 'error')),
  result       text not null default '',
  site_id      bigint,
  requested_at timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);

create table public.sync_meta (
  key        text primary key,
  value      text not null default '',
  updated_at timestamptz not null default now()
);

-- Viewer writes get a server-side timestamp (the laptop sets its own).
create or replace function public.touch_updated_at() returns trigger
  language plpgsql as $$
begin
  if coalesce(auth.jwt() ->> 'role', '') <> 'service_role' then
    new.updated_at := now();
  end if;
  return new;
end $$;

create trigger triage_touch before insert or update on public.triage
  for each row execute function public.touch_updated_at();
create trigger site_requests_touch before insert or update on public.site_requests
  for each row execute function public.touch_updated_at();

-- ---------------------------------------------------------------- security
alter table public.viewers       enable row level security;
alter table public.sites         enable row level security;
alter table public.listings      enable row level security;
alter table public.price_points  enable row level security;
alter table public.triage        enable row level security;
alter table public.runs          enable row level security;
alter table public.site_requests enable row level security;
alter table public.sync_meta     enable row level security;

revoke all on all tables in schema public from anon, authenticated;
grant usage on schema public to anon, authenticated, service_role;
grant all on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role, authenticated;

grant select on public.sites, public.listings, public.price_points, public.runs,
                public.sync_meta, public.triage, public.site_requests to authenticated;
grant insert, update on public.triage to authenticated;
grant insert (url, note) on public.site_requests to authenticated;
grant delete on public.site_requests to authenticated;

create policy viewer_read on public.sites         for select to authenticated using (public.is_viewer());
create policy viewer_read on public.listings      for select to authenticated using (public.is_viewer());
create policy viewer_read on public.price_points  for select to authenticated using (public.is_viewer());
create policy viewer_read on public.runs          for select to authenticated using (public.is_viewer());
create policy viewer_read on public.sync_meta     for select to authenticated using (public.is_viewer());
create policy viewer_read on public.triage        for select to authenticated using (public.is_viewer());
create policy viewer_read on public.site_requests for select to authenticated using (public.is_viewer());

create policy viewer_insert on public.triage for insert to authenticated with check (public.is_viewer());
create policy viewer_update on public.triage for update to authenticated
  using (public.is_viewer()) with check (public.is_viewer());

create policy viewer_request on public.site_requests for insert to authenticated
  with check (public.is_viewer() and status = 'pending');
-- A viewer may withdraw a request the laptop hasn't picked up yet.
create policy viewer_withdraw on public.site_requests for delete to authenticated
  using (public.is_viewer() and status = 'pending');
