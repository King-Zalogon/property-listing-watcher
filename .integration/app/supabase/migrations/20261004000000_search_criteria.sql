-- Search criteria (the filters), editable from the web viewer (Issue #110).
--
-- The laptop's SearchCriteria rows are mirrored here with their local id. A viewer may
-- edit them or create new ones; the laptop pulls those changes before it computes matches
-- (watcher/cloud/sync.py), and the newer updated_at wins, as with triage.
--
-- Rows the web creates take NEGATIVE ids from a dedicated sequence so they can never collide
-- with a local id; the laptop imports them under a real id and removes the negative row.
-- Viewers cannot hard-delete: a web delete sets `deleted`, and the laptop removes the row.

create sequence public.search_criteria_web_seq
  increment by -1 minvalue -9223372036854775808 maxvalue -1 start with -1;

create table public.search_criteria (
  id             bigint primary key default nextval('public.search_criteria_web_seq'),
  name           text not null default 'My search' check (length(name) between 1 and 120),
  enabled        boolean not null default true,
  neighborhoods  text[] not null default '{}' check (cardinality(neighborhoods) <= 50),
  operation_type text not null default 'sale' check (operation_type in ('sale', 'rent')),
  price_currency text not null default 'USD' check (price_currency in ('USD', 'ARS')),
  price_min      numeric check (price_min >= 0),
  price_max      numeric check (price_max >= 0),
  m2_min         numeric check (m2_min >= 0),
  m2_max         numeric check (m2_max >= 0),
  property_types text[] not null default '{}' check (cardinality(property_types) <= 50),
  rooms_min      integer check (rooms_min >= 0),
  rooms_max      integer check (rooms_max >= 0),
  deleted        boolean not null default false,
  updated_at     timestamptz not null default now(),
  check (price_max is null or price_min is null or price_max >= price_min),
  check (m2_max is null or m2_min is null or m2_max >= m2_min),
  check (rooms_max is null or rooms_min is null or rooms_max >= rooms_min)
);

create trigger search_criteria_touch before insert or update on public.search_criteria
  for each row execute function public.touch_updated_at();

alter table public.search_criteria enable row level security;

revoke all on public.search_criteria from anon, authenticated;
grant all on public.search_criteria to service_role;
grant select on public.search_criteria to authenticated;
grant insert (name, enabled, neighborhoods, operation_type, price_currency, price_min, price_max,
              m2_min, m2_max, property_types, rooms_min, rooms_max)
  on public.search_criteria to authenticated;
grant update (name, enabled, neighborhoods, operation_type, price_currency, price_min, price_max,
              m2_min, m2_max, property_types, rooms_min, rooms_max, deleted)
  on public.search_criteria to authenticated;
grant usage, select on sequence public.search_criteria_web_seq to authenticated, service_role;

create policy viewer_read on public.search_criteria for select to authenticated
  using (public.is_viewer());
create policy viewer_create on public.search_criteria for insert to authenticated
  with check (public.is_viewer() and id < 0);
create policy viewer_edit on public.search_criteria for update to authenticated
  using (public.is_viewer()) with check (public.is_viewer());
