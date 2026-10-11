-- #303: viewer feedback. Writes go through authenticated RPCs; no browser DML.
-- Helpers and quota/lease rows are outside the exposed PostgREST public schema.
create schema pw_feedback;
revoke all on schema pw_feedback from public, anon;
grant usage on schema pw_feedback to authenticated, service_role;

create table public.feedback (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  submission_key uuid not null,
  message text not null check (char_length(message) between 1 and 5000 and message = regexp_replace(message, '^[[:space:]]+|[[:space:]]+$', '', 'g')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  status_changed_at timestamptz not null default now(),
  reviewed_at timestamptz,
  last_actor text,
  decision_note text not null default '' check(char_length(decision_note)<=2000),
  status text not null default 'new' check (status in ('new','read','discarded','planned','issue_created','completed')),
  version integer not null default 1 check (version > 0),
  unique(user_id, submission_key)
);
create index feedback_user_history on public.feedback(user_id, created_at desc, id);
create index feedback_queue on public.feedback(status, created_at, id);
create table public.feedback_events (
  id bigint generated always as identity primary key,
  feedback_id uuid not null references public.feedback(id) on delete cascade,
  occurred_at timestamptz not null default now(),
  actor text not null,
  action text not null,
  from_status text,
  to_status text not null,
  note text not null default ''
);
create index feedback_events_history on public.feedback_events(feedback_id, id);
create table public.feedback_issues (
  feedback_id uuid not null references public.feedback(id) on delete cascade,
  issue_number integer not null check(issue_number > 0),
  repository text not null default 'King-Zalogon/property-listing-watcher'
    check(repository = 'King-Zalogon/property-listing-watcher'),
  issue_url text generated always as ('https://github.com/King-Zalogon/property-listing-watcher/issues/' || issue_number::text) stored,
  state text not null check(state in ('open','closed')),
  state_reason text check(state_reason in ('completed','not_planned','reopened') or state_reason is null),
  checked_at timestamptz not null default now(),
  primary key(feedback_id, issue_number)
);
create table pw_feedback.quota (
  user_id uuid not null references auth.users(id) on delete cascade,
  day date not null,
  used integer not null check(used between 1 and 10),
  primary key(user_id, day)
);
create table pw_feedback.leases (
  feedback_id uuid primary key references public.feedback(id) on delete cascade,
  token uuid not null,
  actor text not null,
  expires_at timestamptz not null
);
-- Enable RLS even on private tables, with no direct reader/writer policies.
alter table pw_feedback.quota enable row level security;
alter table pw_feedback.leases enable row level security;
alter table public.feedback enable row level security;
alter table public.feedback_events enable row level security;
alter table public.feedback_issues enable row level security;
create policy feedback_own_read on public.feedback for select to authenticated
  using ((select public.is_viewer()) and user_id = (select auth.uid()));
create policy feedback_events_own_read on public.feedback_events for select to authenticated
  using ((select public.is_viewer()) and exists (
    select 1 from public.feedback f where f.id = feedback_id and f.user_id = (select auth.uid())));
create policy feedback_issues_own_read on public.feedback_issues for select to authenticated
  using ((select public.is_viewer()) and exists (
    select 1 from public.feedback f where f.id = feedback_id and f.user_id = (select auth.uid())));
revoke all on public.feedback, public.feedback_events, public.feedback_issues from public, anon, authenticated, service_role;
revoke all on pw_feedback.quota, pw_feedback.leases from public, anon, authenticated, service_role;
grant select on public.feedback, public.feedback_events, public.feedback_issues to authenticated, service_role;

create function pw_feedback.quota_for_viewer() returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  me uuid := auth.uid();
  today date := (now() at time zone 'America/Argentina/Buenos_Aires')::date;
  n integer;
begin
  if me is null or not public.is_viewer() then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  select used into n from pw_feedback.quota where user_id = me and day = today;
  return jsonb_build_object('used', coalesce(n,0), 'remaining', 10-coalesce(n,0), 'limit',10,
    'timezone','America/Argentina/Buenos_Aires',
    'reset_at', (today+1)::timestamp at time zone 'America/Argentina/Buenos_Aires');
end $$;
create function pw_feedback.submit(p_message text, p_submission_key uuid) returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare
  me uuid := auth.uid();
  today date := (now() at time zone 'America/Argentina/Buenos_Aires')::date;
  msg text := regexp_replace(p_message, '^[[:space:]]+|[[:space:]]+$', '', 'g');
  f public.feedback;
  n integer;
begin
  if me is null or not public.is_viewer() then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  if msg is null or char_length(msg) not between 1 and 5000 or p_submission_key is null then
    raise exception 'message must have 1-5000 characters and a submission key' using errcode = '22023';
  end if;
  -- Serialize a user's idempotency lookup and quota reservation in one transaction.
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('feedback:' || me::text, 0));
  select * into f from public.feedback where user_id = me and submission_key = p_submission_key;
  if found then
    if f.message <> msg then
      raise exception 'submission key already used for a different message' using errcode = 'PT409';
    end if;
  else
    delete from pw_feedback.quota where user_id=me and day<today;
    insert into pw_feedback.quota(user_id, day, used) values(me,today,1)
      on conflict(user_id,day) do update set used = pw_feedback.quota.used+1
      where pw_feedback.quota.used < 10 returning used into n;
    if n is null then
      raise exception 'daily feedback limit reached' using errcode = 'PT429';
    end if;
    insert into public.feedback(user_id, submission_key, message) values(me,p_submission_key,msg) returning * into f;
    insert into public.feedback_events(feedback_id,actor,action,to_status)
      values(f.id,me::text,'submitted','new');
  end if;
  return jsonb_build_object('feedback',to_jsonb(f),'quota',pw_feedback.quota_for_viewer());
