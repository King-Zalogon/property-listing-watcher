-- The physical unit a listing publishes (Issue #232): listings with the same property_id are one
-- flat on several sites, so the viewer shows them as one card. Set by the laptop's identity model.
alter table public.listings add column property_id bigint;
create index listings_property_id_idx on public.listings (property_id) where property_id is not null;
