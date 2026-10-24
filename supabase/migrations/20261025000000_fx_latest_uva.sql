-- The UVA index (Issue #237) rides in fx_latest as kind 'uva': ARS per UVA in both buy and sell, from the BCRA.
-- The viewer's mortgage simulator counts the loan and the first instalment in UVA with it.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '60s';

alter table public.fx_latest drop constraint if exists fx_latest_kind_check;
alter table public.fx_latest add constraint fx_latest_kind_check check (kind in ('oficial', 'mep', 'blue', 'uva'));

commit;
