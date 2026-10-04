-- Replacement scraper configs the laptop generated for a site paused by a
-- parse anomaly (watcher/services/config_repair.py). The viewer only records
-- a decision (apply / dismiss) on a pending one; the laptop acts on it at the
-- start of its next cycle and pushes the new status back.
create table public.config_proposals (
  id          bigint primary key,               -- local ConfigProposal.id
  site_id     bigint not null,
  listings    integer not null,
  with_price  integer not null,
  known       integer not null,
  found_again integer not null,
  complete    boolean not null default false,
  status      text not null check (status in ('pending', 'applied', 'dismissed')),
  created_at  timestamptz not null,
  decision    text check (decision in ('apply', 'dismiss')),
  decided_at  timestamptz
);

alter table public.config_proposals enable row level security;
grant all on public.config_proposals to service_role;
grant select on public.config_proposals to authenticated;
grant update (decision, decided_at) on public.config_proposals to authenticated;

create policy viewer_read on public.config_proposals for select to authenticated
  using (public.is_viewer());
create policy viewer_decide on public.config_proposals for update to authenticated
  using (public.is_viewer() and status = 'pending')
  with check (public.is_viewer() and status = 'pending');
