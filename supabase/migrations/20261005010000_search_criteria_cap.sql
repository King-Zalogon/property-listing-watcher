-- At most 10 live searches per person (Issue #158, docs/MULTI_USER.md). Enforced in the database, so
-- neither the web viewer nor a forged request can exceed it. The laptop (service_role) is exempt:
-- the owner's local searches are not limited by the cloud.
create or replace function public.limit_search_criteria() returns trigger
  language plpgsql as $$
begin
  if coalesce(auth.jwt() ->> 'role', '') = 'service_role' or new.deleted then
    return new;
  end if;
  if tg_op = 'UPDATE' then
    if not old.deleted then
      return new;                 -- editing a live search never changes the count
    end if;
  end if;
  if (select count(*) from public.search_criteria c
       where c.user_id = new.user_id and not c.deleted and c.id <> new.id) >= 10 then
    raise exception 'search limit reached (10 per person)' using errcode = 'check_violation';
  end if;
  return new;
end $$;

create trigger search_criteria_cap before insert or update on public.search_criteria
  for each row execute function public.limit_search_criteria();
