"""The multi-user test helpers, proven on throwaway tables (Issue #157): a correctly scoped table passes,
a leaky one is caught. Runs against the Supabase emulator (CI; skipped without the binaries)."""
import os

import pytest

from watcher.devtools import cloudstack
from watcher.devtools.cloudstack import user_id_for

from .cloud_helpers import assert_cannot_touch, assert_rows_isolated

_ok, _why = cloudstack.available()
if not _ok and os.environ.get("PW_REQUIRE_CLOUDSTACK"):
    raise RuntimeError(f"PW_REQUIRE_CLOUDSTACK is set but the emulator is unavailable: {_why}")
pytestmark = pytest.mark.skipif(not _ok, reason=f"local Supabase emulator unavailable: {_why}")

ANA, BETO, STRANGER = "ana@example.com", "beto@example.com", "stranger@example.com"

SCHEMA = """
create table public.scoped_notes (
  user_id uuid not null default auth.uid(), id serial primary key, body text not null default '');
alter table public.scoped_notes enable row level security;
grant select, insert, update, delete on public.scoped_notes to authenticated;
create policy scoped_notes_own on public.scoped_notes
  for all to authenticated using (public.is_viewer() and user_id = auth.uid())
  with check (public.is_viewer() and user_id = auth.uid());

create table public.leaky_notes (
  user_id uuid not null default auth.uid(), id serial primary key, body text not null default '');
alter table public.leaky_notes enable row level security;
grant select, insert, update, delete on public.leaky_notes to authenticated;
create policy leaky_notes_any on public.leaky_notes for all to authenticated using (public.is_viewer());

grant all on public.scoped_notes, public.leaky_notes to service_role;
grant usage on all sequences in schema public to authenticated, service_role;
"""


# Session, not module (Issue #312): under check.sh's global random order a module fixture is torn
# down and rebuilt every time the order leaves and re-enters this file. Sharing it is safe:
# these tests never change the rows seeded here (their write attempts are the ones RLS must refuse).
@pytest.fixture(scope="session")
def sb():
    with cloudstack.LocalSupabase(users={ANA: "pw", BETO: "pw", STRANGER: "pw"}, serve_web=False) as stack:
        stack.psql(SCHEMA)
        stack.psql(f"insert into viewers values ('{ANA}'), ('{BETO}') on conflict do nothing;")
        for table in ("scoped_notes", "leaky_notes"):
            stack.psql(f"insert into public.{table} (user_id, body) values "
                       f"('{user_id_for(ANA)}', 'ana'), ('{user_id_for(BETO)}', 'beto');")
        yield stack


def test_user_ids_are_stable_and_distinct():
    assert user_id_for(ANA) == user_id_for(ANA.upper()) != user_id_for(BETO)


def test_a_scoped_table_passes_both_helpers(sb):
    assert_rows_isolated(sb, "scoped_notes", [ANA, BETO])
    assert_cannot_touch(sb, "scoped_notes", attacker=BETO, victim=ANA, patch={"body": "hacked"})
    assert_cannot_touch(sb, "scoped_notes", attacker=ANA, victim=BETO, patch={"body": "hacked"})


def test_a_leaky_table_is_caught(sb):
    with pytest.raises(AssertionError, match="someone else's rows"):
        assert_rows_isolated(sb, "leaky_notes", [ANA, BETO])
    with pytest.raises(AssertionError):
        assert_cannot_touch(sb, "leaky_notes", attacker=BETO, victim=ANA, patch={"body": "hacked"})


def test_a_stranger_reads_nothing_and_service_role_reads_all(sb):
    with sb.rest(STRANGER) as client:
        assert client.get("/scoped_notes").json() == []
    assert len(sb.rest().get("/scoped_notes").json()) == 2
