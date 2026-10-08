-- Normalized facts from the latest local Observation, for the private viewer (Issue #264).
-- Source descriptions and photo URLs stay out of the cloud payload.
alter table public.listings
  add column expensas_ars numeric,
  add column age_years smallint,
  add column a_estrenar boolean,
  add column garage boolean,
  add column balcony boolean,
  add column terrace boolean,
  add column floor text not null default '',
  add column disposition text not null default '',
  add column orientation text not null default '',
  add column apto_credito boolean,
  add column amenities jsonb,
  add column bathrooms smallint,
  add column covered_m2 numeric,
  add column total_m2 numeric,
  add column attribute_sources jsonb not null default '{}'::jsonb;