end $$;
create function public.feedback_quota() returns jsonb language sql stable security invoker
  set search_path = '' as $$ select pw_feedback.quota_for_viewer() $$;
create function public.submit_feedback(p_message text, p_submission_key uuid) returns jsonb
  language sql volatile security invoker set search_path = '' as $$
    select pw_feedback.submit(p_message,p_submission_key) $$;
revoke all on function pw_feedback.quota_for_viewer(), pw_feedback.submit(text,uuid), public.feedback_quota(), public.submit_feedback(text,uuid) from public, anon, authenticated, service_role;
grant execute on function pw_feedback.quota_for_viewer(), pw_feedback.submit(text,uuid), public.feedback_quota(), public.submit_feedback(text,uuid) to authenticated;

-- Operators use service_role through the CLI. A lease + version guards against
-- concurrent decisions; browser identities cannot claim or change a status.
create function pw_feedback.manage(p_id uuid, p_action text, p_actor text, p_version integer,
  p_token uuid, p_data jsonb) returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare
  f public.feedback;
  lease pw_feedback.leases;
  next_status text;
  why text := coalesce(p_data->>'note','');
  item jsonb;
  count_links integer;
begin
  if auth.role() is distinct from 'service_role' then
    raise exception 'operator required' using errcode = '42501';
  end if;
  if p_actor is null or char_length(btrim(p_actor)) not between 1 and 100 or char_length(why)>2000 then
    raise exception 'invalid actor or note' using errcode = '22023';
  end if;
  select * into f from public.feedback where id = p_id for update;
  if not found then raise exception 'feedback not found' using errcode='PT404'; end if;
  if p_version is distinct from f.version then raise exception 'feedback changed; reload it' using errcode='PT409'; end if;
  select * into lease from pw_feedback.leases where feedback_id = p_id;
  if p_action = 'claim' then
    if lease.expires_at > now() then raise exception 'feedback already claimed' using errcode='PT409'; end if;
    insert into pw_feedback.leases(feedback_id,token,actor,expires_at)
      values(p_id,gen_random_uuid(),btrim(p_actor),now()+interval '10 minutes')
      on conflict(feedback_id) do update set token=excluded.token,actor=excluded.actor,expires_at=excluded.expires_at
      returning * into lease;
    return jsonb_build_object('id',p_id,'version',f.version,'token',lease.token,'expires_at',lease.expires_at);
  end if;
  if lease.token is null or lease.token is distinct from p_token or lease.actor <> p_actor or lease.expires_at <= now() then
    raise exception 'valid operator claim required' using errcode='PT409';
  end if;
  if p_action = 'verify' then
    if f.status = 'discarded' then raise exception 'reconsider discarded feedback before linking' using errcode='PT409'; end if;
    return jsonb_build_object('id',p_id,'version',f.version,'expires_at',lease.expires_at);
  elsif p_action = 'release' then
    delete from pw_feedback.leases where feedback_id=p_id;
    return jsonb_build_object('id',p_id,'released',true);
  elsif p_action = 'review' then
    next_status := p_data->>'status';
    if next_status is null or next_status not in ('read','discarded','planned') then
      raise exception 'review status must be read, discarded or planned' using errcode='22023';
    end if;
    if char_length(btrim(why)) = 0 then raise exception 'decision note required' using errcode='22023'; end if;
    if f.status in ('issue_created','completed') then
      raise exception 'linked feedback must be reconciled from GitHub' using errcode='PT409';
    end if;
  elsif p_action in ('link','reconcile') then
    if f.status = 'discarded' then raise exception 'reconsider discarded feedback before linking' using errcode='PT409'; end if;
    if jsonb_typeof(p_data->'issues') is distinct from 'array' or jsonb_array_length(p_data->'issues') not between 1 and 100 then
      raise exception 'verified issues required' using errcode='22023';
    end if;
    -- Reconciliation must include every existing link, so a partial fetch can
    -- never declare completion. Network failures cause no state mutation.
    if p_action='reconcile' and exists(
      select 1 from public.feedback_issues i where i.feedback_id=p_id and not exists(
        select 1 from jsonb_array_elements(p_data->'issues') j where (j->>'number')::integer=i.issue_number)) then
      raise exception 'incomplete issue reconciliation' using errcode='22023';
    end if;
    for item in select * from jsonb_array_elements(p_data->'issues') loop
      if item->>'repository' is distinct from 'King-Zalogon/property-listing-watcher' then
        raise exception 'wrong issue repository' using errcode='22023';
      end if;
      insert into public.feedback_issues(feedback_id,issue_number,state,state_reason)
        values(p_id,(item->>'number')::integer,item->>'state',item->>'state_reason')
        on conflict(feedback_id,issue_number) do update
        set state=excluded.state,state_reason=excluded.state_reason,checked_at=now();
    end loop;
    select count(*) into count_links from public.feedback_issues where feedback_id=p_id;
    if count_links>0 and not exists(select 1 from public.feedback_issues where feedback_id=p_id and
        (state <> 'closed' or state_reason is distinct from 'completed')) then
      next_status := 'completed';
    elsif exists(select 1 from public.feedback_issues where feedback_id=p_id and state='closed' and state_reason='not_planned') then
      next_status := 'read';
      why := 'Linked issue closed as not planned; decision required.';
    else next_status := 'issue_created'; end if;
  else raise exception 'unknown feedback action' using errcode='22023';
  end if;
  insert into public.feedback_events(feedback_id,actor,action,from_status,to_status,note)
    values(p_id,p_actor,p_action,f.status,next_status,why);
  update public.feedback set
    status_changed_at=case when status is distinct from next_status then now() else status_changed_at end,
    reviewed_at=coalesce(reviewed_at,now()), last_actor=p_actor, decision_note=why,
    status=next_status,version=version+1,updated_at=now() where id=p_id returning * into f;
  return to_jsonb(f);
