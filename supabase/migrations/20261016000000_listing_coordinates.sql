-- Where a listing is (Issue #224): the laptop geocodes addresses (Georef, cached) and pushes lat/lon.
-- Only unambiguous matches that agree with the published barrio are set; null = unknown.
--
-- listings_near answers "what is within N meters of this point" for the map and for location quality.
-- It narrows by a latitude/longitude box first (so the index does the work), then measures the haversine
-- distance. PostGIS is not used: at this scale (thousands of rows) a plain box + distance is plenty, and a later
-- migration can derive a geography column from these two. It runs as the caller (security invoker), so the
-- row-level security of listings still decides what a person sees.

set lock_timeout = '5s';
set statement_timeout = '60s';

alter table public.listings
  add column if not exists lat double precision check (lat is null or lat between -90 and 90),
  add column if not exists lon double precision check (lon is null or lon between -180 and 180);

-- A few thousand rows, and migrations run in a transaction, so no CONCURRENTLY.
-- squawk-ignore require-concurrent-index-creation
create index if not exists listings_geo_idx on public.listings (lat, lon) where lat is not null;

create or replace function public.listings_near(p_lat double precision, p_lon double precision,
                                                p_meters double precision default 500,
                                                p_limit integer default 100)
returns table (id bigint, distance_m double precision)
language sql stable security invoker set search_path = '' as $$
  with box as (
    select least(greatest(coalesce(p_meters, 500), 1), 50000) as m
  )
  select l.id, d.meters
    from public.listings l, box,
         lateral (select 2 * 6371000 * asin(sqrt(
                    power(sin(radians(l.lat - p_lat) / 2), 2) +
                    cos(radians(p_lat)) * cos(radians(l.lat)) * power(sin(radians(l.lon - p_lon) / 2), 2))) as meters) d
   where l.status in ('active', 'reserved')
     and l.lat is not null
     and l.lat between p_lat - box.m / 111320.0 and p_lat + box.m / 111320.0
     and l.lon between p_lon - box.m / (111320.0 * greatest(cos(radians(p_lat)), 0.01))
                   and p_lon + box.m / (111320.0 * greatest(cos(radians(p_lat)), 0.01))
     and d.meters <= box.m
   order by d.meters, l.id
   limit least(greatest(coalesce(p_limit, 100), 1), 500)
$$;

revoke all on function public.listings_near(double precision, double precision, double precision, integer)
  from public, anon;
grant execute on function public.listings_near(double precision, double precision, double precision, integer)
  to authenticated;
