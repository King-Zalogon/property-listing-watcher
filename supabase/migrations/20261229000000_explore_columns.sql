-- #445: extend the existing RPCs in one migration. Old named calls still use the defaults.
drop function public.listing_facets();
drop function public.all_listings_page(text, boolean, bigint, text, text, text, integer, integer);

create or replace function public.listing_facets()
returns table (neighborhood text, site_id bigint, site_name text, n bigint, property_type text)
language sql stable security invoker set search_path = '' as $$
  select l.neighborhood, l.site_id, coalesce(s.name, ''), count(*), l.property_type
    from public.listings l
    left join public.sites s on s.id = l.site_id
   where l.status in ('active', 'reserved')
   group by l.neighborhood, l.site_id, s.name, l.property_type
$$;

create or replace function public.all_listings_page(
  p_hood text default null, p_no_hood boolean default false, p_site bigint default null,
  p_match text default '', p_sort text default 'newest', p_dir text default 'desc',
  p_limit integer default 50, p_offset integer default 0, p_filters jsonb default '{}')
returns table (id bigint, site_id bigint, site_name text, neighborhood text, property_type text,
               address_block text, usd_price numeric, cost_per_m2 numeric, m2 numeric, rooms integer,
               status text, first_seen timestamptz, is_match boolean, total bigint)
language plpgsql stable security invoker set search_path = '' as $$
declare
  -- The sort column and direction come from a fixed list, never from the caller's text.
  col text := case p_sort
    when 'price' then 'l.usd_price' when 'cost_m2' then 'l.cost_per_m2' when 'm2' then 'l.m2'
    when 'rooms' then 'l.rooms' when 'neighborhood' then 'nullif(l.neighborhood, '''')'
    when 'address' then 'nullif(l.address_block, '''')' when 'property' then 'nullif(l.property_type, '''')'
    when 'site' then 'nullif(s.name, '''')' when 'match' then '(m.listing_id is not null)'
    when 'vs_area' then 'l.vs_area_pct' else 'l.first_seen' end;
  dir text := case when lower(coalesce(p_dir, '')) = 'asc' then 'asc' else 'desc' end;
begin
  return query execute format($q$
    select l.id, l.site_id, s.name, l.neighborhood, l.property_type, l.address_block, l.usd_price,
           l.cost_per_m2, l.m2, l.rooms, l.status, l.first_seen,
           (m.listing_id is not null), count(*) over ()
      from public.listings l
      left join public.sites s on s.id = l.site_id
      left join public.user_matches m on m.listing_id = l.id and m.user_id = auth.uid()
     where l.status in ('active', 'reserved')
       and ($1::text is null or l.neighborhood = $1)
       and (not $2 or l.neighborhood = '')
       and ($3::bigint is null or l.site_id = $3)
       and ($4 = '' or ($4 = 'yes') = (m.listing_id is not null))
       and ($7->>'property' is null or l.property_type = $7->>'property')
       and ($7->>'address' is null or strpos(lower(l.address_block), lower($7->>'address')) > 0)
       and ($7->>'price_min' is null or l.usd_price >= ($7->>'price_min')::numeric)
       and ($7->>'price_max' is null or l.usd_price <= ($7->>'price_max')::numeric)
       and ($7->>'cost_m2_min' is null or l.cost_per_m2 >= ($7->>'cost_m2_min')::numeric)
       and ($7->>'cost_m2_max' is null or l.cost_per_m2 <= ($7->>'cost_m2_max')::numeric)
       and ($7->>'m2_min' is null or l.m2 >= ($7->>'m2_min')::numeric)
       and ($7->>'m2_max' is null or l.m2 <= ($7->>'m2_max')::numeric)
       and ($7->>'rooms_min' is null or l.rooms >= ($7->>'rooms_min')::numeric)
       and ($7->>'rooms_max' is null or l.rooms <= ($7->>'rooms_max')::numeric)
       -- Both dates include the entire local day, regardless of the database time zone.
       and ($7->>'first_min' is null or l.first_seen >=
            (($7->>'first_min')::date::timestamp at time zone 'America/Argentina/Buenos_Aires'))
       and ($7->>'first_max' is null or l.first_seen <
            ((($7->>'first_max')::date + 1)::timestamp at time zone 'America/Argentina/Buenos_Aires'))
     order by %s %s nulls last, l.id
     limit $5 offset $6$q$, col, dir)
  using p_hood, coalesce(p_no_hood, false), p_site, coalesce(p_match, ''),
        least(greatest(coalesce(p_limit, 50), 1), 100), greatest(coalesce(p_offset, 0), 0), p_filters;
end
$$;

revoke all on function public.listing_facets() from public, anon;
revoke all on function public.all_listings_page(text, boolean, bigint, text, text, text, integer, integer, jsonb)
  from public, anon;
grant execute on function public.listing_facets() to authenticated;
grant execute on function public.all_listings_page(text, boolean, bigint, text, text, text, integer, integer, jsonb)
  to authenticated;
