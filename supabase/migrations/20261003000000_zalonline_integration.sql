-- Optional integration with Zalonline's already-installed Supabase schema.
-- The original standalone migration revokes/grants privileges schema-wide.
-- Restore the known portal grants after the full migration sequence, while
-- leaving the portal's RLS policies as the authority for individual rows.
do $$
declare
  table_name text;
begin
  if to_regclass('public.portal_profiles') is not null
     and to_regclass('public.applications') is not null then
    execute 'grant usage on schema public to authenticated';

    foreach table_name in array array[
      'portal_profiles',
      'applications',
      'portal_groups',
      'group_memberships',
      'user_app_access',
      'group_app_access'
    ] loop
      if to_regclass(format('public.%I', table_name)) is not null then
        execute format(
          'grant select, insert, update, delete on table public.%I to authenticated',
          table_name
        );
      end if;
    end loop;

    if to_regclass('public.activity_events') is not null then
      execute 'grant select, insert on table public.activity_events to authenticated';
    end if;
    if to_regclass('public.activity_events_id_seq') is not null then
      execute 'grant usage, select on sequence public.activity_events_id_seq to authenticated';
    end if;
  end if;
end;
$$;

-- When the portal schema is present, its per-app user/group grants gate this
-- viewer. Standalone installations retain their existing synced e-mail list.
create or replace function public.is_viewer() returns boolean
  language plpgsql stable security definer set search_path = '' as $$
declare
  application_id uuid;
  allowed boolean;
begin
  if to_regclass('public.applications') is not null
     and to_regprocedure('public.can_access_application(uuid)') is not null then
    execute 'select id from public.applications where slug = $1 and is_enabled'
      into application_id using 'property-listing-watcher';
    if application_id is null then
      return false;
    end if;

    execute 'select public.can_access_application($1)'
      into allowed using application_id;
    return coalesce(allowed, false);
  end if;

  return exists (
    select 1 from public.viewers v
    where lower(v.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
  );
end;
$$;
