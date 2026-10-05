-- Which listings match each person's searches (Issue #160, docs/MULTI_USER.md).
--
-- Only membership and the names of the searches that matched depend on the person; "new", the price
-- change and the area comparison are properties of the listing and stay on public.listings. The laptop
-- (service_role) computes this per person in the sync step and pushes only what changed. A person reads
-- only their own rows and can never write them. listings.is_match / searches stay (the owner's) until
-- the web no longer reads them and a later migration drops them.

create table public.user_matches (
  user_id    uuid not null,
  listing_id bigint not null references public.listings (id) on delete cascade,
  searches   text[] not null default '{}',
  updated_at timestamptz not null default now(),
  primary key (user_id, listing_id)
);

do $$
begin
  if to_regclass('auth.users') is not null then
    alter table public.user_matches add constraint user_matches_user_fk
      foreign key (user_id) references auth.users (id) on delete cascade;
  end if;
end;
$$;

create index user_matches_listing_idx on public.user_matches (listing_id);

alter table public.user_matches enable row level security;
revoke all on public.user_matches from anon, authenticated;
grant all on public.user_matches to service_role;
grant select on public.user_matches to authenticated;

create policy own_read on public.user_matches for select to authenticated
  using (public.is_viewer() and user_id = auth.uid());
