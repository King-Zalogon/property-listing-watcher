-- Site requests can end as 'rejected' (robots.txt disallows us, unreachable,
-- or no usable listings), distinct from 'needs_review' and 'error'.
alter table public.site_requests drop constraint site_requests_status_check;
alter table public.site_requests add constraint site_requests_status_check
  check (status in ('pending', 'processing', 'onboarded', 'needs_review', 'rejected', 'error'));