end $$;
create function public.feedback_manage(p_id uuid, p_action text, p_actor text, p_version integer,
  p_token uuid default null, p_data jsonb default '{}') returns jsonb
language sql volatile security invoker set search_path = '' as $$
  select pw_feedback.manage(p_id,p_action,p_actor,p_version,p_token,p_data) $$;
revoke all on function pw_feedback.manage(uuid,text,text,integer,uuid,jsonb), public.feedback_manage(uuid,text,text,integer,uuid,jsonb) from public, anon, authenticated, service_role;
grant execute on function pw_feedback.manage(uuid,text,text,integer,uuid,jsonb), public.feedback_manage(uuid,text,text,integer,uuid,jsonb) to service_role;

-- Match existing delete-my-data semantics, also erasing text/audit/links.
-- Quota survives personal-data deletion until account removal: no daily bypass.
create or replace function public.delete_my_data() returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare
  me uuid := auth.uid();
  n_triage integer; n_searches integer; n_state integer; n_matches integer; n_requests integer; n_feedback integer;
begin
  if me is null or not public.is_viewer() then raise exception 'not allowed' using errcode='42501'; end if;
  if public.is_pw_owner() then
    raise exception 'the owner''s searches and notes live on the laptop; delete them there' using errcode='42501';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('feedback:' || me::text,0));
  delete from public.triage where user_id=me; get diagnostics n_triage=row_count;
  delete from public.search_criteria where user_id=me; get diagnostics n_searches=row_count;
  delete from public.user_matches where user_id=me; get diagnostics n_matches=row_count;
  delete from public.user_state where user_id=me; get diagnostics n_state=row_count;
  delete from public.feedback where user_id=me; get diagnostics n_feedback=row_count;
  update public.site_requests set requested_by=null where requested_by=me; get diagnostics n_requests=row_count;
  return jsonb_build_object('triage',n_triage,'searches',n_searches,'matches',n_matches,'state',n_state,
    'requests_detached',n_requests,'feedback',n_feedback);
end $$;
