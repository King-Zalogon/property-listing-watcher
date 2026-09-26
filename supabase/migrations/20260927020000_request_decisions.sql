-- Approve / reject a site that needs review, from the web viewer. The viewer
-- only records a decision; the laptop acts on it (re-checks the site and
-- enables it, or rejects it) on its next cycle and updates the status.
alter table public.site_requests
  add column decision text check (decision in ('approve', 'reject')),
  add column decided_at timestamptz;

grant update (decision, decided_at) on public.site_requests to authenticated;

create policy viewer_decide on public.site_requests for update to authenticated
  using (public.is_viewer() and status = 'needs_review')
  with check (public.is_viewer() and status = 'needs_review');
