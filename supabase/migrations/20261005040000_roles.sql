-- Roles: member vs admin (Issue #162, docs/MULTI_USER.md).
--
-- Member: own filters, matches, triage and alerts, submits sites, reads the shared catalog.
-- Admin: approves sites that need review, applies or dismisses scraper configs, withdraws anyone's pending
-- request, and is exempt from the submission limits. Enforced in RLS, not only in the page.
--
-- Who is an admin: the person who runs the laptop (the owner) and, when Zalonline's tables exist, anyone
-- whose portal role is 'owner' or 'admin'.

-- The owner is the account the laptop mirrors (PW_OWNER_EMAIL), which it records in sync_meta at every
-- push. Until it has, the same fallback as before: the portal owner, else the earliest viewer with an account.
create or replace function public.is_pw_owner() returns boolean
  language plpgsql stable security definer set search_path = '' as $$
declare
  owner_id uuid;
  recorded text;
begin
  select m.value into recorded from public.sync_meta m where m.key = 'owner_id';
  if recorded is not null and recorded <> '' then
    return recorded = coalesce(auth.uid()::text, '');
  end if;
  if to_regclass('public.portal_profiles') is not null then
    execute 'select user_id from public.portal_profiles where role = ''owner'' order by user_id limit 1'
      into owner_id;
  end if;
  if owner_id is null then
    select u.id into owner_id
      from public.viewers v join auth.users u on lower(u.email) = lower(v.email)
      order by u.created_at, u.id limit 1;
  end if;
  return owner_id is not null and owner_id = auth.uid();
end;
$$;

create or replace function public.is_admin() returns boolean
  language plpgsql stable security definer set search_path = '' as $$
declare
  portal_admin boolean := false;
begin
  if not public.is_viewer() then
    return false;
  end if;
  if public.is_pw_owner() then
    return true;
  end if;
  if to_regclass('public.portal_profiles') is not null then
    execute 'select exists (select 1 from public.portal_profiles p
                             where p.user_id = auth.uid() and p.role in (''owner'', ''admin''))'
      into portal_admin;
  end if;
  return coalesce(portal_admin, false);
end;
$$;
revoke all on function public.is_admin() from public, anon;
grant execute on function public.is_admin() to authenticated, service_role;

-- Decisions on sites that need review and on generated scraper configs: admins only.
drop policy viewer_decide on public.site_requests;
create policy admin_decide on public.site_requests for update to authenticated
  using (public.is_admin() and status = 'needs_review')
  with check (public.is_admin() and status = 'needs_review');

drop policy viewer_decide on public.config_proposals;
create policy admin_decide on public.config_proposals for update to authenticated
  using (public.is_admin() and status = 'pending')
  with check (public.is_admin() and status = 'pending');

-- A member withdraws her own pending request; an admin any pending one.
drop policy viewer_withdraw on public.site_requests;
create policy viewer_withdraw on public.site_requests for delete to authenticated
  using (public.is_viewer() and status = 'pending'
         and (requested_by = auth.uid() or public.is_admin()));

-- Admins are exempt from the submission limits (they used to be: the owner only).
create or replace function public.limit_site_requests() returns trigger
  language plpgsql as $$
begin
  if coalesce(auth.jwt() ->> 'role', '') = 'service_role' or public.is_admin() then
    return new;
  end if;
  if (select count(*) from public.site_requests r
       where r.requested_by = new.requested_by and r.status in ('pending', 'processing')) >= 5 then
    raise exception 'too many open site requests (5 at a time)' using errcode = 'check_violation';
  end if;
  if (select count(*) from public.site_requests r
       where r.requested_by = new.requested_by and r.requested_at > now() - interval '1 day') >= 20 then
    raise exception 'daily limit of site requests reached (20)' using errcode = 'check_violation';
  end if;
  return new;
end $$;
