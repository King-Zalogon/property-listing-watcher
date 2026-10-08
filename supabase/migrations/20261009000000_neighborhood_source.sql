-- Where a listing's barrio comes from (Issue #224): 'published' by the site, 'inferred' from other
-- listings on the same street block, or '' (unknown). Set by the laptop; the viewer marks inferred ones.
alter table public.listings
  add column neighborhood_source text not null default ''
    check (neighborhood_source in ('', 'published', 'inferred'));
