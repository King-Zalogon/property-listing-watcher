-- The median size of a price cut among a barrio's cut units (Issue #234), in percent (negative).
-- Null under the minimum number of units, like the cut share.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '60s';

alter table public.market_index add column if not exists cut_median_pct numeric;

commit;
