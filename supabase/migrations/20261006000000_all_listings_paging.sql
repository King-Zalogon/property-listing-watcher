-- The viewer's "All listings" page asks the database for ONE page at a time (Issue #182).
--
-- It used to download every active listing (thousands of rows, 6 requests) and filter and sort in the
-- browser. These two functions do that work where the data is: the page (filters, sort, count) and the
-- option lists (neighborhood and site with counts). Both run as the caller (security invoker), so the
-- row-level security of listings, sites and user_matches still decides what a person sees; a person who
-- is not a viewer gets nothing.

create or replace function public.listing_facets()
returns table (neighborhood text, site_id bigint, site_name text, n bigint)
language sql stable security invoker set search_path = '' as $$
  select l.neighborhood, l.site_id, coalesce(s.name, ''), count(*)
    from public.listings l
    left join public.sites s on s.id = l.site_id
   where l.status in ('active', 'reserved')
   group by l.neighborhood, l.site_id, s.name
$$;

create or replace function public.all_listings_page(
  p_hood text default null, p_no_hood boolean default false, p_site bigint default null,
  p_match text default '', p_sort text default 'newest', p_dir text default 'desc',
  p_limit integer default 50, p_offset integer default 0)
returns table (id bigint, site_id bigint, site_name text, neighborhood text, property_type text,
               address_block text, usd_price numeric, cost_per_m2 numeric, m2 numeric, rooms integer,
               status text, first_seen timestamptz, is_match boolean, total bigint)
language plpgsql stable security invoker set search_path = '' as $$
declare
  -- The sort column and direction come from a fixed list, never from the caller's text.
  col text := case p_sort
    when 'price' then 'usd_price' when 'cost_m2' then 'cost_per_m2' when 'm2' then 'm2'
    when 'rooms' then 'rooms' when 'neighborhood' then 'neighborhood' when 'address' then 'address_block'
    when 'vs_area' then 'vs_area_pct' else 'first_seen' end;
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
     order by l.%I %s nulls last, l.id
     limit $5 offset $6$q$, col, dir)
  using p_hood, coalesce(p_no_hood, false), p_site, coalesce(p_match, ''),
        least(greatest(coalesce(p_limit, 50), 1), 100), greatest(coalesce(p_offset, 0), 0);
end
$$;

revoke all on function public.listing_facets() from public, anon;
revoke all on function public.all_listings_page(text, boolean, bigint, text, text, text, integer, integer)
  from public, anon;
grant execute on function public.listing_facets() to authenticated;
grant execute on function public.all_listings_page(text, boolean, bigint, text, text, text, integer, integer)
  to authenticated;
