-- Site submissions: who may submit how much, and no duplicates (Issue #161, docs/MULTI_USER.md).
--
-- Anyone with access can ask for a site to be watched, and the laptop then fetches that URL, so the
-- database (not only the page) limits it. The owner (and the laptop's service_role) is exempt: the
-- agencies.txt import queues hundreds of URLs at once and is the owner's tool.

-- The person who runs the laptop: the portal owner, else the earliest viewer with an account. The same
-- rule the ownership migration used for its backfill; #162 replaces it with real roles.
create or replace function public.is_pw_owner() returns boolean
  language plpgsql stable security definer set search_path = '' as $$
declare
  owner_id uuid;
begin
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
revoke all on function public.is_pw_owner() from public, anon;
grant execute on function public.is_pw_owner() to authenticated, service_role;

-- A normalised key of a URL (no scheme, no www, no trailing slash, lower case): "already requested".
create or replace function public.url_key(u text) returns text
  language sql immutable set search_path = '' as $$
    select regexp_replace(lower(regexp_replace(u, '^https?://(www\.)?', '', 'i')), '/+$', '')
$$;

create unique index site_requests_one_open_per_url on public.site_requests (public.url_key(url))
  where status in ('pending', 'processing');

-- Only plain public web URLs: http(s), no login in the URL, default ports. NOT VALID: existing rows stay.
alter table public.site_requests add constraint site_requests_plain_url
  check (url !~* '^https?://[^/]*@' and url ~* '^https?://[^/:?#]+(:(80|443))?([/?#]|$)') not valid;

create or replace function public.limit_site_requests() returns trigger
  language plpgsql as $$
begin
  if coalesce(auth.jwt() ->> 'role', '') = 'service_role' or public.is_pw_owner() then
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

create trigger site_requests_limits before insert on public.site_requests
  for each row execute function public.limit_site_requests();

-- A member may withdraw only their own request that nobody has started; the owner any pending one.
drop policy viewer_withdraw on public.site_requests;
create policy viewer_withdraw on public.site_requests for delete to authenticated
  using (public.is_viewer() and status = 'pending'
         and (requested_by = auth.uid() or public.is_pw_owner()));
