-- "Since your last visit" per person on the web (Issue #159, docs/MULTI_USER.md).
--
-- user_state keeps two moments per person: last_visit_at (the latest time they opened Matches) and
-- previous_visit_at (when the visit BEFORE this one began): the baseline the page compares against. A load
-- within 30 minutes of the last one is the same visit, like the local app. Both are the person's own.
alter table public.user_state add column previous_visit_at timestamptz;
grant insert (previous_visit_at) on public.user_state to authenticated;
grant update (previous_visit_at) on public.user_state to authenticated;

-- The listings among MY matches whose price went down, and when the latest drop was: from the price change
-- points (price_points) the laptop pushes. The page uses it for the "price drops since your last visit" count
-- and to bring back a listing the person dismissed once its price falls again. Runs as the caller: RLS limits
-- user_matches to their own rows (a stranger gets nothing).
create or replace function public.my_price_drops()
returns table (listing_id bigint, dropped_at timestamptz)
language sql stable security invoker set search_path = '' as $$
  select d.listing_id, max(d.at)
    from (select p.listing_id, p.at, p.price,
                 lag(p.price) over (partition by p.listing_id order by p.at) as prev
            from public.price_points p
           where p.listing_id in (select m.listing_id from public.user_matches m where m.user_id = auth.uid())) d
   where d.prev is not null and d.price < d.prev
   group by d.listing_id
$$;
revoke all on function public.my_price_drops() from public, anon;
grant execute on function public.my_price_drops() to authenticated;
