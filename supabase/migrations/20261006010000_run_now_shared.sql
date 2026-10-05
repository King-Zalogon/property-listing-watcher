-- "Run now" in a shared project (Issue #165, docs/MULTI_USER.md).
--
-- A run refreshes everyone's data and the crawler is one polite, shared resource, so only an admin may ask
-- for one (the page already shows the card to admins only: this makes the database say the same), every
-- request records who asked, and two runs cannot be asked for back to back. At most one request is open at
-- a time (the partial unique index from the first run_requests migration).

alter table public.run_requests add column requested_by uuid default auth.uid();

do $$
begin
  if to_regclass('auth.users') is not null then
    alter table public.run_requests add constraint run_requests_requester_fk
      foreign key (requested_by) references auth.users (id) on delete set null;
  end if;
end;
$$;

-- Admins only, and only a new pending request.
drop policy viewer_request on public.run_requests;
create policy admin_request on public.run_requests for insert to authenticated
  with check (public.is_admin() and status = 'pending');

-- An admin may cancel a request the laptop has not picked up yet (anyone's: they are all admins').
drop policy viewer_cancel on public.run_requests;
create policy admin_cancel on public.run_requests for delete to authenticated
  using (public.is_admin() and status = 'pending');

-- No new request within 5 minutes of the last one being asked for or finished. The laptop's poller
-- (service_role) is exempt: it only moves existing requests along.
create or replace function public.limit_run_requests() returns trigger
  language plpgsql as $$
begin
  if coalesce(auth.jwt() ->> 'role', '') = 'service_role' then
    return new;
  end if;
  if exists (select 1 from public.run_requests r
              where greatest(r.requested_at, coalesce(r.finished_at, r.requested_at)) > now() - interval '5 minutes') then
    raise exception 'a run was requested or finished less than 5 minutes ago' using errcode = 'check_violation';
  end if;
  return new;
end $$;

create trigger run_requests_gap before insert on public.run_requests
  for each row execute function public.limit_run_requests();
