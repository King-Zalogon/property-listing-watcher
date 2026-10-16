-- How each agency usually behaves on price (Issue #235): computed on the laptop from the listing event log and
-- pushed here for the viewer's "Negociación" card. Only agencies with at least 10 listings up for two weeks or more;
-- the medians are null under 5 cut listings.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '60s';

create table if not exists public.agency_behavior (
  agency                 text primary key,
  listings               bigint not null,
  cut_share              numeric not null,
  first_cut_days_median  numeric,
  total_move_pct_median  numeric,
  synced_at              timestamptz not null default now()
);

alter table public.agency_behavior enable row level security;
revoke all on public.agency_behavior from anon, authenticated;
grant all on public.agency_behavior to service_role;
grant select on public.agency_behavior to authenticated;
drop policy if exists viewer_read on public.agency_behavior;
create policy viewer_read on public.agency_behavior for select to authenticated using (public.is_viewer());

commit;
