-- "Run now" from the web viewer (Issue #125).
--
-- The browser cannot start a process on the laptop, so it leaves a request here and the laptop's
-- poller (manage.py poll_run_requests) picks it up, runs a full cycle and writes the outcome back.
-- A partial unique index allows ONE open (pending or running) request at a time, so the button
-- cannot queue a pile of crawls against the agencies' sites.

create table public.run_requests (
  id           bigint generated always as identity primary key,
  status       text not null default 'pending'
               check (status in ('pending', 'running', 'done', 'error')),
  result       text not null default '' check (length(result) <= 600),
  requested_at timestamptz not null default now(),
  started_at   timestamptz,
  finished_at  timestamptz,
  updated_at   timestamptz not null default now()
);

create unique index run_requests_one_open on public.run_requests ((true))
  where status in ('pending', 'running');

create trigger run_requests_touch before insert or update on public.run_requests
  for each row execute function public.touch_updated_at();

alter table public.run_requests enable row level security;

revoke all on public.run_requests from anon, authenticated;
grant all on public.run_requests to service_role;
grant select on public.run_requests to authenticated;
grant insert (status) on public.run_requests to authenticated;
grant delete on public.run_requests to authenticated;
grant usage, select on sequence public.run_requests_id_seq to authenticated;

create policy viewer_read on public.run_requests for select to authenticated
  using (public.is_viewer());
create policy viewer_request on public.run_requests for insert to authenticated
  with check (public.is_viewer() and status = 'pending');
-- A viewer may cancel a request the laptop has not picked up yet.
create policy viewer_cancel on public.run_requests for delete to authenticated
  using (public.is_viewer() and status = 'pending');
