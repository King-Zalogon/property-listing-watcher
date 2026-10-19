-- The private market index per barrio (Issue #234): weekly aggregates the laptop computes from its
-- stored listings (watcher/market/index.py) and pushes here for the viewer's "Mercado" page.
-- kind '' = every home in the barrio; the medians are null under 10 units.
create table if not exists public.market_index (
  week_end        timestamptz not null,
  barrio          text not null,
  kind            text not null default '',
  active          integer not null,
  usd_m2_median   numeric,
  usd_m2_p25      numeric,
  usd_m2_p75      numeric,
  new_units       integer not null default 0,
  removed         integer not null default 0,
  cut_share       numeric,
  dom_median_days numeric,
  synced_at       timestamptz not null default now(),
  primary key (week_end, barrio, kind)
);

alter table public.market_index enable row level security;
revoke all on public.market_index from anon, authenticated;
grant all on public.market_index to service_role;
grant select on public.market_index to authenticated;
drop policy if exists viewer_read on public.market_index;
create policy viewer_read on public.market_index for select to authenticated using (public.is_viewer());
