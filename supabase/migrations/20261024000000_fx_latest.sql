-- The latest ARS/USD quote of each kind (Issue #237), pushed by the laptop from its daily FX table (FxDaily), so
-- the viewer's "Costo total" card can show pesos (stamp-tax threshold, first instalment, monthly outlay).
-- One row per kind; the laptop replaces them on every push. Rates only: nothing about a person or a listing.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '60s';

create table if not exists public.fx_latest (
  kind       text primary key check (kind in ('oficial', 'mep', 'blue')),
  day        date not null,
  buy        numeric not null check (buy > 0),
  sell       numeric not null check (sell > 0),
  source     text not null default '',
  synced_at  timestamptz not null default now()
);

alter table public.fx_latest enable row level security;
revoke all on public.fx_latest from anon, authenticated;
grant all on public.fx_latest to service_role;
grant select on public.fx_latest to authenticated;
drop policy if exists viewer_read on public.fx_latest;
create policy viewer_read on public.fx_latest for select to authenticated using (public.is_viewer());

commit;
