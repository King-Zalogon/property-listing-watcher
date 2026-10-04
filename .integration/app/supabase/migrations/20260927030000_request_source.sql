-- Needs-review candidates found by the laptop's agency roster sweep
-- (sync_agencies) are published as site requests too, so they can be approved
-- or rejected from the web viewer. Viewers can only insert (url, note), so
-- their requests always keep the 'web' default.
alter table public.site_requests
  add column source text not null default 'web' check (source in ('web', 'roster'));
