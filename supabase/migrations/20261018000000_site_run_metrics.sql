-- Per-site run metrics (Issue #225): one row per site per run, pushed by the laptop, for the admin Sites page
-- (last verdict, trends of listings and field coverage). Admins only: it is operations data, not catalog data.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '60s';

create table if not exists public.site_run_metrics (
  id            bigint primary key,                   -- local SiteRun.id
  run_id        bigint not null,
  site_id       bigint,
  site_name     text not null,
  at            timestamptz not null,
  outcome       text not null,
  verdict       text not null default 'ok',
  pages         bigint not null default 0,
  requests      bigint not null default 0,
  retries       bigint not null default 0,
  http_errors   bigint not null default 0,
  duration_s    numeric not null default 0,
  seen          bigint not null default 0,
  valid         bigint,
  price_cov     numeric,
  area_cov      numeric,
  location_cov  numeric,
  type_cov      numeric,
  new_n         bigint not null default 0,
  price_cuts    bigint not null default 0,
  delisted      bigint not null default 0,
  synced_at     timestamptz not null default now()
);

create index if not exists site_run_metrics_site_at_idx on public.site_run_metrics (site_name, at desc);

alter table public.site_run_metrics enable row level security;
revoke all on public.site_run_metrics from anon, authenticated;
grant all on public.site_run_metrics to service_role;
grant select on public.site_run_metrics to authenticated;
drop policy if exists admin_read on public.site_run_metrics;
create policy admin_read on public.site_run_metrics for select to authenticated using (public.is_admin());

commit;
