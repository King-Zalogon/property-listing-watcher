-- What is near a listing (Issue #236): straight-line meters to the nearest subte, train, metrobús and park of at
-- least one hectare, computed on the laptop from the Buenos Aires City open data (CC-BY-2.5-AR). Null = nothing
-- within 5 km, or the listing is not located.
set lock_timeout = '5s';
set statement_timeout = '60s';

alter table public.listings
  add column if not exists subte_m integer check (subte_m is null or subte_m >= 0),
  add column if not exists subte_name text not null default '',
  add column if not exists tren_m integer check (tren_m is null or tren_m >= 0),
  add column if not exists tren_name text not null default '',
  add column if not exists metrobus_m integer check (metrobus_m is null or metrobus_m >= 0),
  add column if not exists park_m integer check (park_m is null or park_m >= 0),
  add column if not exists park_name text not null default '',
  add column if not exists park_ha numeric;
