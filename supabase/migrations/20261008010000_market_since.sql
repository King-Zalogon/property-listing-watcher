-- True time on market (Issue #232): the first appearance of the listing's Property on any site,
-- and whether this listing relists a unit an agency had taken down. Set by the laptop.
alter table public.listings
  add column market_since timestamptz,
  add column relisted boolean not null default false;
