-- "Run now" gap fixes (Issue #213, follows #165).
--
-- 1. A cancelled request still counts towards the 5-minute gap. Cancelling deletes the pending row, so the gap
--    check (which only saw existing rows) let request -> cancel -> request through at once. The moment of the
--    cancelled request is kept in sync_meta and the check counts it too.
-- 2. When a request is already open, say so (409, like the one-open-request index) instead of the gap message,
--    so a second admin is told "a run is already waiting or running".
-- The laptop's poller (service_role) stays exempt.

create or replace function public.remember_cancelled_run_request() returns trigger
  language plpgsql security definer set search_path = '' as $$
begin
  if old.status = 'pending' then                -- a cancel (only pending requests can be cancelled), not a clean-up
    insert into public.sync_meta (key, value) values ('last_cancelled_run_request_at', old.requested_at::text)
      on conflict (key) do update set value = excluded.value, updated_at = now();
  end if;
  return old;
end $$;
revoke all on function public.remember_cancelled_run_request() from public, anon, authenticated;

create trigger run_requests_remember_cancel after delete on public.run_requests
  for each row execute function public.remember_cancelled_run_request();

create or replace function public.limit_run_requests() returns trigger
  language plpgsql security definer set search_path = '' as $$
declare
  cancelled timestamptz;
begin
  if coalesce(auth.jwt() ->> 'role', '') = 'service_role' then
    return new;
  end if;
  -- Not an admin: let the row-level policy refuse it (403), without telling a stranger whether a run is queued.
  if not public.is_admin() then
    return new;
  end if;
  if exists (select 1 from public.run_requests r where r.status in ('pending', 'running')) then
    raise exception 'a run is already waiting or running' using errcode = 'unique_violation';
  end if;
  select nullif(m.value, '')::timestamptz into cancelled
    from public.sync_meta m where m.key = 'last_cancelled_run_request_at';
  if exists (select 1 from public.run_requests r
              where greatest(r.requested_at, coalesce(r.finished_at, r.requested_at)) > now() - interval '5 minutes')
     or cancelled > now() - interval '5 minutes' then
    raise exception 'a run was requested or finished less than 5 minutes ago' using errcode = 'check_violation';
  end if;
  return new;
end $$;
revoke all on function public.limit_run_requests() from public, anon;
