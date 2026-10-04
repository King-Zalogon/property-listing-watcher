-- Private, versioned snapshots of the local crawler database. The web viewer
-- never receives these rows; only the service_role used by the laptop and the
-- hosted GitHub Actions runner may read or write them.

create table public.crawler_state_snapshots (
  id               uuid primary key,
  sha256           text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  compressed_bytes bigint not null check (compressed_bytes > 0),
  chunk_count      integer not null check (chunk_count > 0),
  created_at       timestamptz not null default now(),
  published_at     timestamptz
);

create table public.crawler_state_meta (
  id                smallint primary key check (id = 1),
  current_snapshot  uuid references public.crawler_state_snapshots (id),
  lease_token       uuid,
  lease_expires_at  timestamptz,
  updated_at        timestamptz not null default now()
);
insert into public.crawler_state_meta (id) values (1);

create table public.crawler_state_chunks (
  snapshot_id uuid not null references public.crawler_state_snapshots (id) on delete cascade,
  chunk_index integer not null check (chunk_index >= 0),
  payload     text not null,
  primary key (snapshot_id, chunk_index)
);

alter table public.crawler_state_snapshots enable row level security;
alter table public.crawler_state_meta enable row level security;
alter table public.crawler_state_chunks enable row level security;

revoke all on public.crawler_state_snapshots, public.crawler_state_meta,
              public.crawler_state_chunks from public, anon, authenticated;
grant all on public.crawler_state_snapshots, public.crawler_state_meta,
             public.crawler_state_chunks to service_role;

-- The lease serializes hosted runs with a laptop using --shared-state. A lost
-- runner can be replaced after the short lease expires.
create function public.claim_crawler_state_lease(p_token uuid, p_lease_seconds integer)
returns boolean
language plpgsql
set search_path = ''
as $$
begin
  if p_token is null or p_lease_seconds is null
     or p_lease_seconds < 60 or p_lease_seconds > 900 then
    raise exception 'invalid crawler state lease';
  end if;
  update public.crawler_state_meta
     set lease_token = p_token,
         lease_expires_at = now() + p_lease_seconds * interval '1 second'
   where id = 1
     and (lease_expires_at is null or lease_expires_at <= now() or lease_token = p_token);
  return found;
end;
$$;

create function public.renew_crawler_state_lease(p_token uuid, p_lease_seconds integer)
returns boolean
language plpgsql
set search_path = ''
as $$
begin
  if p_token is null or p_lease_seconds is null
     or p_lease_seconds < 60 or p_lease_seconds > 900 then
    raise exception 'invalid crawler state lease';
  end if;
  update public.crawler_state_meta
     set lease_expires_at = now() + p_lease_seconds * interval '1 second'
   where id = 1 and lease_token = p_token and lease_expires_at > now();
  return found;
end;
$$;

create function public.release_crawler_state_lease(p_token uuid)
returns boolean
language plpgsql
set search_path = ''
as $$
begin
  update public.crawler_state_meta
     set lease_token = null, lease_expires_at = null
   where id = 1 and lease_token = p_token;
  return found;
end;
$$;

-- Publish the new generation only after every chunk has arrived. Keeping the
-- previous generation makes the current checkpoint recoverable if a new run
-- fails during upload. Orphaned/incomplete generations are pruned here.
create function public.publish_crawler_state_snapshot(
  p_token uuid,
  p_expected_snapshot uuid,
  p_snapshot_id uuid,
  p_sha256 text,
  p_compressed_bytes bigint,
  p_chunk_count integer
) returns boolean
language plpgsql
set search_path = ''
as $$
declare
  v_current uuid;
  v_count bigint;
  v_min integer;
  v_max integer;
begin
  select current_snapshot into v_current
    from public.crawler_state_meta
   where id = 1 and lease_token = p_token and lease_expires_at > now()
   for update;
  if not found then
    raise exception 'crawler state lease is not held';
  end if;
  if v_current is distinct from p_expected_snapshot then
    raise exception 'crawler state changed since it was restored';
  end if;
  if p_chunk_count < 1 or not exists (
      select 1 from public.crawler_state_snapshots s
       where s.id = p_snapshot_id and s.sha256 = p_sha256
         and s.compressed_bytes = p_compressed_bytes
         and s.chunk_count = p_chunk_count and s.published_at is null
  ) then
    raise exception 'crawler state snapshot manifest does not match';
  end if;

  select count(*), min(chunk_index), max(chunk_index)
    into v_count, v_min, v_max
    from public.crawler_state_chunks where snapshot_id = p_snapshot_id;
  if v_count <> p_chunk_count or v_min <> 0 or v_max <> p_chunk_count - 1 then
    raise exception 'crawler state snapshot chunks are incomplete';
  end if;

  update public.crawler_state_snapshots
     set published_at = now() where id = p_snapshot_id;
  update public.crawler_state_meta
     set current_snapshot = p_snapshot_id, updated_at = now()
   where id = 1;

  delete from public.crawler_state_chunks c
   where c.snapshot_id <> p_snapshot_id
     and (p_expected_snapshot is null or c.snapshot_id <> p_expected_snapshot);
  delete from public.crawler_state_snapshots s
   where s.id <> p_snapshot_id
     and (p_expected_snapshot is null or s.id <> p_expected_snapshot);
  return true;
end;
$$;

revoke all on function public.claim_crawler_state_lease(uuid, integer) from public, anon, authenticated;
revoke all on function public.renew_crawler_state_lease(uuid, integer) from public, anon, authenticated;
revoke all on function public.release_crawler_state_lease(uuid) from public, anon, authenticated;
revoke all on function public.publish_crawler_state_snapshot(uuid, uuid, uuid, text, bigint, integer)
  from public, anon, authenticated;
grant execute on function public.claim_crawler_state_lease(uuid, integer) to service_role;
grant execute on function public.renew_crawler_state_lease(uuid, integer) to service_role;
grant execute on function public.release_crawler_state_lease(uuid) to service_role;
grant execute on function public.publish_crawler_state_snapshot(uuid, uuid, uuid, text, bigint, integer)
  to service_role;
