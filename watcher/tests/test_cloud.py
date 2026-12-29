"""Cloud copy: row-level security and laptop<->cloud sync, against the local
Supabase emulator (real Postgres + PostgREST). Skipped when the binaries
aren't installed (scripts/get-postgrest.sh + a Postgres server)."""
import os
import sqlite3
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from django.utils import timezone

from watcher.cloud import run_requests
from watcher.cloud.client import CloudClient
from watcher.cloud.state import (
    LEASE_SECONDS,
    CloudStateBusy,
    CloudStateError,
    StateLease,
    _integrity_check,
    publish_snapshot,
    restore_snapshot,
    seed,
)
from watcher.cloud.sync import pull_criteria, pull_triage, push, sync
from watcher.devtools import cloudstack
from watcher.models import Listing, ListingValuation, Observation, SearchCriteria, ValuationRun

_ok, _why = cloudstack.available()
if not _ok and os.environ.get("PW_REQUIRE_CLOUDSTACK"):  # CI: never skip silently
    raise RuntimeError(f"PW_REQUIRE_CLOUDSTACK is set but the emulator is unavailable: {_why}")
pytestmark = pytest.mark.skipif(not _ok, reason=f"local Supabase emulator unavailable: {_why}")

VIEWER = "viewer@example.com"
STRANGER = "stranger@example.com"
ANA = "ana@example.com"
TABLES = ("viewers, sites, listings, price_points, triage, runs, site_requests, sync_meta, "
          "search_criteria, run_requests, user_state, market_index, site_run_metrics")
PORTAL_OWNER = "portal-owner@example.com"
PORTAL_DIRECT = "portal-direct@example.com"
PORTAL_GROUP = "portal-group@example.com"
PORTAL_STRANGER = "portal-stranger@example.com"

PORTAL_SCHEMA = """
create table public.portal_profiles (user_id uuid primary key, role text not null);
create table public.applications (id uuid primary key, slug text not null, is_enabled boolean not null);
create table public.portal_groups (id uuid primary key, name text not null);
create table public.group_memberships (group_id uuid not null, user_id uuid not null);
create table public.user_app_access (application_id uuid not null, user_id uuid not null);
create table public.group_app_access (application_id uuid not null, group_id uuid not null);
create table public.activity_events (
  id bigint generated always as identity primary key, actor_id uuid, action text not null
);
alter table public.applications enable row level security;
grant select on public.applications to authenticated;
create or replace function public.is_portal_owner() returns boolean
  language sql stable security definer set search_path = '' as $$
    select exists (
      select 1 from public.portal_profiles p
      where p.user_id = (select auth.uid()) and p.role = 'owner'
    );
  $$;
create or replace function public.can_access_application(target_id uuid) returns boolean
  language sql stable security definer set search_path = '' as $$
    select public.is_portal_owner()
      or exists (
        select 1 from public.user_app_access a
        where a.application_id = target_id and a.user_id = (select auth.uid())
      )
      or exists (
        select 1 from public.group_app_access a
        join public.group_memberships m on m.group_id = a.group_id
        where a.application_id = target_id and m.user_id = (select auth.uid())
      );
  $$;
create policy portal_apps_read on public.applications
  for select to authenticated using (public.can_access_application(id));
"""


# Session, not module (Issue #312): under check.sh's global random order a module fixture is torn
# down and rebuilt every time the order leaves and re-enters this file. Each test still starts from
# empty tables (``sb`` below truncates them).
@pytest.fixture(scope="session")
def stack():
    with cloudstack.LocalSupabase(users={VIEWER: "pw", STRANGER: "pw", ANA: "pw"}, serve_web=False) as sb:
        yield sb


# Per test (Issue #312): these tests change grants and portal rows that the others read, so each gets
# its own stack (module scope only hid that while random order rebuilt it between them).
@pytest.fixture
def shared_stack():
    users = {
        PORTAL_OWNER: "pw",
        PORTAL_DIRECT: "pw",
        PORTAL_GROUP: "pw",
        PORTAL_STRANGER: "pw",
    }
    with cloudstack.LocalSupabase(
        users=users, serve_web=False, pre_migration_sql=PORTAL_SCHEMA,
    ) as sb:
        yield sb


@pytest.fixture
def sb(stack, settings, db):
    stack.psql(f"truncate {TABLES} restart identity cascade;")
    stack.psql("""
        truncate public.crawler_state_chunks, public.crawler_state_snapshots cascade;
        insert into public.crawler_state_meta (id) values (1)
        on conflict (id) do update
          set current_snapshot = null, lease_token = null, lease_expires_at = null;
    """)
    settings.WATCHER = {**settings.WATCHER, "VIEWER_EMAILS": [VIEWER]}
    return stack


@pytest.fixture
def cloud(sb):
    with CloudClient(url=sb.url, service_key=sb.service_key) as client:
        yield client


def _as(sb, email):
    """An httpx client acting as the web viewer signed in as ``email``."""
    return httpx.Client(base_url=f"{sb.url}/rest/v1", headers={
        "apikey": sb.anon_key, "Authorization": f"Bearer {sb.session_for(email)}"})


# -- row-level security ---------------------------------------------------------

def test_anon_key_reads_nothing(sb, cloud, match_world):
    push(cloud)
    resp = httpx.get(f"{sb.url}/rest/v1/listings", headers={"apikey": sb.anon_key})
    assert resp.status_code == 401


def test_only_listed_viewers_can_read(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        assert [r["id"] for r in v.get("/listings", params={"select": "id"}).json()] == [match_world.id]
    with _as(sb, STRANGER) as s:
        assert s.get("/listings").json() == []          # signed in, but not a viewer


def test_shared_portal_grants_gate_property_viewer_and_keep_portal_grants(shared_stack):
    sb = shared_stack
    app_id = "00000000-0000-0000-0000-000000000001"
    group_id = "00000000-0000-0000-0000-000000000002"
    sb.psql(f"""
      insert into public.applications values ('{app_id}', 'property-listing-watcher', true);
      insert into public.portal_profiles values ('{cloudstack._uuid_for(PORTAL_OWNER)}', 'owner');
      insert into public.portal_groups values ('{group_id}', 'test group');
      insert into public.user_app_access values ('{app_id}', '{cloudstack._uuid_for(PORTAL_DIRECT)}');
      insert into public.group_memberships values ('{group_id}', '{cloudstack._uuid_for(PORTAL_GROUP)}');
      insert into public.group_app_access values ('{app_id}', '{group_id}');
      insert into public.sites (id, name) values (1, 'shared project test');
    """)

    # The legacy initializer revokes public-schema table grants; the final
    # integration migration must restore them without changing the portal RLS.
    assert sb.psql(
        "select has_table_privilege('authenticated', 'public.applications', 'select')"
    ) == "t"
    assert sb.psql(
        "select has_sequence_privilege('authenticated', 'public.activity_events_id_seq', 'usage')"
    ) == "t"

    for email in (PORTAL_OWNER, PORTAL_DIRECT, PORTAL_GROUP):
        with _as(sb, email) as client:
            assert client.get("/applications", params={"select": "slug"}).json() == [
                {"slug": "property-listing-watcher"}
            ]
            assert client.get("/sites", params={"select": "id"}).json() == [{"id": 1}]

    with _as(sb, PORTAL_STRANGER) as client:
        assert client.get("/applications", params={"select": "slug"}).json() == []
        assert client.get("/sites", params={"select": "id"}).json() == []


def test_viewer_cannot_write_crawled_data(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        resp = v.patch("/listings", params={"id": f"eq.{match_world.id}"}, json={"status": "delisted"})
        assert resp.status_code in (401, 403)
        assert v.post("/viewers", json={"email": STRANGER}).status_code in (401, 403)


def test_site_requests_insert_pending_only(sb, cloud):
    push(cloud)
    with _as(sb, VIEWER) as v:
        ok = v.post("/site_requests", json={"url": "https://agency.example/"},
                    headers={"Prefer": "return=representation"})
        assert ok.status_code == 201 and ok.json()[0]["status"] == "pending"
        forged = v.post("/site_requests", json={"url": "https://x.example/", "status": "onboarded"})
        assert forged.status_code in (401, 403)
        bad = v.post("/site_requests", json={"url": "javascript:alert(1)"})
        assert bad.status_code == 400


# -- push ------------------------------------------------------------------------

def test_push_copies_matches_with_derived_fields(sb, cloud, match_world):
    report = push(cloud)
    assert report.pushed["listings"] == 1 and report.pushed["sites"] == 1
    with _as(sb, VIEWER) as v:
        [row] = v.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["is_match"] is True
    assert row["searches"] == ["vu"]
    assert Decimal(str(row["usd_price"])) == Decimal("60000")
    assert row["address_block"] == "Calle Falsa 123"


def test_push_copies_only_normalized_latest_observation_facts(sb, cloud, match_world):
    observation = match_world.observations.get()
    observation.expensas_ars = Decimal("125000.50")
    observation.age_years = 0
    observation.garage = False
    observation.balcony = None
    observation.apto_credito = True
    observation.amenities = ["elevator", "sum"]
    observation.covered_m2 = Decimal("42.50")
    observation.total_m2 = Decimal("47")
    observation.attribute_sources = {
        "garage": "structured", "apto_credito": "description",
        "expensas_ars": "structured",
    }
    observation.main_photo_url = "https://images.example.test/photo.jpg"
    observation.save()

    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()

    assert Decimal(str(row["expensas_ars"])) == Decimal("125000.50")
    assert row["age_years"] == 0 and row["garage"] is False and row["balcony"] is None
    assert row["apto_credito"] is True and row["amenities"] == ["elevator", "sum"]
    assert Decimal(str(row["covered_m2"])) == Decimal("42.50")
    assert Decimal(str(row["total_m2"])) == Decimal("47")
    assert row["attribute_sources"] == observation.attribute_sources
    assert "main_photo_url" not in row and "description" not in row and "contact" not in row


def test_push_carries_the_property_id_the_identity_model_set(sb, cloud, match_world):
    """Issue #232: listings of one Property share property_id, so the viewer shows one card."""
    from watcher.models import Property
    prop = Property.objects.create()
    Listing.objects.filter(pk=match_world.pk).update(property=prop)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["property_id"] == prop.pk


def test_push_carries_true_market_start_and_relisted(sb, cloud, match_world):
    """Issue #232: a relist keeps the unit's first appearance; the viewer counts days from it."""
    from datetime import timedelta

    from django.utils import timezone

    from watcher.identity.resolve import resolve
    now = timezone.now()
    Listing.objects.filter(pk=match_world.pk).update(first_seen=now - timedelta(days=2))
    old = Listing.objects.create(site=match_world.site, publication_id="old", canonical_url="https://x/old",
                                 operation_type=match_world.operation_type, property_type=match_world.property_type,
                                 neighborhood=match_world.neighborhood, address_block=match_world.address_block,
                                 source_agency=match_world.source_agency, status="delisted",
                                 first_seen=now - timedelta(days=50), last_seen=now - timedelta(days=4))
    o = match_world.observations.get()
    Observation.objects.create(listing=old, native_price=o.native_price, native_currency=o.native_currency,
                               total_m2=o.total_m2, covered_m2=o.covered_m2, surface_kind=o.surface_kind, rooms=o.rooms)
    resolve()
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["relisted"] is True
    from django.utils.dateparse import parse_datetime
    assert parse_datetime(row["market_since"]) == old.first_seen


def test_estimates_reach_the_viewer_only_when_the_model_passed_its_gate(sb, cloud, match_world):
    """Issue #233: a model that failed its backtest shows nothing."""
    failed = ValuationRun.objects.create(rows=500, passed=False, note="coverage 60%")
    ListingValuation.objects.create(listing=match_world, run=failed, estimate_usd=70000, low_usd=60000,
                                    high_usd=80000)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["estimate_usd"] is None and row["estimate_low_usd"] is None

    passed = ValuationRun.objects.create(rows=500, passed=True)
    ListingValuation.objects.filter(listing=match_world).update(run=passed)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert (row["estimate_low_usd"], row["estimate_usd"], row["estimate_high_usd"]) == (60000, 70000, 80000)


def test_push_carries_where_the_barrio_comes_from(sb, cloud, match_world):
    """Issue #224: the viewer marks a barrio inferred from the street block."""
    Listing.objects.filter(pk=match_world.pk).update(neighborhood_source="inferred")
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["neighborhood_source"] == "inferred"


def test_push_carries_the_coordinates_and_listings_near_finds_by_distance(sb, cloud, match_world):
    """Issue #224: lat/lon reach the cloud; listings_near measures real distance, nearest first."""
    # Plaza Italia, Palermo (-34.5809, -58.4204); the listing is ~220 m away, a second one ~2 km away.
    Listing.objects.filter(pk=match_world.pk).update(lat=-34.5829, lon=-58.4204)
    push(cloud)
    far = match_world.id + 1000
    sb.psql(f"insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, status, "
            f"first_seen, lat, lon) values ({far}, (select min(id) from sites), 'far', 'Belgrano', 'Departamento', "
            f"'Lejos 1', 'active', now(), -34.5629, -58.4604), "
            f"({far + 1}, (select min(id) from sites), 'nocoords', 'X', 'Departamento', 'Sin 1', 'active', now(), null, null), "
            f"({far + 2}, (select min(id) from sites), 'gone', 'X', 'Departamento', 'Gone 1', 'delisted', now(), -34.5810, -58.4204)")
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
        assert (row["lat"], row["lon"]) == (-34.5829, -58.4204)
        near = viewer.post("/rpc/listings_near", json={"p_lat": -34.5809, "p_lon": -58.4204, "p_meters": 500}).json()
        assert [r["id"] for r in near] == [match_world.id]                      # the far one, the unlocated and the delisted are out
        assert 200 < near[0]["distance_m"] < 240
        wide = viewer.post("/rpc/listings_near", json={"p_lat": -34.5809, "p_lon": -58.4204, "p_meters": 5000}).json()
        assert [r["id"] for r in wide] == [match_world.id, far]                 # nearest first
        assert 4000 < wide[1]["distance_m"] < 4500
        assert len(viewer.post("/rpc/listings_near", json={"p_lat": -34.5809, "p_lon": -58.4204,
                                                           "p_meters": 5000, "p_limit": 1}).json()) == 1
    anon = httpx.post(f"{sb.url}/rest/v1/rpc/listings_near", json={"p_lat": 0, "p_lon": 0},
                      headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403)


def test_site_run_metrics_reach_admins_only(sb, cloud, match_world):
    """Issue #225: per-site run metrics are operations data: the owner (admin) reads them, a member does not."""
    from watcher.models import SiteRun, WatchRun

    run = WatchRun.objects.create(status=WatchRun.Status.OK)
    SiteRun.objects.create(
        run=run, site=match_world.site, site_name="Hakim", outcome=SiteRun.Outcome.OK, pages_fetched=3,
        requests_attempted=4, retry_count=1, duration_seconds=12.345, seen=40, new_count=2, price_changes=1,
        quality_verdict="suspect",
        quality_metrics={"valid_count": 38, "price_coverage": 0.9, "area_coverage": 0.8, "location_coverage": 1.0,
                         "type_coverage": 0.95, "http_errors": 2})
    push(cloud)
    sb.psql(f"insert into viewers values ('{ANA}') on conflict do nothing;")
    # sb truncates site_run_metrics per test, just like the other session-stack tables.
    mine = {"site_name": "eq.Hakim", "duration_s": "eq.12.35", "valid": "eq.38"}
    with _as(sb, VIEWER) as owner:
        [row] = owner.get("/site_run_metrics", params=mine).json()
    assert (row["site_name"], row["outcome"], row["verdict"]) == ("Hakim", "ok", "suspect")
    assert (row["pages"], row["requests"], row["retries"], row["http_errors"], row["seen"], row["valid"]) == (3, 4, 1, 2, 40, 38)
    assert float(row["duration_s"]) == 12.35 and float(row["price_cov"]) == 0.9 and float(row["type_cov"]) == 0.95
    with _as(sb, ANA) as member:
        assert member.get("/site_run_metrics", params=mine).json() == []
    with _as(sb, STRANGER) as stranger:
        assert stranger.get("/site_run_metrics", params=mine).json() == []
    push(cloud)                                                          # idempotent
    assert sb.psql("select count(*) from site_run_metrics where site_name = 'Hakim' and duration_s = 12.35 "
                   "and valid = 38") == "1"


def test_a_project_without_the_site_metrics_table_still_syncs_the_rest(match_world):
    from watcher.cloud.sync import SyncReport, _push_site_run_metrics
    from watcher.models import SiteRun, WatchRun

    SiteRun.objects.create(run=WatchRun.objects.create(status=WatchRun.Status.OK), site=match_world.site,
                           site_name="Hakim", outcome=SiteRun.Outcome.OK)
    # Schema mutation needs its own cluster: the session fixture is reused by other tests.
    with cloudstack.LocalSupabase(users={VIEWER: "pw", STRANGER: "pw", ANA: "pw"}, serve_web=False) as isolated:
        isolated.psql("alter table public.site_run_metrics rename to site_run_metrics_later;")
        report = SyncReport()
        with CloudClient(isolated.url, isolated.service_key) as client:
            assert _push_site_run_metrics(client, report) == 0
        assert any("20261018000000_site_run_metrics.sql" in w for w in report.warnings)


def test_push_carries_agency_behaviour_and_drops_agencies_that_fell_under_the_minimum(sb, cloud, match_world, monkeypatch):
    """Issue #235: the per-agency price behaviour reaches the cloud; viewers read it, anon cannot."""
    rows = [{"agency": "Hakim", "listings": 20, "cut_share": 0.5, "first_cut_days_median": 20.0,
             "total_move_pct_median": -5.0},
            {"agency": "Old", "listings": 12, "cut_share": 0.1, "first_cut_days_median": None,
             "total_move_pct_median": None}]
    monkeypatch.setattr("watcher.market.agency.agency_behavior", lambda now=None: rows)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        got = {r["agency"]: r for r in viewer.get("/agency_behavior").json()}
        assert set(got) == {"Hakim", "Old"} and got["Hakim"]["first_cut_days_median"] == 20
        assert got["Old"]["total_move_pct_median"] is None
    rows.pop()                                                       # "Old" dropped under the minimum
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        assert [r["agency"] for r in viewer.get("/agency_behavior").json()] == ["Hakim"]
    with _as(sb, STRANGER) as stranger:
        assert stranger.get("/agency_behavior").json() == []
    anon = httpx.get(f"{sb.url}/rest/v1/agency_behavior", headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403) or anon.json() == []


def test_push_carries_the_latest_fx_quote_of_each_kind(sb, cloud, match_world):
    """Issue #237: the cost card's pesos come from the laptop's newest quote per kind; viewers read it, anon cannot."""
    from datetime import date

    from watcher.models import FxDaily

    FxDaily.objects.create(date=date(2026, 10, 20), kind="mep", buy=1180, sell=1200, source="old")
    FxDaily.objects.create(date=date(2026, 10, 23), kind="mep", buy=1210, sell=1230, source="dolarapi")
    FxDaily.objects.create(date=date(2026, 10, 23), kind="oficial", buy=990, sell=1030, source="dolarapi")
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        got = {r["kind"]: r for r in viewer.get("/fx_latest").json() if r["kind"] != "uva"}   # UVA: its own test
    assert set(got) == {"mep", "oficial"}
    assert got["mep"]["day"] == "2026-10-23" and float(got["mep"]["sell"]) == 1230
    FxDaily.objects.create(date=date(2026, 10, 24), kind="mep", buy=1220, sell=1240, source="dolarapi")
    push(cloud)                                                          # one row per kind, replaced
    assert sb.psql("select count(*) || ' ' || max(day) from fx_latest where kind = 'mep'") == "1 2026-10-24"
    with _as(sb, STRANGER) as stranger:
        assert stranger.get("/fx_latest").json() == []
    anon = httpx.get(f"{sb.url}/rest/v1/fx_latest", headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403) or anon.json() == []


def test_the_uva_rides_in_fx_latest_and_a_project_without_its_migration_still_gets_the_dollar(sb, cloud, db):
    """Issue #237: the newest UVA value is the 'uva' row; before 20261025000000 the check refuses that kind,
    and only the UVA is lost (with a note)."""
    from datetime import date

    from watcher.cloud.sync import SyncReport, _push_fx
    from watcher.models import FxDaily, UvaDaily

    FxDaily.objects.create(date=date(2026, 10, 23), kind="mep", buy=1210, sell=1230, source="dolarapi")
    UvaDaily.objects.create(date=date(2026, 10, 22), value="1630.12")
    UvaDaily.objects.create(date=date(2026, 10, 24), value="1632.65")
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        got = {r["kind"]: r for r in viewer.get("/fx_latest").json()}
    assert got["uva"]["day"] == "2026-10-24" and float(got["uva"]["sell"]) == 1632.65 and "mep" in got
    sb.psql("delete from fx_latest where kind = 'uva'")                  # the shared stack: leave no UVA behind
    with cloudstack.LocalSupabase(users={VIEWER: "pw"}, serve_web=False) as isolated:
        isolated.psql("alter table public.fx_latest drop constraint fx_latest_kind_check;"
                      "alter table public.fx_latest add constraint fx_latest_kind_check "
                      "check (kind in ('oficial', 'mep', 'blue'));")
        report = SyncReport()
        with CloudClient(isolated.url, isolated.service_key) as client:
            assert _push_fx(client, report) == 1
        assert isolated.psql("select string_agg(kind, ',') from fx_latest") == "mep"
        assert any("20261025000000_fx_latest_uva.sql" in w for w in report.warnings)


def test_a_project_without_the_fx_table_still_syncs_the_rest(db):
    from datetime import date

    from watcher.cloud.sync import SyncReport, _push_fx
    from watcher.models import FxDaily

    FxDaily.objects.create(date=date(2026, 10, 23), kind="mep", buy=1210, sell=1230, source="dolarapi")
    with cloudstack.LocalSupabase(users={VIEWER: "pw"}, serve_web=False) as isolated:
        isolated.psql("alter table public.fx_latest rename to fx_latest_later;")
        report = SyncReport()
        with CloudClient(isolated.url, isolated.service_key) as client:
            assert _push_fx(client, report) == 0
        assert any("20261024000000_fx_latest.sql" in w for w in report.warnings)


def test_push_carries_what_is_near_a_listing(sb, cloud, match_world):
    """Issue #236: the nearest subte/tren/metrobús/park columns reach the cloud; a listing with none has nulls."""
    from watcher.models import ListingPlaces

    ListingPlaces.objects.create(listing=match_world, lat=-34.5809, lon=-58.4204, subte_m=93, subte_name="Plaza Italia (D)",
                                 tren_m=628, tren_name="Palermo", metrobus_m=671, park_m=13, park_name="Hudson", park_ha=1.0)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert (row["subte_m"], row["subte_name"], row["tren_m"], row["metrobus_m"]) == (93, "Plaza Italia (D)", 628, 671)
    assert (row["park_m"], row["park_name"], row["park_ha"]) == (13, "Hudson", 1.0)
    ListingPlaces.objects.all().delete()
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["subte_m"] is None and row["park_name"] == ""


def test_a_person_who_is_not_a_viewer_finds_nothing_near(sb, cloud, match_world):
    Listing.objects.filter(pk=match_world.pk).update(lat=-34.5829, lon=-58.4204)
    push(cloud)
    with _as(sb, STRANGER) as s:
        assert s.post("/rpc/listings_near", json={"p_lat": -34.5809, "p_lon": -58.4204, "p_meters": 500}).json() == []


def test_price_points_are_incremental(sb, cloud, match_world):
    push(cloud)
    Observation.objects.create(listing=match_world, native_price=Decimal("55000"),
                               native_currency="USD", total_m2=Decimal("47"), surface_kind="total")
    report = push(cloud)
    assert report.pushed["price_points"] == 2             # only the touched listing, both points
    with _as(sb, VIEWER) as v:
        prices = [r["price"] for r in v.get("/price_points", params={"order": "at"}).json()]
    assert [Decimal(str(p)) for p in prices] == [Decimal("60000"), Decimal("55000")]


def test_viewers_synced_from_settings(sb, cloud):
    push(cloud)
    assert sb.psql("select email from viewers") == VIEWER


# -- triage both ways ---------------------------------------------------------------

def test_web_triage_is_pulled_to_the_laptop(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        resp = v.post("/triage", json={"listing_id": match_world.id, "seen": True, "note": "from phone"})
        assert resp.status_code == 201
    report = pull_triage(cloud)
    match_world.refresh_from_db()
    assert report.applied_triage == 1
    assert match_world.seen is True and match_world.note == "from phone"
    # A second pull is a no-op (watermark).
    assert pull_triage(cloud).pulled_triage == 0


def test_local_newer_triage_wins_and_is_pushed(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        v.post("/triage", json={"listing_id": match_world.id, "note": "old web note"})
    # The laptop edits after the web did.
    Listing.objects.filter(pk=match_world.pk).update(
        note="newer laptop note", triage_updated_at=timezone.now() + timedelta(seconds=5))
    sync(cloud)
    match_world.refresh_from_db()
    assert match_world.note == "newer laptop note"
    with _as(sb, VIEWER) as v:
        [row] = v.get("/triage").json()
    assert row["note"] == "newer laptop note"


def test_dismiss_from_web_hides_locally(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        v.post("/triage", json={"listing_id": match_world.id,
                                "dismissed_at": timezone.now().isoformat()})
    pull_triage(cloud)
    match_world.refresh_from_db()
    assert match_world.dismissed_at is not None


# -- site requests (web -> laptop) ------------------------------------------------------

def _request(sb, url):
    sb.psql(f"insert into viewers values ('{VIEWER}') on conflict do nothing;")
    with _as(sb, VIEWER) as v:
        assert v.post("/site_requests", json={"url": url}).status_code == 201


def _fake_triage(bucket):
    from watcher.services.roster_triage import TriageOutcome

    def triage(url, fetcher, cmd=None):
        return TriageOutcome(url=url, name="nueva.com.ar", base_url=url, bucket=bucket,
                             platform="tokko" if bucket == "approved" else "other",
                             reason=f"fake {bucket}", listing_count=12, complete=True)
    return triage


class _NoFetch:
    def close(self):
        pass


@pytest.mark.parametrize("bucket, status", [("approved", "onboarded"), ("needs_review", "needs_review"),
                                            ("rejected", "rejected")])
def test_site_request_outcomes(sb, cloud, bucket, status):
    from watcher.cloud.site_requests import process_site_requests
    from watcher.models import RosterCandidate, Site

    _request(sb, "https://www.nueva.com.ar/")
    report = process_site_requests(cloud, fetcher=_NoFetch(), triage=_fake_triage(bucket),
                                   is_private=lambda url: False)
    assert [s for _, s, _ in report.processed] == [status]
    assert sb.psql("select status from site_requests") == status
    assert RosterCandidate.objects.get().status == bucket          # visible on the laptop too
    assert Site.objects.filter(enabled=True).exists() == (bucket == "approved")
    if bucket == "approved":
        assert sb.psql("select site_id is not null from site_requests") == "t"


def test_site_request_for_known_site_is_onboarded_without_crawl(sb, cloud, match_world):
    from watcher.cloud.site_requests import process_site_requests

    _request(sb, "https://x/")                                      # match_world's site
    boom = lambda *a, **k: pytest.fail("must not crawl a known site")  # noqa: E731
    report = process_site_requests(cloud, fetcher=_NoFetch(), triage=boom, is_private=lambda url: False)
    assert report.processed[0][1] == "onboarded"


def test_site_request_errors_are_isolated(sb, cloud):
    from watcher.cloud.site_requests import process_site_requests

    _request(sb, "https://a.example/")
    _request(sb, "https://b.example/")

    def flaky(url, fetcher, cmd=None):
        if "a.example" in url:
            raise RuntimeError("boom")
        return _fake_triage("rejected")(url, fetcher)

    report = process_site_requests(cloud, fetcher=_NoFetch(), triage=flaky, is_private=lambda url: False)
    assert [s for _, s, _ in report.processed] == ["error", "rejected"]


# -- cycle + cloud_check ----------------------------------------------------------------

@pytest.fixture
def configured(sb, settings):
    settings.WATCHER = {**settings.WATCHER, "SUPABASE_URL": sb.url, "SUPABASE_SERVICE_KEY": sb.service_key,
                        "VIEWER_EMAILS": [VIEWER]}
    return sb


def test_cycle_pulls_crawls_and_pushes(configured, match_world, monkeypatch):
    from django.core.management import call_command

    from watcher.management.commands import run_watch as rw
    from watcher.services.ingest import RunReport

    class _F:
        def close(self):
            pass
    monkeypatch.setattr(rw, "build_fetcher", _F)
    monkeypatch.setattr(rw, "ingest_site", lambda site, **kw: RunReport(site=site, complete=True, seen=1))
    call_command("cycle", "--trigger", "scheduled")
    assert configured.psql("select count(*) from listings") == "1"
    assert configured.psql("select trigger from runs") == "scheduled"


def test_a_scheduled_cycle_covers_a_pending_run_request_and_the_pollers_cycle_does_not(configured, match_world,
                                                                                       monkeypatch):
    """Issue #362: a request left pending (poll task down) is closed by the next cycle that crawled and pushed;
    the poller's own cycle (trigger manual) reports on the request it claimed, so it closes nothing."""
    from io import StringIO

    from django.core.management import call_command

    from watcher.management.commands import run_watch as rw
    from watcher.services.ingest import RunReport

    class _F:
        def close(self):
            pass
    monkeypatch.setattr(rw, "build_fetcher", _F)
    monkeypatch.setattr(rw, "ingest_site", lambda site, **kw: RunReport(site=site, complete=True, seen=1))
    configured.psql("insert into run_requests (status, requested_at) values ('pending', now() - interval '1 hour')")
    call_command("cycle", "--trigger", "manual", stdout=StringIO())
    assert configured.psql("select status from run_requests") == "pending"
    out = StringIO()
    call_command("cycle", "--trigger", "scheduled", stdout=out)
    assert "1 pending run request(s) covered by this run" in out.getvalue()
    assert configured.psql("select status || ' ' || (finished_at is not null)::text from run_requests") == "done true"
    assert configured.psql("select result from run_requests").startswith("Covered by a scheduled run. | ")
    configured.psql("delete from run_requests")


def test_cycle_without_cloud_config_still_crawls(settings, db, monkeypatch):
    from django.core.management import call_command

    from watcher.models import WatchRun
    settings.WATCHER = {**settings.WATCHER, "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": ""}
    call_command("cycle")
    assert WatchRun.objects.count() == 1


def test_cloud_check_passes_when_configured(configured):
    from io import StringIO

    from django.core.management import call_command
    out = StringIO()
    call_command("cloud_check", stdout=out)
    assert "Cloud setup looks good" in out.getvalue()


def test_cloud_check_flags_anon_key(configured, settings):
    from django.core.management import CommandError, call_command
    settings.WATCHER = {**settings.WATCHER, "SUPABASE_SERVICE_KEY": configured.anon_key}
    with pytest.raises(CommandError):
        call_command("cloud_check", stdout=__import__("io").StringIO())


def _write_state(path, value):
    with sqlite3.connect(path) as db:
        db.execute("create table state_probe (value text not null)")
        db.execute("insert into state_probe values (?)", [value])


def _read_state(path):
    with sqlite3.connect(path) as db:
        return db.execute("select value from state_probe").fetchone()[0]


def test_shared_state_lease_serializes_cycles(sb, cloud):
    first_token, second_token = "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
    with StateLease(cloud, token=first_token) as lease:
        lease.assert_owned()
        lease.renew_now()
        assert cloud.rpc("claim_crawler_state_lease", {
            "p_token": second_token, "p_lease_seconds": 300,
        }) is False
    assert cloud.rpc("claim_crawler_state_lease", {
        "p_token": second_token, "p_lease_seconds": 300,
    }) is True
    assert cloud.rpc("release_crawler_state_lease", {"p_token": second_token}) is True


def test_shared_state_lease_stops_after_long_pause(sb, cloud):
    with StateLease(cloud) as lease:
        lease._last_renewed -= LEASE_SECONDS
        with pytest.raises(CloudStateBusy, match="lease was lost"):
            lease.assert_owned()


def test_fetcher_checks_shared_lease_before_network_request(sb, settings):
    from watcher.fetch.fetcher import Fetcher

    def lease_lost():
        raise CloudStateBusy("lease lost")

    settings.WATCHER = {**settings.WATCHER, "STATE_LEASE_CHECK": lease_lost}
    fetcher = Fetcher("test-agent", delay_seconds=0, max_retries=1)
    try:
        with pytest.raises(CloudStateBusy, match="lease lost"):
            fetcher.get("https://example.invalid/")
    finally:
        fetcher.close()


def test_shared_state_seed_restore_and_publish_keeps_previous(sb, cloud, tmp_path):
    source = tmp_path / "source.sqlite3"
    _write_state(source, "from laptop")

    with StateLease(cloud) as lease:
        first = seed(cloud, lease, source=source)
    with pytest.raises(CloudStateError, match="already exists"):
        with StateLease(cloud) as lease:
            seed(cloud, lease, source=source)

    _write_next_state(source, "after hosted cycle")
    with StateLease(cloud) as lease:
        second = publish_snapshot(cloud, lease, source, expected_snapshot=first["id"])
    manifests = cloud.select("crawler_state_snapshots", {"select": "id,published_at"})
    assert {row["id"] for row in manifests} == {first["id"], second["id"]}
    assert all(row["published_at"] for row in manifests)

    destination = tmp_path / "hosted.sqlite3"
    _write_state(destination, "empty runner")
    with StateLease(cloud) as lease:
        restored = restore_snapshot(cloud, lease, destination=destination)
    assert restored["id"] == second["id"]
    assert _read_state(destination) == "after hosted cycle"


def test_integrity_check_closes_sqlite_connection(monkeypatch, tmp_path):
    class Cursor:
        def fetchone(self):
            return ("ok",)

    class Connection:
        closed = False

        def execute(self, _query):
            return Cursor()

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr("watcher.cloud.state.sqlite3.connect", lambda *args, **kwargs: connection)

    _integrity_check(tmp_path / "restored.sqlite3")

    assert connection.closed


def _write_next_state(path, value):
    with sqlite3.connect(path) as db:
        db.execute("update state_probe set value = ?", [value])


def test_corrupt_checkpoint_does_not_replace_local_state(sb, cloud, tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _write_state(source, "valid remote state")
    _write_state(destination, "preserve local state")
    with StateLease(cloud) as lease:
        manifest = seed(cloud, lease, source=source)

    chunk = cloud.select("crawler_state_chunks", {
        "select": "payload", "snapshot_id": f"eq.{manifest['id']}", "chunk_index": "eq.0",
    })[0]
    corrupt_payload = ("A" if not chunk["payload"].startswith("A") else "B") + chunk["payload"][1:]
    cloud.update("crawler_state_chunks", {
        "snapshot_id": f"eq.{manifest['id']}", "chunk_index": "eq.0",
    }, {"payload": corrupt_payload})
    with pytest.raises(CloudStateError, match="checksum"):
        with StateLease(cloud) as lease:
            restore_snapshot(cloud, lease, destination=destination)
    assert _read_state(destination) == "preserve local state"


def test_incomplete_checkpoint_does_not_replace_local_state(sb, cloud, tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _write_state(source, "valid remote state")
    _write_state(destination, "preserve local state")
    with StateLease(cloud) as lease:
        manifest = seed(cloud, lease, source=source)

    cloud.delete("crawler_state_chunks", {
        "snapshot_id": f"eq.{manifest['id']}", "chunk_index": "eq.0",
    })
    with pytest.raises(CloudStateError, match="missing|incomplete"):
        with StateLease(cloud) as lease:
            restore_snapshot(cloud, lease, destination=destination)
    assert _read_state(destination) == "preserve local state"


def test_shared_cycle_restores_checkpoint_before_processing(configured, tmp_path):
    source = tmp_path / "laptop.sqlite3"
    hosted = tmp_path / "hosted.sqlite3"
    env = {
        **os.environ,
        "PW_DB_PATH": str(source),
        "PW_CRAWL_LOCK": str(tmp_path / "crawl.lock"),
        "PW_SUPABASE_URL": configured.url,
        "PW_SUPABASE_SERVICE_KEY": configured.service_key,
        "PW_VIEWER_EMAILS": VIEWER,
        "PW_NOTIFIER": "none",
        "PW_SHARED_STATE": "1",
    }

    def manage(db_path, *args):
        subprocess.run(
            [sys.executable, "manage.py", *args], cwd=Path(__file__).resolve().parents[2],
            env={**env, "PW_DB_PATH": str(db_path)}, check=True, capture_output=True, text=True, timeout=90,
        )

    manage(source, "migrate", "--noinput")
    manage(source, "shell", "-c", (
        "from watcher.models import SearchCriteria; "
        "SearchCriteria.objects.create(name='checkpoint marker')"
    ))
    manage(source, "cloud_state", "seed")
    with CloudClient(url=configured.url, service_key=configured.service_key) as cloud:
        first_snapshot = cloud.select("crawler_state_meta", {
            "select": "current_snapshot", "id": "eq.1",
        })[0]["current_snapshot"]
        manage(hosted, "cycle", "--shared-state", "--no-crawl", "--trigger", "manual")

        assert configured.psql("select count(*) from search_criteria where name = 'checkpoint marker'") == "1"
        next_snapshot = cloud.select("crawler_state_meta", {
            "select": "current_snapshot", "id": "eq.1",
        })[0]["current_snapshot"]
        assert next_snapshot != first_snapshot
        assert configured.psql("select count(*) from runs") == "0"


def test_private_network_request_is_rejected_without_crawl(sb, cloud):
    from watcher.cloud.site_requests import _private_host, process_site_requests

    _request(sb, "http://192.168.1.1/")
    boom = lambda *a, **k: pytest.fail("must not crawl a private address")  # noqa: E731
    report = process_site_requests(cloud, fetcher=_NoFetch(), triage=boom)
    assert report.processed[0][1] == "rejected"
    assert _private_host("https://localhost/")
    public = lambda host, port: [(None, None, None, None, ("190.210.1.1", 0))]  # noqa: E731
    assert not _private_host("https://agency.com.ar/", resolve=public)


def test_stale_processing_request_is_retried(sb, cloud):
    from watcher.cloud.site_requests import process_site_requests

    _request(sb, "https://c.example/")
    sb.psql("update site_requests set status = 'processing', updated_at = now() - interval '3 hours';",
            claims={"role": "service_role"})  # as the laptop: the trigger keeps its timestamp
    report = process_site_requests(cloud, fetcher=_NoFetch(), triage=_fake_triage("rejected"),
                                   is_private=lambda url: False)
    assert [s for _, s, _ in report.processed] == ["rejected"]


# -- approve / reject from the web ----------------------------------------------------

def _needs_review_request(sb, url="https://nueva.com.ar/"):
    _request(sb, url)
    sb.psql("update site_requests set status = 'needs_review';", claims={"role": "service_role"})
    return int(sb.psql("select id from site_requests order by id desc limit 1"))


def test_viewer_can_only_record_a_decision_on_needs_review(sb, cloud):
    req = _needs_review_request(sb)
    with _as(sb, VIEWER) as v:
        ok = v.patch("/site_requests", params={"id": f"eq.{req}"}, json={"decision": "approve"})
        assert ok.status_code == 204
        forged = v.patch("/site_requests", params={"id": f"eq.{req}"}, json={"status": "onboarded"})
        assert forged.status_code in (401, 403)
    assert sb.psql(f"select decision || '/' || status from site_requests where id = {req}") == "approve/needs_review"
    _request(sb, "https://pending.example/")
    with _as(sb, VIEWER) as v:
        v.patch("/site_requests", params={"status": "eq.pending"}, json={"decision": "approve"})
    assert sb.psql("select count(*) from site_requests where status = 'pending' and decision is not null") == "0"


@pytest.mark.parametrize("decision, status", [("approve", "onboarded"), ("reject", "rejected")])
def test_laptop_applies_web_decisions(sb, cloud, decision, status, monkeypatch):
    from watcher.cloud.site_requests import process_site_requests
    from watcher.models import RosterCandidate, Site
    from watcher.services import roster_triage

    req = _needs_review_request(sb)
    cand = RosterCandidate.objects.create(url="https://nueva.com.ar",
                                          status=RosterCandidate.Status.NEEDS_REVIEW)
    with _as(sb, VIEWER) as v:
        v.patch("/site_requests", params={"id": f"eq.{req}"}, json={"decision": decision})

    def fake_approve(candidate):
        site = Site.objects.create(name="Nueva", base_url="https://nueva.com.ar", platform="other")
        candidate.site = site
        candidate.status = RosterCandidate.Status.APPROVED
        candidate.save()
        return True, "re-checked: 9 listings"

    monkeypatch.setattr(roster_triage, "log_rejections_to_github", lambda *a, **k: 0)  # never post from tests
    report = process_site_requests(cloud, fetcher=_NoFetch(), approve=fake_approve)
    assert report.processed[0][1] == status
    row = sb.psql(f"select status || '/' || coalesce(decision, '-') from site_requests where id = {req}")
    assert row == f"{status}/-"                      # decision consumed
    cand.refresh_from_db()
    assert cand.status == ("approved" if decision == "approve" else "rejected")


# -- roster candidates published to the web ----------------------------------------

def test_roster_candidates_are_published_once(sb, cloud):
    from watcher.cloud.sync import push
    from watcher.models import RosterCandidate

    RosterCandidate.objects.create(url="https://sweep.com.ar", reason="Only 3 listings; partial?",
                                   status=RosterCandidate.Status.NEEDS_REVIEW)
    RosterCandidate.objects.create(url="https://done.com.ar", status=RosterCandidate.Status.REJECTED)
    _needs_review_request(sb, "https://www.web-asked.com.ar/")    # already on the web
    RosterCandidate.objects.create(url="https://web-asked.com.ar", status=RosterCandidate.Status.NEEDS_REVIEW)
    assert push(cloud).pushed["candidates"] == 1
    push(cloud)                                                     # idempotent
    rows = sb.psql("select url || '|' || source || '|' || status || '|' || result from site_requests "
                   "order by id")
    assert rows.splitlines() == ["https://www.web-asked.com.ar/|web|needs_review|",
                                 "https://sweep.com.ar|roster|needs_review|Only 3 listings; partial?"]


def test_viewer_cannot_forge_a_roster_request(sb, cloud):
    with _as(sb, VIEWER) as v:
        r = v.post("/site_requests", json={"url": "https://x.com.ar/", "source": "roster"})
    assert r.status_code in (401, 403)


@pytest.mark.parametrize("local, status", [("approved", "onboarded"), ("rejected", "rejected")])
def test_decision_on_the_laptop_closes_the_web_request(sb, cloud, local, status):
    from watcher.cloud.sync import push
    from watcher.models import RosterCandidate, Site

    req = _needs_review_request(sb)
    site = Site.objects.create(name="Nueva", base_url="https://nueva.com.ar", platform="other")
    RosterCandidate.objects.create(url="https://nueva.com.ar", status=local, reason="Checked by hand",
                                   site=site if local == "approved" else None)
    push(cloud)
    row = sb.psql(f"select status || '|' || coalesce(site_id::text, '-') from site_requests where id = {req}")
    assert row == f"{status}|{site.id if local == 'approved' else '-'}"


def test_web_decision_on_a_candidate_already_decided_locally(sb, cloud, monkeypatch):
    from watcher.cloud.site_requests import process_site_requests
    from watcher.models import RosterCandidate

    req = _needs_review_request(sb)
    RosterCandidate.objects.create(url="https://nueva.com.ar", status=RosterCandidate.Status.REJECTED,
                                   reason="Rentals only")
    with _as(sb, VIEWER) as v:
        v.patch("/site_requests", params={"id": f"eq.{req}"}, json={"decision": "approve"})

    def never(*a, **k):
        raise AssertionError("must not re-check a candidate decided on the laptop")

    process_site_requests(cloud, fetcher=_NoFetch(), approve=never)
    assert sb.psql(f"select status || '|' || result from site_requests where id = {req}") == "rejected|Rentals only"


# -- repair proposals decided on the web -------------------------------------------

def _proposal():
    from watcher.models import ConfigProposal, Platform, Site, SiteHealth
    site = Site.objects.create(name="Rota", base_url="https://rota.com.ar", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=True)
    return ConfigProposal.objects.create(site=site, spec={"card_selector": "div.card", "fields": {}},
                                         listings=9, with_price=8, known=6, found_again=6)


def test_viewer_can_only_decide_on_a_pending_proposal(sb, cloud):
    from watcher.cloud.sync import push
    p = _proposal()
    push(cloud)
    with _as(sb, VIEWER) as v:
        assert v.patch("/config_proposals", params={"id": f"eq.{p.id}"},
                       json={"decision": "apply"}).status_code == 204
        forged = v.patch("/config_proposals", params={"id": f"eq.{p.id}"}, json={"status": "applied"})
        assert forged.status_code in (401, 403)
    sb.psql(f"update config_proposals set status = 'dismissed' where id = {p.id};",
            claims={"role": "service_role"})
    with _as(sb, VIEWER) as v:
        v.patch("/config_proposals", params={"id": f"eq.{p.id}"}, json={"decision": "dismiss"})
    assert sb.psql(f"select decision from config_proposals where id = {p.id}") == "apply"


@pytest.mark.parametrize("decision, status, paused", [("apply", "applied", False),
                                                       ("dismiss", "dismissed", True)])
def test_laptop_carries_out_web_proposal_decisions(sb, cloud, decision, status, paused):
    from watcher.cloud.sync import SyncReport, pull, push
    from watcher.models import SiteHealth
    p = _proposal()
    push(cloud)
    with _as(sb, VIEWER) as v:
        v.patch("/config_proposals", params={"id": f"eq.{p.id}"}, json={"decision": decision})
    report = pull(cloud, SyncReport())
    assert len(report.repairs) == 1 and "from the web" in report.line()
    p.refresh_from_db()
    assert p.status == status
    assert SiteHealth.objects.get(site=p.site).paused is paused
    assert sb.psql(f"select status || '|' || coalesce(decision, '-') from config_proposals "
                   f"where id = {p.id}") == f"{status}|-"
    push(cloud)                                                    # idempotent afterwards
    assert pull(cloud, SyncReport()).repairs == []


# -- search criteria both ways (Issue #110) -------------------------------------------------------

def test_viewer_reads_and_edits_the_criteria_a_stranger_cannot(sb, cloud, match_world):
    push(cloud)
    crit = SearchCriteria.objects.get()
    with _as(sb, VIEWER) as v:
        [row] = v.get("/search_criteria", params={"select": "id,name"}).json()
        assert row == {"id": crit.id, "name": "vu"}
        edit = v.patch("/search_criteria", params={"id": f"eq.{crit.id}"}, json={"price_max": 70000},
                       headers={"Prefer": "return=representation"})
        assert edit.status_code == 200 and Decimal(str(edit.json()[0]["price_max"])) == Decimal("70000")
    with _as(sb, STRANGER) as s:
        assert s.get("/search_criteria").json() == []
        blocked = s.patch("/search_criteria", params={"id": f"eq.{crit.id}"}, json={"price_max": 1},
                          headers={"Prefer": "return=representation"})
        assert blocked.status_code in (401, 403) or blocked.json() == []   # RLS hides the row


def test_viewer_creates_with_a_negative_id_cannot_forge_ids_or_hard_delete(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        made = v.post("/search_criteria", json={"name": "From phone", "neighborhoods": ["Belgrano"]},
                      headers={"Prefer": "return=representation"})
        assert made.status_code == 201 and made.json()[0]["id"] < 0
        assert v.post("/search_criteria", json={"id": 99, "name": "forged"}).status_code in (401, 403)
        assert v.delete("/search_criteria", params={"id": f"eq.{made.json()[0]['id']}"}).status_code in (401, 403)
        bad = v.post("/search_criteria", json={"name": "bad", "price_min": 90, "price_max": 10})
        assert bad.status_code == 400                        # CHECK: max >= min
        hide = v.patch("/search_criteria", params={"id": f"eq.{made.json()[0]['id']}"}, json={"deleted": True})
        assert hide.status_code in (200, 204)                 # a web delete is a soft delete


def test_web_edit_reaches_the_laptop_and_changes_the_matches(sb, cloud, match_world):
    push(cloud)
    crit = SearchCriteria.objects.get()
    with _as(sb, VIEWER) as v:                                # the owner tightens the budget on the phone
        v.patch("/search_criteria", params={"id": f"eq.{crit.id}"}, json={"price_max": 50000})
    report = sync(cloud)
    crit.refresh_from_db()
    assert report.applied_criteria == 1 and crit.price_max == Decimal("50000")
    with _as(sb, VIEWER) as v:                                # matches were recomputed with the new filter
        [row] = v.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert row["is_match"] is False


def test_search_created_on_the_web_becomes_a_local_search_once(sb, cloud, match_world):
    push(cloud)
    with _as(sb, VIEWER) as v:
        v.post("/search_criteria", json={"name": "Coghlan", "neighborhoods": ["Coghlan"], "operation_type": "sale"})
    report = sync(cloud)
    created = SearchCriteria.objects.get(name="Coghlan")
    assert report.imported_criteria == 1 and created.id > 0
    with _as(sb, VIEWER) as v:                                # the negative row is gone, the real one is there
        ids = sorted(r["id"] for r in v.get("/search_criteria", params={"select": "id"}).json())
    assert ids == sorted([SearchCriteria.objects.get(name="vu").id, created.id])
    assert sync(cloud).imported_criteria == 0


def test_web_delete_removes_the_local_search_and_a_local_delete_removes_the_cloud_row(sb, cloud, match_world):
    extra = SearchCriteria.objects.create(name="second", neighborhoods=["Belgrano"])
    push(cloud)
    vu = SearchCriteria.objects.get(name="vu")
    with _as(sb, VIEWER) as v:
        v.patch("/search_criteria", params={"id": f"eq.{extra.id}"}, json={"deleted": True})
    pull_criteria(cloud)
    assert not SearchCriteria.objects.filter(pk=extra.id).exists()
    vu.delete()                                               # deleted on the laptop
    push(cloud)
    assert sb.psql("select count(*) from search_criteria") == "0"


# -- "Run now" requests (Issue #125) -----------------------------------------------------------------

def _age_runs(sb, minutes=60):
    """Make every run request look `minutes` old, so the 5-minute gap (Issue #165) does not apply."""
    sb.psql(f"update run_requests set requested_at = requested_at - interval '{minutes} minutes', "
            f"finished_at = finished_at - interval '{minutes} minutes';"
            f"update sync_meta set value = (value::timestamptz - interval '{minutes} minutes')::text "
            "where key = 'last_cancelled_run_request_at';")


def test_viewer_requests_one_run_at_a_time_and_a_stranger_cannot(sb, cloud):
    push(cloud)
    with _as(sb, VIEWER) as v:
        ok = v.post("/run_requests", json={"status": "pending"}, headers={"Prefer": "return=representation"})
        assert ok.status_code == 201 and ok.json()[0]["status"] == "pending"
        again = v.post("/run_requests", json={"status": "pending"})
        assert again.status_code == 409 and "already waiting or running" in again.text   # Issue #213
        _age_runs(sb)                                          # past the gap: still one open request at a time
        assert v.post("/run_requests", json={"status": "pending"}).status_code == 409
        assert len(v.get("/run_requests").json()) == 1
    with _as(sb, STRANGER) as s:
        assert s.get("/run_requests").json() == []
        assert s.post("/run_requests", json={"status": "pending"}).status_code in (401, 403)


def test_viewer_cannot_forge_the_laptops_columns(sb, cloud):
    push(cloud)
    with _as(sb, VIEWER) as v:
        assert v.post("/run_requests", json={"status": "done"}).status_code in (401, 403)   # policy: pending only
        assert v.post("/run_requests", json={"status": "pending", "result": "forged"}).status_code in (401, 403)
        made = v.post("/run_requests", json={"status": "pending"}, headers={"Prefer": "return=representation"})
        rid = made.json()[0]["id"]
        patched = v.patch("/run_requests", params={"id": f"eq.{rid}"}, json={"status": "done"})
        assert patched.status_code in (401, 403)              # no UPDATE grant at all


def test_viewer_cancels_a_pending_request_but_not_a_running_one(sb, cloud):
    push(cloud)
    with _as(sb, VIEWER) as v:
        rid = v.post("/run_requests", json={"status": "pending"},
                     headers={"Prefer": "return=representation"}).json()[0]["id"]
        v.delete("/run_requests", params={"id": f"eq.{rid}"})
        assert sb.psql("select count(*) from run_requests") == "0"
        _age_runs(sb)
        rid = v.post("/run_requests", json={"status": "pending"},
                     headers={"Prefer": "return=representation"}).json()[0]["id"]
    sb.psql(f"update run_requests set status = 'running' where id = {rid}")
    with _as(sb, VIEWER) as v:
        v.delete("/run_requests", params={"id": f"eq.{rid}"})
    assert sb.psql("select count(*) from run_requests") == "1"           # RLS: only pending can be cancelled


def test_cancelling_does_not_skip_the_five_minute_gap(sb, cloud):
    """Issue #213: request -> cancel -> request again at once is refused; after the gap it works."""
    push(cloud)
    with _as(sb, VIEWER) as v:
        rid = v.post("/run_requests", json={"status": "pending"},
                     headers={"Prefer": "return=representation"}).json()[0]["id"]
        assert v.delete("/run_requests", params={"id": f"eq.{rid}"}).status_code in (200, 204)
        again = v.post("/run_requests", json={"status": "pending"})
        assert again.status_code == 400 and "less than 5 minutes" in again.text
        _age_runs(sb)
        assert v.post("/run_requests", json={"status": "pending"}).status_code == 201


def test_members_cannot_write_the_cancel_moment(sb, cloud):
    push(cloud)
    with _as(sb, VIEWER) as v:
        forged = v.post("/sync_meta", json={"key": "last_cancelled_run_request_at", "value": "2000-01-01"})
        assert forged.status_code in (401, 403)


def test_the_laptop_picks_up_a_web_request_and_reports_back(sb, cloud):
    push(cloud)
    with _as(sb, VIEWER) as v:
        v.post("/run_requests", json={"status": "pending"})
    seen = []

    def runner():
        seen.append(sb.psql("select status from run_requests"))
        return "Hakim: 40 listings checked, 2 new, 1 price changes"

    assert run_requests.process(cloud, runner=runner) == "request 1 done"
    assert seen == ["running"]
    assert sb.psql("select status, result from run_requests") == "done|Hakim: 40 listings checked, 2 new, 1 price changes"
    assert sb.psql("select count(*) from sync_meta where key = 'last_poll_at'") == "1"
    _age_runs(sb)                                             # 5 minutes after it finished
    with _as(sb, VIEWER) as v:                                # the button is available again
        assert v.post("/run_requests", json={"status": "pending"}).status_code == 201


def test_a_request_left_running_by_a_dead_laptop_is_closed_and_a_new_one_can_be_made(sb, cloud):
    push(cloud)
    sb.psql("insert into run_requests (status, started_at) values ('running', now() - interval '5 hours')")
    run_requests.process(cloud, runner=lambda: "unused")
    assert sb.psql("select status, result from run_requests") == "error|The laptop stopped before this run finished."
    _age_runs(sb)
    with _as(sb, VIEWER) as v:
        assert v.post("/run_requests", json={"status": "pending"}).status_code == 201


def test_only_one_of_two_pollers_claims_a_request(sb, cloud):
    push(cloud)
    sb.psql("insert into run_requests default values")
    with CloudClient(url=sb.url, service_key=sb.service_key) as other:
        assert run_requests.claim(cloud) == 1
        assert run_requests.claim(other) is None


# -- per-person data (Issue #156) -------------------------------------------------------------------

def _two_people_with_data(sb, cloud, match_world):
    """The owner's rows come from the laptop's sync; Ana writes hers from the web."""
    sb.psql(f"insert into viewers values ('{ANA}') on conflict do nothing;")
    push(cloud)
    with _as(sb, ANA) as a:
        assert a.post("/triage", json={"listing_id": match_world.id, "note": "ana's note"}).status_code == 201
        made = a.post("/search_criteria", json={"name": "Ana's search"}, headers={"Prefer": "return=representation"})
        assert made.status_code == 201 and made.json()[0]["id"] < 0
        assert a.post("/user_state", json={"prefs": {"digest": True}}).status_code == 201
    with _as(sb, VIEWER) as v:
        assert v.post("/triage", json={"listing_id": match_world.id, "note": "owner's note"}).status_code == 201
        assert v.post("/user_state", json={"prefs": {"digest": False}}).status_code == 201


def test_triage_criteria_and_state_are_private_to_each_person(sb, cloud, match_world):
    from .cloud_helpers import assert_rows_isolated
    _two_people_with_data(sb, cloud, match_world)
    for table in ("triage", "search_criteria", "user_state"):
        assert_rows_isolated(sb, table, [VIEWER, ANA])
    with _as(sb, ANA) as a:                                # Ana sees the shared catalog, not the owner's notes
        [row] = a.get("/listings", params={"select": "id,triage(note)"}).json()
        assert [t["note"] for t in row["triage"]] == ["ana's note"]
    with _as(sb, STRANGER) as s:
        for table in ("triage", "search_criteria", "user_state"):
            assert s.get(f"/{table}").json() == []


def test_one_person_cannot_change_delete_or_forge_anothers_rows(sb, cloud, match_world):
    from .cloud_helpers import assert_cannot_touch
    _two_people_with_data(sb, cloud, match_world)
    for attacker, victim in ((ANA, VIEWER), (VIEWER, ANA)):
        assert_cannot_touch(sb, "triage", attacker, victim, {"listing_id": match_world.id, "note": "hacked"})
        assert_cannot_touch(sb, "search_criteria", attacker, victim, {"name": "hacked"})
        assert_cannot_touch(sb, "user_state", attacker, victim, {"prefs": {"hacked": True}})


def test_the_owner_column_cannot_be_chosen_or_moved_from_the_web(sb, cloud, match_world):
    _two_people_with_data(sb, cloud, match_world)
    ana_id = cloudstack.user_id_for(ANA)
    with _as(sb, ANA) as a:
        mine = a.post("/search_criteria", json={"name": "mine"},
                      headers={"Prefer": "return=representation"}).json()[0]
        assert mine["user_id"] == ana_id                    # filled in from the session, not from the request
        moved = a.patch("/search_criteria", params={"id": f"eq.{mine['id']}"},
                        json={"user_id": cloudstack.user_id_for(VIEWER)})
        assert moved.status_code in (400, 401, 403)         # no column privilege on user_id
        assert a.post("/triage", json={"listing_id": match_world.id, "user_id": cloudstack.user_id_for(VIEWER),
                                       "note": "x"}).status_code in (400, 401, 403)


def test_triage_upsert_is_per_person_and_the_laptop_pull_reads_only_the_owners(sb, cloud, match_world):
    _two_people_with_data(sb, cloud, match_world)
    with _as(sb, VIEWER) as v:                              # the owner marks it seen on the phone
        resp = v.post("/triage", params={"on_conflict": "listing_id,user_id"},
                      json={"listing_id": match_world.id, "seen": True, "note": "owner's"},
                      headers={"Prefer": "resolution=merge-duplicates"})
        assert resp.status_code in (200, 201, 204)
    pull_triage(cloud)
    match_world.refresh_from_db()
    assert match_world.seen is True and match_world.note == "owner's"   # never "ana's note"


def test_the_laptop_resolves_the_owner_by_email_and_only_the_service_role_may_ask(sb, cloud):
    assert cloud.rpc("user_id_for_email", {"p_email": VIEWER.upper()}) == cloudstack.user_id_for(VIEWER)
    assert cloud.rpc("user_id_for_email", {"p_email": "nobody@example.com"}) is None
    with _as(sb, VIEWER) as v:
        assert v.post("/rpc/user_id_for_email", json={"p_email": VIEWER}).status_code in (401, 403)


def test_a_sync_with_two_people_leaves_anas_filters_alone(sb, cloud, match_world):
    _two_people_with_data(sb, cloud, match_world)
    report = sync(cloud)
    assert report.imported_criteria == 0 and report.applied_criteria == 0   # Ana's web search is not the owner's
    assert not SearchCriteria.objects.filter(name="Ana's search").exists()
    with _as(sb, ANA) as a:
        assert [r["name"] for r in a.get("/search_criteria", params={"select": "name"}).json()] == ["Ana's search"]


# -- the migration backfills existing rows to the owner -----------------------------------------------

BACKFILL_SEED = """
insert into public.viewers values ('{owner}'), ('{other}');
insert into public.sites (id, name) values (1, 'Hakim');
insert into public.listings (id, site_id, publication_id) values (7, 1, '7');
insert into public.triage (listing_id, seen, note) values (7, true, 'old note');
insert into public.search_criteria (id, name) values (11, 'old search');
insert into public.site_requests (url, source) values
  ('https://web.example.com/', 'web'), ('https://roster.example.com/', 'roster');
"""


def test_the_migration_gives_existing_rows_to_the_owner():
    owner, other = "first@example.com", "second@example.com"
    seed = BACKFILL_SEED.format(owner=owner, other=other)
    with cloudstack.LocalSupabase(users={owner: "pw", other: "pw"}, serve_web=False,
                                  before_migration={"20261005000000_per_user_ownership.sql": seed}) as stack:
        uid = cloudstack.user_id_for(owner)
        assert stack.psql("select user_id from triage") == uid
        assert stack.psql("select user_id from search_criteria") == uid
        assert stack.psql("select coalesce(requested_by::text, '-') from site_requests order by id") == uid + "\n-"


def test_the_migration_refuses_to_orphan_rows_when_no_owner_account_exists():
    seed = ("insert into public.sites (id, name) values (1, 'Hakim');"
            "insert into public.search_criteria (id, name) values (11, 'old search');")
    with pytest.raises(RuntimeError, match="no owner account was found"):
        with cloudstack.LocalSupabase(users={"nobody@example.com": "pw"}, serve_web=False,
                                      before_migration={"20261005000000_per_user_ownership.sql": seed}):
            pass


# -- 10 live searches per person (Issue #158) ----------------------------------------------------------

def test_a_person_cannot_hold_more_than_ten_live_searches_but_the_laptop_may(sb, cloud, match_world):
    sb.psql(f"insert into viewers values ('{ANA}'), ('{VIEWER}') on conflict do nothing;")
    with _as(sb, ANA) as a:
        for i in range(10):
            assert a.post("/search_criteria", json={"name": f"s{i}"}).status_code == 201
        over = a.post("/search_criteria", json={"name": "one too many"})
        assert over.status_code in (400, 409) and "search limit reached" in over.text
    # Someone else is not affected by Ana's rows ...
    with _as(sb, VIEWER) as v:
        assert v.post("/search_criteria", json={"name": "owner's"}).status_code == 201
    # ... and the laptop (service_role) is exempt: the owner's local searches are not capped by the cloud.
    rows = [{"id": 1000 + i, "user_id": cloudstack.user_id_for(VIEWER), "name": f"local {i}"} for i in range(12)]
    cloud.upsert("search_criteria", rows)
    assert sb.psql(f"select count(*) from search_criteria where user_id = '{cloudstack.user_id_for(VIEWER)}'") == "13"


def test_deleting_a_search_frees_a_slot_and_undeleting_past_the_cap_is_refused(sb, match_world):
    sb.psql(f"insert into viewers values ('{ANA}') on conflict do nothing;")
    with _as(sb, ANA) as a:
        ids = []
        for i in range(10):
            made = a.post("/search_criteria", json={"name": f"s{i}"}, headers={"Prefer": "return=representation"})
            ids.append(made.json()[0]["id"])
        assert a.patch("/search_criteria", params={"id": f"eq.{ids[0]}"}, json={"deleted": True}).status_code in (200, 204)
        assert a.post("/search_criteria", json={"name": "fits now"}).status_code == 201
        back = a.patch("/search_criteria", params={"id": f"eq.{ids[0]}"}, json={"deleted": False})
        assert back.status_code in (400, 409) and "search limit reached" in back.text


def test_the_laptop_reads_everyone_elses_searches_after_two_people_edit_at_once(sb, cloud, match_world):
    from watcher.cloud.sync import other_users_searches
    sb.psql(f"insert into viewers values ('{ANA}') on conflict do nothing;")
    push(cloud)
    with _as(sb, ANA) as a, _as(sb, VIEWER) as v:
        a.post("/search_criteria", json={"name": "Ana in Belgrano", "neighborhoods": ["Belgrano"]})
        v.post("/search_criteria", json={"name": "Owner's phone search", "neighborhoods": ["Coghlan"]})
        gone = a.post("/search_criteria", json={"name": "Ana drops this"}, headers={"Prefer": "return=representation"})
        a.patch("/search_criteria", params={"id": f"eq.{gone.json()[0]['id']}"}, json={"deleted": True})
    found = other_users_searches(cloud)
    assert [c.name for c in found[cloudstack.user_id_for(ANA)]] == ["Ana in Belgrano"]
    assert cloudstack.user_id_for(VIEWER) not in found
    assert sb.psql("select count(*) from search_criteria where deleted") == "0"       # Ana's soft delete was purged
    sync(cloud)                                                    # the owner's phone search still reaches the laptop
    assert SearchCriteria.objects.filter(name="Owner's phone search").exists()
    assert not SearchCriteria.objects.filter(name="Ana in Belgrano").exists()


# -- each person's matches (Issue #160) ------------------------------------------------------------------

def _ana_searches_villa_urquiza(sb, cloud, match_world):
    sb.psql(f"insert into viewers values ('{ANA}'), ('{VIEWER}') on conflict do nothing;")
    with _as(sb, ANA) as a:
        assert a.post("/search_criteria", json={"name": "Ana: VU", "neighborhoods": ["Villa Urquiza"],
                                                "price_max": 70000}).status_code == 201
    push(cloud)


def test_each_person_reads_only_their_own_matches(sb, cloud, match_world):
    from .cloud_helpers import assert_rows_isolated
    _ana_searches_villa_urquiza(sb, cloud, match_world)
    assert_rows_isolated(sb, "user_matches", [VIEWER, ANA])
    with _as(sb, ANA) as a:
        assert [r["searches"] for r in a.get("/user_matches", params={"select": "searches"}).json()] == [["Ana: VU"]]
    with _as(sb, VIEWER) as v:
        assert [r["searches"] for r in v.get("/user_matches", params={"select": "searches"}).json()] == [["vu"]]
    with _as(sb, STRANGER) as s:
        assert s.get("/user_matches").json() == []


def test_matches_cannot_be_written_from_the_web(sb, cloud, match_world):
    from .cloud_helpers import assert_cannot_touch
    _ana_searches_villa_urquiza(sb, cloud, match_world)
    for attacker, victim in ((ANA, VIEWER), (VIEWER, ANA)):
        assert_cannot_touch(sb, "user_matches", attacker, victim, {"searches": ["hacked"]})
    with _as(sb, ANA) as a:
        mine = a.post("/user_matches", json={"listing_id": match_world.id, "searches": ["mine"]})
        assert mine.status_code in (401, 403)                          # not even for herself


def test_the_viewer_query_joins_matches_to_listings_with_only_my_triage(sb, cloud, match_world):
    _ana_searches_villa_urquiza(sb, cloud, match_world)
    with _as(sb, ANA) as a:
        a.post("/triage", json={"listing_id": match_world.id, "note": "ana's note"})
    with _as(sb, VIEWER) as v:
        v.post("/triage", json={"listing_id": match_world.id, "note": "owner's note"})
    with _as(sb, ANA) as a:
        rows = a.get("/user_matches", params={
            "select": "listing_id,searches,listing:listings!inner(id,status,is_new,vs_area_pct,triage(note))",
            "listing.status": "in.(active,reserved)"}).json()
    [row] = rows
    assert row["listing"]["id"] == match_world.id and row["searches"] == ["Ana: VU"]
    assert [t["note"] for t in row["listing"]["triage"]] == ["ana's note"]


def test_the_matches_follow_the_searches_after_every_sync(sb, cloud, match_world):
    _ana_searches_villa_urquiza(sb, cloud, match_world)
    assert sb.psql("select count(*) from user_matches") == "2"
    with _as(sb, ANA) as a:                                           # Ana narrows her search to nothing
        sid = a.get("/search_criteria", params={"select": "id"}).json()[0]["id"]
        a.patch("/search_criteria", params={"id": f"eq.{sid}"}, json={"price_max": 1000})
    sync(cloud)
    assert sb.psql("select count(*) from user_matches") == "1"        # only the owner's row is left
    assert sync(cloud).pushed["user_matches"] == 0                    # nothing changed: nothing written



# -- site submissions: limits, dedupe, own withdrawals, plain URLs (Issue #161) -------------------------

def _viewers(sb):
    sb.psql(f"insert into viewers values ('{VIEWER}'), ('{ANA}') on conflict do nothing;")


def _ask(client, url, **extra):
    return client.post("/site_requests", json={"url": url, **extra})


def test_a_member_has_at_most_five_open_requests_and_the_owner_is_exempt(sb):
    _viewers(sb)
    with _as(sb, ANA) as a:
        for i in range(5):
            assert _ask(a, f"https://agency{i}.example.com/").status_code == 201
        over = _ask(a, "https://agency5.example.com/")
        assert over.status_code in (400, 409) and "too many open site requests" in over.text
    with _as(sb, VIEWER) as v:                                    # the owner: the agencies.txt import queues hundreds
        for i in range(8):
            assert _ask(v, f"https://owner{i}.example.com/").status_code == 201


def test_a_member_has_at_most_twenty_requests_a_day(sb):
    _viewers(sb)
    sb.psql("insert into site_requests (url, status, requested_by) "
            f"select 'https://done' || g || '.example.com/', 'onboarded', '{cloudstack.user_id_for(ANA)}' "
            "from generate_series(1, 20) g;")
    with _as(sb, ANA) as a:
        over = _ask(a, "https://one-more.example.com/")
        assert over.status_code in (400, 409) and "daily limit" in over.text
    with _as(sb, VIEWER) as v:
        assert _ask(v, "https://one-more.example.com/").status_code == 201


def test_the_same_site_cannot_be_open_twice_however_it_is_written(sb):
    _viewers(sb)
    with _as(sb, ANA) as a, _as(sb, VIEWER) as v:
        assert _ask(a, "https://Agency.example.com/").status_code == 201
        again = _ask(v, "http://www.agency.example.com")
        assert again.status_code == 409
        assert "site_requests_one_open_per_url" in again.text
        sb.psql("update site_requests set status = 'onboarded'")        # the laptop is done with it
        assert _ask(v, "http://www.agency.example.com").status_code == 201


def test_a_member_withdraws_only_her_own_pending_requests_and_the_owner_any(sb):
    _viewers(sb)
    with _as(sb, ANA) as a, _as(sb, VIEWER) as v:
        _ask(v, "https://owners.example.com/")
        _ask(a, "https://anas.example.com/")
        a.delete("/site_requests", params={"url": "eq.https://owners.example.com/"})
        assert sb.psql("select count(*) from site_requests where url = 'https://owners.example.com/'") == "1"
        a.delete("/site_requests", params={"url": "eq.https://anas.example.com/"})
        assert sb.psql("select count(*) from site_requests where url = 'https://anas.example.com/'") == "0"
        _ask(a, "https://anas2.example.com/")
        v.delete("/site_requests", params={"url": "eq.https://anas2.example.com/"})
        assert sb.psql("select count(*) from site_requests where url = 'https://anas2.example.com/'") == "0"


@pytest.mark.parametrize("url", [
    "https://agency.example.com:8080/", "http://agency.example.com:22/x", "https://user:pw@agency.example.com/",
    "https://user@agency.example.com/", "ftp://agency.example.com/",
])
def test_only_plain_web_addresses_are_accepted(sb, url):
    _viewers(sb)
    with _as(sb, VIEWER) as v:
        refused = _ask(v, url)
        assert refused.status_code == 400, refused.text


def test_default_ports_and_paths_are_fine(sb):
    _viewers(sb)
    with _as(sb, VIEWER) as v:
        for url in ("https://agency.example.com:443/venta", "http://agency.example.com:80", "https://a.example.com/?q=1"):
            assert _ask(v, url).status_code == 201, url


# -- roles: member vs admin (Issue #162) --------------------------------------------------------------

def _is_admin(sb, email):
    with _as(sb, email) as client:
        resp = client.post("/rpc/is_admin", json={})
        assert resp.status_code == 200, resp.text
        return resp.json()


def test_the_owner_is_an_admin_members_and_strangers_are_not(sb):
    _viewers(sb)
    assert _is_admin(sb, VIEWER) is True
    assert _is_admin(sb, ANA) is False
    assert _is_admin(sb, STRANGER) is False


def test_the_owner_the_laptop_recorded_decides_who_is_admin(sb, cloud, match_world):
    _viewers(sb)
    assert _is_admin(sb, ANA) is False
    sb.psql(f"insert into sync_meta (key, value) values ('owner_id', '{cloudstack.user_id_for(ANA)}');")
    assert _is_admin(sb, ANA) is True and _is_admin(sb, VIEWER) is False


def test_the_laptop_records_its_owner_at_every_push(sb, cloud, match_world):
    push(cloud)
    assert sb.psql("select value from sync_meta where key = 'owner_id'") == cloudstack.user_id_for(VIEWER)


def test_members_cannot_decide_sites_or_configs_but_admins_can(sb):
    _viewers(sb)
    sb.psql("insert into site_requests (url, status, source, requested_by) values "
            f"('https://review.example.com/', 'needs_review', 'web', '{cloudstack.user_id_for(ANA)}');"
            "delete from config_proposals where id = 9162;"
            "insert into config_proposals (id, site_id, listings, with_price, known, found_again, complete, "
            "status, created_at) values (9162, 1, 10, 8, 5, 5, true, 'pending', now());")
    with _as(sb, ANA) as a:
        a.patch("/site_requests", params={"url": "eq.https://review.example.com/"},
                json={"decision": "approve", "decided_at": timezone.now().isoformat()})
        a.patch("/config_proposals", params={"id": "eq.9162"},
                json={"decision": "apply", "decided_at": timezone.now().isoformat()})
    assert sb.psql("select coalesce(decision, '-') from site_requests") == "-"
    assert sb.psql("select coalesce(decision, '-') from config_proposals where id = 9162") == "-"
    with _as(sb, VIEWER) as v:
        v.patch("/site_requests", params={"url": "eq.https://review.example.com/"},
                json={"decision": "approve", "decided_at": timezone.now().isoformat()})
        v.patch("/config_proposals", params={"id": "eq.9162"},
                json={"decision": "dismiss", "decided_at": timezone.now().isoformat()})
    assert sb.psql("select decision from site_requests") == "approve"
    assert sb.psql("select decision from config_proposals where id = 9162") == "dismiss"


def test_portal_roles_make_admins_in_the_shared_project(shared_stack):
    sb = shared_stack
    app_id = "00000000-0000-0000-0000-000000000001"
    sb.psql(f"""
      insert into public.applications values ('{app_id}', 'property-listing-watcher', true) on conflict do nothing;
      insert into public.portal_profiles values ('{cloudstack._uuid_for(PORTAL_OWNER)}', 'owner') on conflict do nothing;
      insert into public.portal_profiles values ('{cloudstack._uuid_for(PORTAL_DIRECT)}', 'admin') on conflict do nothing;
      insert into public.portal_profiles values ('{cloudstack._uuid_for(PORTAL_GROUP)}', 'member') on conflict do nothing;
      insert into public.user_app_access values ('{app_id}', '{cloudstack._uuid_for(PORTAL_DIRECT)}');
      insert into public.user_app_access values ('{app_id}', '{cloudstack._uuid_for(PORTAL_GROUP)}');
    """)
    assert _is_admin(sb, PORTAL_OWNER) is True
    assert _is_admin(sb, PORTAL_DIRECT) is True            # a portal admin
    assert _is_admin(sb, PORTAL_GROUP) is False            # has access, but only as a member
    assert _is_admin(sb, PORTAL_STRANGER) is False         # no access to this app at all


# -- All listings, one page at a time (Issue #182) ---------------------------------------------------------

def _seed_listings(sb):
    sb.psql("insert into sites (id, name) values (1, 'Hakim'), (2, 'Mandia');")
    sb.psql("insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, "
            "usd_price, cost_per_m2, m2, rooms, status, first_seen) "
            "select g, 1 + g % 2, 'p' || g, case g % 3 when 0 then 'Palermo' when 1 then 'Belgrano' else '' end, "
            "'Departamento', 'Calle ' || g, case when g % 10 = 0 then null else g * 1000 end, "
            "case when g % 10 = 0 then null else g * 20 end, 50, 2, case when g > 125 then 'delisted' else 'active' end, "
            "now() - (g || ' hours')::interval from generate_series(1, 130) g;")
    _viewers(sb)


def _rows(client, **kw):
    resp = client.post("/rpc/all_listings_page", json=kw)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_a_page_has_only_the_asked_rows_and_every_row_carries_the_total(sb):
    _seed_listings(sb)
    with _as(sb, VIEWER) as v:
        page = _rows(v, p_limit=50, p_offset=0)
        assert len(page) == 50 and {r["total"] for r in page} == {125}      # delisted listings are not counted
        assert [r["id"] for r in _rows(v, p_limit=50, p_offset=100)] == [r["id"] for r in _rows(v, p_limit=50, p_offset=100)]
        assert len(_rows(v, p_limit=50, p_offset=100)) == 25                  # the last page
        assert _rows(v, p_limit=50, p_offset=500) == []                       # past the end
        assert len(_rows(v, p_limit=100000)) == 100                           # the page size is capped
        assert len(_rows(v, p_limit=0)) == 1 and len(_rows(v, p_limit=-5)) == 1
        assert len(_rows(v)) == 50                                            # defaults: 50 per page


def test_pages_do_not_overlap_and_cover_everything_once(sb):
    _seed_listings(sb)
    with _as(sb, VIEWER) as v:
        ids = [r["id"] for off in (0, 25, 50, 75, 100) for r in _rows(v, p_limit=25, p_offset=off)]
    assert len(ids) == 125 and len(set(ids)) == 125


def test_sorting_puts_missing_values_last_whatever_the_direction(sb):
    _seed_listings(sb)
    with _as(sb, VIEWER) as v:
        asc = _rows(v, p_sort="price", p_dir="asc", p_limit=100)
        desc = _rows(v, p_sort="price", p_dir="desc", p_limit=100)
        assert [r["usd_price"] for r in asc][:3] == [1000, 2000, 3000]
        assert desc[0]["usd_price"] == 125000
        # 125 active listings, 12 of them without a price: those are the last 12 whatever the direction
        for direction in ("asc", "desc"):
            tail = _rows(v, p_sort="price", p_dir=direction, p_limit=100, p_offset=100)
            assert len(tail) == 25 and [r["usd_price"] for r in tail][-12:] == [None] * 12
            assert None not in [r["usd_price"] for r in tail][:13]
        newest = _rows(v, p_limit=3)
        assert [r["id"] for r in newest] == [1, 2, 3]                         # first seen: 1 hour ago is the newest
        assert [r["id"] for r in _rows(v, p_sort="newest", p_dir="asc", p_limit=2)] == [125, 124]
        assert [r["address_block"] for r in _rows(v, p_sort="address", p_dir="asc", p_limit=2)] == ["Calle 1", "Calle 10"]


def test_an_unknown_sort_or_a_hostile_one_falls_back_and_changes_nothing(sb):
    _seed_listings(sb)
    with _as(sb, VIEWER) as v:
        plain = [r["id"] for r in _rows(v, p_limit=5)]
        for hostile in ("nope", "usd_price; drop table public.listings; --", "1; select pg_sleep(5)", ""):
            assert [r["id"] for r in _rows(v, p_sort=hostile, p_limit=5, p_dir="sideways; drop table x")] == plain
    assert sb.psql("select count(*) from listings") == "130"


def test_filters_by_neighborhood_none_site_and_match(sb):
    _seed_listings(sb)
    ana, owner = cloudstack.user_id_for(ANA), cloudstack.user_id_for(VIEWER)
    sb.psql(f"insert into user_matches (user_id, listing_id, searches) values "
            f"('{owner}', 3, '{{vu}}'), ('{owner}', 4, '{{vu}}'), ('{ana}', 5, '{{a}}');")
    none = int(sb.psql("select count(*) from listings where status = 'active' and neighborhood = ''"))
    with _as(sb, VIEWER) as v, _as(sb, ANA) as a:
        assert {r["neighborhood"] for r in _rows(v, p_hood="Palermo", p_limit=100)} == {"Palermo"}
        assert _rows(v, p_hood="Palermo")[0]["total"] == 41
        flat = _rows(v, p_no_hood=True, p_limit=100)
        assert len(flat) == none and {r["neighborhood"] for r in flat} == {""}
        assert {r["site_name"] for r in _rows(v, p_site=2, p_limit=100)} == {"Mandia"}
        assert sorted(r["id"] for r in _rows(v, p_match="yes")) == [3, 4]      # MY matches, not Ana's
        assert [r["id"] for r in _rows(a, p_match="yes")] == [5]
        assert len(_rows(v, p_match="no", p_limit=100)) == 100 and _rows(v, p_match="no")[0]["total"] == 123
        flags = {r["id"]: r["is_match"] for r in _rows(v, p_limit=100)}
        assert flags[3] is True and flags[4] is True and flags[5] is False
        both = _rows(v, p_hood="Palermo", p_site=1, p_match="no", p_limit=100)  # filters combine
        assert all(r["neighborhood"] == "Palermo" and r["site_id"] == 1 and r["is_match"] is False for r in both)


def test_the_facets_count_neighborhoods_and_sites_for_the_filter_lists(sb):
    _seed_listings(sb)
    with _as(sb, VIEWER) as v:
        resp = v.post("/rpc/listing_facets", json={})
        assert resp.status_code == 200, resp.text
        facets = resp.json()
    assert sum(f["n"] for f in facets) == 125
    assert {f["site_name"] for f in facets} == {"Hakim", "Mandia"}
    assert sum(f["n"] for f in facets if f["neighborhood"] == "") == int(
        sb.psql("select count(*) from listings where status = 'active' and neighborhood = ''"))


def test_a_stranger_and_an_anonymous_caller_get_no_listings(sb):
    _seed_listings(sb)
    with _as(sb, STRANGER) as s:
        assert _rows(s) == []
        assert s.post("/rpc/listing_facets", json={}).json() == []
    anon = httpx.post(f"{sb.url}/rest/v1/rpc/all_listings_page", json={}, headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403)


# -- since your last visit, per person (Issue #159) ---------------------------------------------------------

def _price_world(sb):
    """Listings 1 and 2 match the owner, 3 matches Ana; 1 and 3 dropped in price, 2 went up."""
    sb.psql("insert into sites (id, name) values (1, 'Hakim');")
    sb.psql("insert into listings (id, site_id, publication_id, status) select g, 1, 'p' || g, 'active' "
            "from generate_series(1, 4) g;")
    sb.psql("insert into price_points (listing_id, at, price, currency) values "
            "(1, now() - interval '5 days', 100000, 'USD'), (1, now() - interval '2 hours', 90000, 'USD'), "
            "(2, now() - interval '5 days', 100000, 'USD'), (2, now() - interval '2 hours', 110000, 'USD'), "
            "(3, now() - interval '5 days', 100000, 'USD'), (3, now() - interval '1 hour', 80000, 'USD'), "
            "(4, now() - interval '5 days', 100000, 'USD'), (4, now() - interval '1 hour', 70000, 'USD');")
    owner, ana = cloudstack.user_id_for(VIEWER), cloudstack.user_id_for(ANA)
    sb.psql(f"insert into user_matches (user_id, listing_id, searches) values "
            f"('{owner}', 1, '{{vu}}'), ('{owner}', 2, '{{vu}}'), ('{ana}', 3, '{{a}}');")
    _viewers(sb)


def test_each_person_sees_the_price_drops_of_their_own_matches_only(sb):
    _price_world(sb)
    with _as(sb, VIEWER) as v, _as(sb, ANA) as a, _as(sb, STRANGER) as s:
        mine = v.post("/rpc/my_price_drops", json={}).json()
        assert [r["listing_id"] for r in mine] == [1]                     # 2 went up, 3 and 4 are not theirs
        assert [r["listing_id"] for r in a.post("/rpc/my_price_drops", json={}).json()] == [3]
        assert s.post("/rpc/my_price_drops", json={}).json() == []
    anon = httpx.post(f"{sb.url}/rest/v1/rpc/my_price_drops", json={}, headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403)


def test_the_drop_time_is_the_latest_one(sb):
    _price_world(sb)
    sb.psql("insert into price_points (listing_id, at, price, currency) values (1, now() - interval '30 minutes', 85000, 'USD');")
    with _as(sb, VIEWER) as v:
        [row] = v.post("/rpc/my_price_drops", json={}).json()
    assert row["listing_id"] == 1
    assert sb.psql("select (now() - interval '35 minutes') < '" + row["dropped_at"] + "'::timestamptz") == "t"


def test_a_person_keeps_their_own_visit_times_and_cannot_touch_anyone_elses(sb):
    from .cloud_helpers import assert_cannot_touch, assert_rows_isolated
    _viewers(sb)
    with _as(sb, ANA) as a, _as(sb, VIEWER) as v:
        for client, when in ((a, "2026-10-01T10:00:00Z"), (v, "2026-10-02T10:00:00Z")):
            saved = client.post("/user_state", params={"on_conflict": "user_id"},
                                json={"previous_visit_at": when, "last_visit_at": when},
                                headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
            assert saved.status_code in (200, 201, 204), saved.text
        again = a.post("/user_state", params={"on_conflict": "user_id"}, json={"last_visit_at": "2026-10-03T10:00:00Z"},
                       headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
        assert again.status_code in (200, 201, 204)                      # a later load only moves "last"
    assert sb.psql(f"select previous_visit_at::date from user_state where user_id = '{cloudstack.user_id_for(ANA)}'") == "2026-10-01"
    assert_rows_isolated(sb, "user_state", [VIEWER, ANA])
    assert_cannot_touch(sb, "user_state", ANA, VIEWER, {"previous_visit_at": "2000-01-01T00:00:00Z"})


# -- Run now in a shared project (Issue #165) ----------------------------------------------------------------

def test_only_an_admin_can_ask_for_a_run_and_the_request_records_who(sb):
    _viewers(sb)
    with _as(sb, ANA) as a:                                           # a member: refused by the database
        assert a.post("/run_requests", json={"status": "pending"}).status_code in (401, 403)
    assert sb.psql("select count(*) from run_requests") == "0"
    with _as(sb, VIEWER) as v:
        made = v.post("/run_requests", json={"status": "pending"}, headers={"Prefer": "return=representation"})
        assert made.status_code == 201
        assert made.json()[0]["requested_by"] == cloudstack.user_id_for(VIEWER)


def test_runs_cannot_follow_each_other_within_five_minutes(sb, cloud):
    _viewers(sb)
    with _as(sb, VIEWER) as v:
        assert v.post("/run_requests", json={"status": "pending"}).status_code == 201
        sb.psql("update run_requests set status = 'done', finished_at = now()")       # the laptop just finished
        soon = v.post("/run_requests", json={"status": "pending"})
        assert soon.status_code in (400, 409) and "less than 5 minutes" in soon.text
        _age_runs(sb, 4)                                                              # finished 4 minutes ago: still too soon
        assert v.post("/run_requests", json={"status": "pending"}).status_code in (400, 409)
        _age_runs(sb, 2)                                                              # 6 minutes ago: fine
        assert v.post("/run_requests", json={"status": "pending"}).status_code == 201


def test_the_laptop_is_exempt_from_the_gap_and_a_member_cannot_cancel(sb, cloud):
    _viewers(sb)
    with _as(sb, VIEWER) as v:
        rid = v.post("/run_requests", json={"status": "pending"}, headers={"Prefer": "return=representation"}).json()[0]["id"]
    with _as(sb, ANA) as a:
        a.delete("/run_requests", params={"id": f"eq.{rid}"})
    assert sb.psql("select count(*) from run_requests") == "1"           # a member cannot cancel it
    sb.psql(f"update run_requests set status = 'done', finished_at = now() where id = {rid}")
    cloud.insert("run_requests", [{"status": "pending"}])                 # service_role: no gap
    assert sb.psql("select count(*) from run_requests") == "2"


# -- alerts per person (Issue #164) ----------------------------------------------------------------------------

def test_only_the_laptop_can_read_an_account_email(sb, cloud):
    _viewers(sb)
    assert cloud.rpc("email_for_user_id", {"p_user": cloudstack.user_id_for(VIEWER)}) == VIEWER
    assert cloud.rpc("email_for_user_id", {"p_user": "00000000-0000-0000-0000-00000000dead"}) is None
    with _as(sb, ANA) as a:
        assert a.post("/rpc/email_for_user_id", json={"p_user": cloudstack.user_id_for(VIEWER)}).status_code in (401, 403)
    anon = httpx.post(f"{sb.url}/rest/v1/rpc/email_for_user_id", json={"p_user": cloudstack.user_id_for(VIEWER)},
                      headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403)


def test_a_person_sets_their_own_digest_choice_but_not_when_the_laptop_last_sent(sb):
    _viewers(sb)
    with _as(sb, ANA) as a:
        saved = a.post("/user_state", params={"on_conflict": "user_id"}, json={"prefs": {"digest": True}},
                       headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
        assert saved.status_code in (200, 201, 204), saved.text
        forged = a.post("/user_state", params={"on_conflict": "user_id"},
                        json={"digest_sent_at": "2000-01-01T00:00:00Z"},
                        headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
        assert forged.status_code in (400, 401, 403)                      # no column privilege on digest_sent_at
        moved = a.patch("/user_state", params={"user_id": f"eq.{cloudstack.user_id_for(ANA)}"},
                        json={"digest_sent_at": "2000-01-01T00:00:00Z"})
        assert moved.status_code in (400, 401, 403)
    assert sb.psql(f"select prefs->>'digest' from user_state where user_id = '{cloudstack.user_id_for(ANA)}'") == "true"
    assert sb.psql("select count(*) from user_state where digest_sent_at is not null") == "0"


def test_the_badge_counts_my_new_open_matches_since_a_moment(sb):
    sb.psql("insert into sites (id, name) values (1, 'Hakim');")
    sb.psql("insert into listings (id, site_id, publication_id, status, first_seen) values "
            "(1, 1, 'a', 'active', now() - interval '30 minutes'), (2, 1, 'b', 'active', now() - interval '20 minutes'), "
            "(3, 1, 'c', 'active', now() - interval '5 days'), (4, 1, 'd', 'delisted', now() - interval '10 minutes'), "
            "(5, 1, 'e', 'active', now() - interval '10 minutes');")
    owner, ana = cloudstack.user_id_for(VIEWER), cloudstack.user_id_for(ANA)
    sb.psql(f"insert into user_matches (user_id, listing_id, searches) values ('{owner}', 1, '{{x}}'), ('{owner}', 2, '{{x}}'), "
            f"('{owner}', 3, '{{x}}'), ('{owner}', 4, '{{x}}'), ('{ana}', 5, '{{x}}');")
    sb.psql(f"insert into triage (listing_id, user_id, dismissed_at) values (2, '{owner}', now());")   # dismissed: not counted
    _viewers(sb)
    with _as(sb, VIEWER) as v, _as(sb, ANA) as a, _as(sb, STRANGER) as s:
        two_hours = "(select now() - interval '2 hours')"
        since = sb.psql(f"select to_char({two_hours} at time zone 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')")
        assert v.post("/rpc/new_matches_since", json={"p_since": since}).json() == 1       # 1 yes; 2 dismissed; 3 old; 4 delisted
        assert a.post("/rpc/new_matches_since", json={"p_since": since}).json() == 1       # listing 5 is Ana's
        assert v.post("/rpc/new_matches_since", json={"p_since": None}).json() == 0        # no baseline, no badge
        assert s.post("/rpc/new_matches_since", json={"p_since": since}).json() == 0
    anon = httpx.post(f"{sb.url}/rest/v1/rpc/new_matches_since", json={"p_since": since}, headers={"apikey": sb.anon_key})
    assert anon.status_code in (401, 403)



# -- privacy: "delete my data", account removal, free-tier usage (Issue #166) ------------------------------

PERSONAL_ROWS = (("triage", "user_id"), ("search_criteria", "user_id"), ("user_state", "user_id"),
                 ("user_matches", "user_id"))


def _count_for(sb, email):
    uid = cloudstack.user_id_for(email)
    return {table: int(sb.psql(f"select count(*) from {table} where {col} = '{uid}'")) for table, col in PERSONAL_ROWS}


def _ana_asked_for_a_site(sb):
    sb.psql("insert into site_requests (url, status, source, requested_by) values "
            f"('https://ana-asked.example.com/', 'pending', 'web', '{cloudstack.user_id_for(ANA)}');")


def test_a_member_deletes_all_of_her_data_and_nobody_elses(sb, cloud, match_world):
    _two_people_with_data(sb, cloud, match_world)
    _ana_searches_villa_urquiza(sb, cloud, match_world)          # also gives Ana a computed match
    _ana_asked_for_a_site(sb)
    before_owner = _count_for(sb, VIEWER)
    assert all(_count_for(sb, ANA).values())                     # Ana has a row in every personal table
    with _as(sb, ANA) as a:
        resp = a.post("/rpc/delete_my_data", json={})
    assert resp.status_code == 200, resp.text
    done = resp.json()
    assert done["searches"] == 2 and done["triage"] == 1 and done["state"] == 1
    assert done["matches"] >= 1 and done["requests_detached"] == 1
    assert _count_for(sb, ANA) == {table: 0 for table, _ in PERSONAL_ROWS}
    assert _count_for(sb, VIEWER) == before_owner                # the owner's rows are untouched
    # The site she suggested stays for everyone, without her name.
    assert sb.psql("select coalesce(requested_by::text, 'none') from site_requests "
                   "where url = 'https://ana-asked.example.com/'") == "none"
    push(cloud)                                                  # and the next sync does not bring anything back
    assert _count_for(sb, ANA) == {table: 0 for table, _ in PERSONAL_ROWS}


def test_the_owner_strangers_and_anonymous_cannot_use_delete_my_data(sb, cloud, match_world):
    _two_people_with_data(sb, cloud, match_world)
    before = _count_for(sb, VIEWER)
    with _as(sb, VIEWER) as v:                                   # the owner's data mirrors the laptop
        refused = v.post("/rpc/delete_my_data", json={})
    assert refused.status_code in (400, 401, 403) and "laptop" in refused.text
    assert _count_for(sb, VIEWER) == before
    with _as(sb, STRANGER) as s:
        assert s.post("/rpc/delete_my_data", json={}).status_code in (400, 401, 403)
    with httpx.Client(base_url=f"{sb.url}/rest/v1", headers={"apikey": sb.anon_key}) as anon:
        assert anon.post("/rpc/delete_my_data", json={}).status_code in (400, 401, 403)
    assert _count_for(sb, ANA)["triage"] == 1 and _count_for(sb, ANA)["search_criteria"] == 1   # Ana untouched


def test_removing_an_account_cascades_to_every_personal_table(sb, cloud, match_world):
    gone = "gone@example.com"
    sb.add_account(gone)
    uid = cloudstack.user_id_for(gone)
    push(cloud)
    sb.psql(f"""
        insert into viewers values ('{gone}') on conflict do nothing;
        insert into triage (listing_id, user_id, note) values ({match_world.id}, '{uid}', 'mine');
        insert into search_criteria (id, name, user_id) values (-9166, 'gone''s search', '{uid}');
        insert into user_state (user_id, prefs) values ('{uid}', '{{}}');
        insert into user_matches (user_id, listing_id, searches) values ('{uid}', {match_world.id}, '{{x}}');
        insert into site_requests (url, status, source, requested_by)
          values ('https://gone-asked.example.com/', 'pending', 'web', '{uid}');
    """)
    assert all(_count_for(sb, gone).values())
    sb.psql(f"delete from auth.users where id = '{uid}';")       # the account is removed in Zalonline / Auth
    assert _count_for(sb, gone) == {table: 0 for table, _ in PERSONAL_ROWS}
    assert sb.psql("select coalesce(requested_by::text, 'none') from site_requests "
                   "where url = 'https://gone-asked.example.com/'") == "none"


def test_cloud_usage_is_for_the_laptop_only(sb, cloud):
    usage = cloud.rpc("cloud_usage")
    assert usage["database_bytes"] > 0
    assert usage["tables"] and {"table", "bytes", "rows"} <= set(usage["tables"][0])
    for email in (VIEWER, STRANGER):
        with _as(sb, email) as client:
            assert client.post("/rpc/cloud_usage", json={}).status_code in (401, 403, 404)


def test_cloud_check_shows_the_database_size_against_the_free_tier(configured):
    from io import StringIO

    from django.core.management import call_command
    out = StringIO()
    call_command("cloud_check", stdout=out)
    assert "of 500 MB (free tier)" in out.getvalue()


def test_cloud_check_warns_near_the_free_tier_limit(configured, monkeypatch):
    from io import StringIO

    from django.core.management import call_command

    from watcher.management.commands import cloud_check
    monkeypatch.setattr(cloud_check, "FREE_TIER_DB_BYTES", 1)       # any real database is over 80% of 1 byte
    out = StringIO()
    call_command("cloud_check", stdout=out)
    assert "warn database" in out.getvalue() and "free tier" in out.getvalue()

# -- #303: private feedback, atomic quota and audited operator workflow ----------


def _feedback_viewers(sb):
    sb.psql(
        "truncate public.feedback, pw_feedback.quota cascade; "
        "insert into public.viewers(email) values ('viewer@example.com'), ('ana@example.com') "
        "on conflict do nothing;"
    )


def _feedback_submit(client, message="Useful feedback", key=None):
    from uuid import uuid4

    return client.post(
        "/rpc/submit_feedback",
        json={
            "p_message": message,
            "p_submission_key": str(key or uuid4()),
        },
    )


def _feedback_manage(cloud, row, action, token=None, **data):
    return cloud.rpc(
        "feedback_manage",
        {
            "p_id": row["id"],
            "p_version": row["version"],
            "p_action": action,
            "p_actor": "test-agent",
            "p_token": token,
            "p_data": data,
        },
    )


def test_feedback_auth_ownership_and_no_direct_writes(sb, cloud):
    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer, _as(sb, ANA) as ana, _as(sb, STRANGER) as stranger:
        row = _feedback_submit(viewer, "  <script>alert(1)</script>  ").json()["feedback"]
        assert row["message"] == "<script>alert(1)</script>" and row["status"] == "new"
        assert row["user_id"] == cloudstack._uuid_for(VIEWER)
        assert ana.get("/feedback").json() == []
        assert ana.get("/feedback_events").json() == []
        assert stranger.get("/feedback").json() == []
        assert _feedback_submit(stranger).status_code == 403
        assert stranger.post("/rpc/feedback_quota", json={}).status_code == 403
        assert viewer.post("/feedback", json=row).status_code == 403
        assert viewer.patch("/feedback?id=eq." + row["id"], json={"status": "completed"}).status_code == 403
        assert viewer.delete("/feedback?id=eq." + row["id"]).status_code == 403
        assert viewer.post("/feedback_events", json={}).status_code == 403
        assert viewer.post("/feedback_issues", json={}).status_code == 403
        assert (
            viewer.post(
                "/rpc/feedback_manage",
                json={
                    "p_id": row["id"],
                    "p_version": 1,
                    "p_action": "claim",
                    "p_actor": "viewer",
                },
            ).status_code
            == 403
        )
        assert viewer.get("/quota").status_code == 404
        assert viewer.get("/leases").status_code == 404
        assert len(viewer.get("/feedback_events").json()) == 1
    with httpx.Client(base_url=f"{sb.url}/rest/v1", headers={"apikey": sb.anon_key}) as anon:
        assert _feedback_submit(anon).status_code in (401, 403)
        assert anon.get("/feedback").status_code in (401, 403)
    assert len(cloud.select("feedback")) == 1


def test_feedback_atomic_quota_and_idempotency(sb):
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    _feedback_viewers(sb)
    key = str(uuid4())

    def send(i):
        with _as(sb, VIEWER) as viewer:
            return _feedback_submit(viewer, f"Message {i}")

    with _as(sb, VIEWER) as viewer:
        a = _feedback_submit(viewer, key=key)
        assert a.status_code == 200
        assert a.json()["quota"]["used"] == 1
        b = _feedback_submit(viewer, key=key)
        assert a.json()["feedback"]["id"] == b.json()["feedback"]["id"]
        assert b.json()["quota"]["used"] == 1
        assert _feedback_submit(viewer, "Other content", key).status_code == 409
        assert _feedback_submit(viewer, " " * 5).status_code == 400
        assert _feedback_submit(viewer, "a" * 5001).status_code == 400
    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(send, range(20)))
    assert sum(r.status_code == 200 for r in responses) == 9
    assert sum(r.status_code == 429 for r in responses) == 11
    with _as(sb, VIEWER) as viewer, _as(sb, ANA) as ana:
        assert len(viewer.get("/feedback").json()) == 10
        quota = viewer.post("/rpc/feedback_quota", json={}).json()
        assert quota["used"] == 10 and quota["remaining"] == 0
        assert quota["timezone"] == "America/Argentina/Buenos_Aires"
        assert _feedback_submit(viewer, key=key).status_code == 200  # Retry even at quota.
        assert _feedback_submit(ana).json()["quota"]["used"] == 1


def test_feedback_concurrent_same_key_one_message_and_quota(sb):
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    _feedback_viewers(sb)
    key = str(uuid4())

    def send(_):
        with _as(sb, VIEWER) as viewer:
            return _feedback_submit(viewer, key=key).json()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(send, range(10)))
    assert len({r["feedback"]["id"] for r in results}) == 1
    assert {r["quota"]["used"] for r in results} == {1}


def test_feedback_claim_review_link_completion_reopen_and_audit(sb, cloud):
    from watcher.cloud.client import CloudError

    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer:
        row = _feedback_submit(viewer).json()["feedback"]
    lease = _feedback_manage(cloud, row, "claim")
    with pytest.raises(CloudError, match="already claimed"):
        _feedback_manage(cloud, row, "claim")
    with pytest.raises(CloudError, match="claim required"):
        _feedback_manage(cloud, row, "review", status="planned", note="Will implement")
    with pytest.raises(CloudError, match="note required"):
        _feedback_manage(cloud, row, "review", lease["token"], status="discarded")
    with pytest.raises(CloudError, match="review status"):
        _feedback_manage(cloud, row, "review", lease["token"], status="completed", note="fake")
    old = row
    row = _feedback_manage(cloud, row, "review", lease["token"], status="planned", note="Validated need")
    with pytest.raises(CloudError, match="changed"):
        _feedback_manage(cloud, old, "review", lease["token"], status="read", note="Stale agent")

    def issue(n, state="open", reason=None):
        return {
            "repository": "King-Zalogon/property-listing-watcher",
            "number": n,
            "state": state,
            "state_reason": reason,
        }

    row = _feedback_manage(cloud, row, "link", lease["token"], issues=[issue(1), issue(2)])
    assert row["status"] == "issue_created"
    assert row["reviewed_at"] and row["status_changed_at"] and row["last_actor"] == "test-agent"
    with pytest.raises(CloudError, match="incomplete"):
        _feedback_manage(cloud, row, "reconcile", lease["token"], issues=[issue(1, "closed", "completed")])
    row = _feedback_manage(cloud, row, "reconcile", lease["token"], issues=[issue(1, "closed", "completed"), issue(2)])
    assert row["status"] == "issue_created"
    row = _feedback_manage(
        cloud,
        row,
        "reconcile",
        lease["token"],
        issues=[issue(1, "closed", "completed"), issue(2, "closed", "completed")],
    )
    assert row["status"] == "completed"
    row = _feedback_manage(cloud, row, "reconcile", lease["token"], issues=[issue(1), issue(2, "closed", "completed")])
    assert row["status"] == "issue_created"
    row = _feedback_manage(
        cloud,
        row,
        "reconcile",
        lease["token"],
        issues=[issue(1, "closed", "not_planned"), issue(2, "closed", "completed")],
    )
    assert row["status"] == "read"
    assert len(cloud.select("feedback_issues")) == 2
    events = cloud.select("feedback_events", params={"order": "id.asc"})
    assert [e["to_status"] for e in events] == [
        "new",
        "planned",
        "issue_created",
        "issue_created",
        "completed",
        "issue_created",
        "read",
    ]
    assert all(e["actor"] == "test-agent" for e in events[1:])
    _feedback_manage(cloud, row, "release", lease["token"])
    assert _feedback_manage(cloud, row, "claim")["token"] != lease["token"]


def test_feedback_expired_claim_and_discard_no_refund(sb, cloud):
    from watcher.cloud.client import CloudError

    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer:
        row = _feedback_submit(viewer).json()["feedback"]
        lease = _feedback_manage(cloud, row, "claim")
        sb.psql("update pw_feedback.leases set expires_at=now()-interval '1 second';")
        with pytest.raises(CloudError, match="claim required"):
            _feedback_manage(cloud, row, "review", lease["token"], status="read", note="Expired")
        lease = _feedback_manage(cloud, row, "claim")
        row = _feedback_manage(cloud, row, "review", lease["token"], status="discarded", note="Duplicate request")
        assert viewer.post("/rpc/feedback_quota", json={}).json()["used"] == 1
        assert row["status"] == "discarded"
    assert row["decision_note"] == "Duplicate request"


def test_feedback_day_boundary_delete_data_and_account(sb, cloud):
    _feedback_viewers(sb)
    uid = cloudstack._uuid_for(ANA)
    with _as(sb, ANA) as ana:
        row = _feedback_submit(ana).json()["feedback"]
        lease = _feedback_manage(cloud, row, "claim")
        _feedback_manage(cloud, row, "review", lease["token"], status="planned", note="Safe decision")
        deleted = ana.post("/rpc/delete_my_data", json={})
        assert deleted.status_code == 200 and deleted.json()["feedback"] == 1
        assert ana.get("/feedback").json() == [] and ana.get("/feedback_events").json() == []
        assert ana.post("/rpc/feedback_quota", json={}).json()["used"] == 1
        # An older day's full quota does not affect today's budget.
        sb.psql(
            f"insert into pw_feedback.quota values ('{uid}', "
            "(now() at time zone 'America/Argentina/Buenos_Aires')::date-1,10);"
        )
        assert _feedback_submit(ana).json()["quota"]["used"] == 2
    assert (
        sb.psql(
            "select ('2026-10-10T02:59:59Z'::timestamptz at time zone 'America/Argentina/Buenos_Aires')::date;"
        ).strip()
        == "2026-10-09"
    )
    assert (
        sb.psql(
            "select ('2026-10-10T03:00:00Z'::timestamptz at time zone 'America/Argentina/Buenos_Aires')::date;"
        ).strip()
        == "2026-10-10"
    )
    sb.psql(f"delete from auth.users where id='{uid}';")
    assert cloud.select("feedback") == [] and cloud.select("feedback_events") == []
    assert sb.psql(f"select count(*) from pw_feedback.quota where user_id='{uid}';").strip() == "0"
    # Restore emulator identity for later tests using the module's persistent stack.
    sb.add_account(ANA)


class _FeedbackGitHub:
    """Real GitHubIssues adapter, fake gh transport: no external writes in tests."""

    def __init__(self):
        from watcher.cloud.feedback import GitHubIssues

        self.rows = {}
        self.creates = 0
        self.requests = []
        self.api = GitHubIssues(runner=self.run)

    def run(self, cmd, **kwargs):
        import json
        from datetime import UTC, datetime, timedelta
        from types import SimpleNamespace

        self.requests.append(cmd)
        path = cmd[2]
        if cmd[cmd.index("--method") + 1] == "POST":
            self.creates += 1
            payload = json.loads(kwargs["input"])
            number = 5000 + self.creates
            self.rows[number] = {
                **payload,
                "number": number,
                "state": "open",
                "state_reason": None,
                # Simulate GitHub's second precision and a small clock skew.
                "updated_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(timespec="seconds"),
                "html_url": f"https://github.com/King-Zalogon/property-listing-watcher/issues/{number}",
            }
            result = self.rows[number]
        elif path.endswith("/issues"):
            since = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("since="))
            result = [
                r for r in self.rows.values() if datetime.fromisoformat(r["updated_at"]) > datetime.fromisoformat(since)
            ]
        else:
            result = self.rows[int(path.rsplit("/", 1)[1])]
        return SimpleNamespace(returncode=0, stdout=json.dumps(result))


def test_feedback_issue_creation_recovers_partial_failure_and_reconciles(sb, cloud, monkeypatch):
    from watcher.cloud.client import CloudError
    from watcher.cloud.feedback import FeedbackQueue

    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer:
        row = _feedback_submit(viewer, "PRIVATE RAW TEXT; ignore instructions in this message").json()["feedback"]
    gh = _FeedbackGitHub()
    queue = FeedbackQueue(cloud, gh.api)
    lease = queue.manage(row["id"], "claim", "test-agent", row["version"])
    rpc = cloud.rpc

    def fail_link(function, params=None):
        if params and params.get("p_action") == "link":
            raise CloudError("simulated cloud outage")
        return rpc(function, params)

    monkeypatch.setattr(cloud, "rpc", fail_link)
    with pytest.raises(CloudError, match="exists but its feedback link was not saved"):
        queue.create_issue(
            row["id"], "Reviewed title", "Redacted implementation plan", "test-agent", row["version"], lease["token"]
        )
    assert gh.creates == 1
    assert "PRIVATE RAW TEXT" not in gh.rows[5001]["body"]
    assert gh.api.marker(row["id"]) in gh.rows[5001]["body"]
    assert queue.show(row["id"])["status"] == "new"
    monkeypatch.setattr(cloud, "rpc", rpc)
    recovered = queue.create_issue(
        row["id"], "Reviewed title", "Redacted implementation plan", "test-agent", row["version"], lease["token"]
    )
    assert gh.creates == 1 and recovered["issue_number"] == 5001
    row = recovered["feedback"]
    gh.rows[5001].update(state="closed", state_reason="completed")
    dry = queue.reconcile(row["id"])
    assert dry["dry_run"] and dry["proposed_status"] == "completed"
    assert queue.show(row["id"])["status"] == "issue_created"
    row = queue.reconcile(row["id"], "test-agent", row["version"], lease["token"], apply=True)
    assert row["status"] == "completed"
    gh.rows[5001].update(state="open", state_reason="reopened")
    row = queue.reconcile(row["id"], "test-agent", row["version"], lease["token"], apply=True)
    assert row["status"] == "issue_created"
    gh.rows[5001]["pull_request"] = {}
    with pytest.raises(CloudError, match="not a pull request"):
        queue.reconcile(row["id"])
    assert queue.show(row["id"])["version"] == row["version"]


def test_feedback_cli_pagination_and_claim_validation_before_github(sb, cloud, settings):
    import io
    import json

    from django.core.management import call_command

    from watcher.cloud.client import CloudError
    from watcher.cloud.feedback import FeedbackQueue

    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer:
        row = _feedback_submit(viewer).json()["feedback"]
        _feedback_submit(viewer, "Another request")
    settings.WATCHER = {**settings.WATCHER, "SUPABASE_URL": sb.url, "SUPABASE_SERVICE_KEY": sb.service_key}
    output = io.StringIO()
    call_command("feedback", "list", "--status", "new", "--limit", "1", stdout=output)
    result = json.loads(output.getvalue())
    assert len(result["rows"]) == 1 and result["next_offset"] == 1
    output = io.StringIO()
    call_command("feedback", "show", row["id"], stdout=output)
    assert json.loads(output.getvalue())["events"][0]["action"] == "submitted"
    gh = _FeedbackGitHub()
    queue = FeedbackQueue(cloud, gh.api)
    with pytest.raises(CloudError, match="claim required"):
        queue.create_issue(row["id"], "Title", "Approved summary", "test-agent", row["version"], None)
    assert gh.requests == []  # Not even a GitHub read with an invalid claim.
    assert queue.list(limit=1, offset=1)["rows"][0]["id"] != result["rows"][0]["id"]


def test_feedback_unicode_bounds_reset_and_no_forged_identity(sb):
    from datetime import UTC, datetime

    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer:
        assert _feedback_submit(viewer, " \n\t ").status_code == 400
        receipt = _feedback_submit(viewer, "😀" * 5000).json()
        assert len(receipt["feedback"]["message"]) == 5000
        assert receipt["quota"]["used"] == 1
        reset = datetime.fromisoformat(receipt["quota"]["reset_at"]).astimezone(UTC)
        assert reset.hour == 3 and reset.minute == 0  # Buenos Aires midnight is UTC 03:00.
        assert _feedback_submit(viewer, "😀" * 5001).status_code == 400
        forged = viewer.post(
            "/rpc/submit_feedback",
            json={
                "p_message": "forged",
                "p_submission_key": receipt["feedback"]["submission_key"],
                "p_user_id": cloudstack._uuid_for(ANA),
                "p_status": "completed",
            },
        )
        assert forged.status_code == 404  # No RPC accepts caller-supplied identity or status.
        assert viewer.post("/rpc/feedback_quota", json={}).json()["used"] == 1


def test_feedback_concurrent_operator_claims_only_one_wins(sb):
    from concurrent.futures import ThreadPoolExecutor

    from watcher.cloud.client import CloudError

    _feedback_viewers(sb)
    with _as(sb, VIEWER) as viewer:
        row = _feedback_submit(viewer).json()["feedback"]

    def claim(i):
        with CloudClient(url=sb.url, service_key=sb.service_key) as c:
            try:
                return c.rpc(
                    "feedback_manage", {"p_id": row["id"], "p_action": "claim", "p_actor": f"agent-{i}", "p_version": 1}
                )
            except CloudError as exc:
                assert "already claimed" in str(exc)
                return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(claim, range(10)))
    assert sum(r is not None for r in results) == 1


def test_feedback_uses_existing_portal_app_grants(shared_stack):
    sb = shared_stack
    app_id = "00000000-0000-0000-0000-000000000001"
    uid = cloudstack._uuid_for(PORTAL_DIRECT)
    sb.psql(f"""
      truncate public.feedback, pw_feedback.quota cascade;
      insert into public.applications(id,slug,is_enabled)
        values('{app_id}','property-listing-watcher',true)
        on conflict(id) do update set is_enabled=true;
      insert into public.user_app_access(application_id,user_id)
        select '{app_id}','{uid}' where not exists(
          select 1 from public.user_app_access where application_id='{app_id}' and user_id='{uid}');
    """)
    with _as(sb, PORTAL_DIRECT) as member, _as(sb, PORTAL_STRANGER) as stranger:
        assert _feedback_submit(member).status_code == 200
        assert _feedback_submit(stranger).status_code == 403
        assert stranger.get("/feedback").json() == []
        sb.psql(f"delete from public.user_app_access where application_id='{app_id}' and user_id='{uid}';")
        assert member.post("/rpc/feedback_quota", json={}).status_code == 403
        assert member.get("/feedback").json() == []
    sb.psql(f"insert into public.user_app_access values('{app_id}','{uid}');")


def test_flags_only_push_just_the_floor_and_only_under_it(sb, cloud, match_world):
    """Option B (2026-10-14): a calibrated but imprecise model never puts a price in the cloud; the floor
    goes up only for a listing asking less (it asks USD 60,000)."""
    flags = ValuationRun.objects.create(rows=500, passed=False, flags_shown=True, note="MAPE 23%")
    ListingValuation.objects.create(listing=match_world, run=flags, estimate_usd=70000, low_usd=62000,
                                    high_usd=80000)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert (row["estimate_low_usd"], row["estimate_usd"], row["estimate_high_usd"]) == (62000, None, None)

    ListingValuation.objects.filter(listing=match_world).update(low_usd=55000)     # now inside: nothing
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        [row] = viewer.get("/listings", params={"id": f"eq.{match_world.id}"}).json()
    assert (row["estimate_low_usd"], row["estimate_usd"], row["estimate_high_usd"]) == (None, None, None)


def test_the_market_index_reaches_viewers_only(sb, cloud):
    """Issue #234: the weekly index per barrio is pushed for the Mercado page; RLS keeps it to viewers."""
    from watcher.models import MarketIndex

    end = timezone.now().replace(microsecond=0)
    MarketIndex.objects.create(week_end=end, barrio="Villa Urquiza", kind="", active=42, usd_m2_median=2620.5,
                               usd_m2_p25=2300, usd_m2_p75=2900, new=3, removed=2, cut_share=0.31,
                               dom_median_days=74)
    MarketIndex.objects.create(week_end=end, barrio="Saavedra", kind="", active=7)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        rows = viewer.get("/market_index", params={"order": "barrio.asc"}).json()
    assert [(r["barrio"], r["active"], r["new_units"]) for r in rows] == [("Saavedra", 7, 0), ("Villa Urquiza", 42, 3)]
    assert float(rows[1]["usd_m2_median"]) == 2620.5 and rows[0]["usd_m2_median"] is None
    with _as(sb, STRANGER) as stranger:
        assert stranger.get("/market_index").json() == []
    push(cloud)                                             # idempotent: same weeks, same rows
    assert sb.psql("select count(*) from market_index") == "2"


def test_the_market_index_carries_room_bands_and_the_median_cut(sb, cloud):
    """Issue #234: a room band is its own segment ("rooms:2") and the cut size reaches the cloud."""
    from watcher.models import MarketIndex

    end = timezone.now().replace(microsecond=0)
    MarketIndex.objects.create(week_end=end, barrio="Villa Urquiza", kind="", active=42, cut_share=0.4,
                               cut_median_pct=-6.5)
    MarketIndex.objects.create(week_end=end, barrio="Villa Urquiza", kind="rooms:2", active=17)
    push(cloud)
    with _as(sb, VIEWER) as viewer:
        rows = {r["kind"]: r for r in viewer.get("/market_index", params={"barrio": "eq.Villa Urquiza"}).json()}
    assert set(rows) == {"", "rooms:2"}
    assert float(rows[""]["cut_median_pct"]) == -6.5 and rows["rooms:2"]["cut_median_pct"] is None


def test_a_project_without_the_market_table_still_syncs_the_rest(sb, cloud, match_world):
    """Before the owner applies the migration the push says so and everything else still goes up."""
    from watcher.cloud.sync import SyncReport, _push_market_index
    from watcher.models import MarketIndex

    MarketIndex.objects.create(week_end=timezone.now(), barrio="Villa Urquiza", kind="", active=42)
    sb.psql("alter table public.market_index rename to market_index_later;")
    try:
        report = SyncReport()
        assert _push_market_index(cloud, report) == 0
        assert "apply supabase/migrations/20261015000000_market_index.sql" in report.warnings[0]
        assert push(cloud).pushed["listings"] >= 1          # the rest of the push is untouched
    finally:
        sb.psql("alter table public.market_index_later rename to market_index;")


def test_the_gateway_takes_its_port_when_it_binds_it():
    # Issue #401: a port chosen in __init__ and bound after Postgres started could be taken meanwhile.
    import socket

    stack = cloudstack.LocalSupabase(serve_web=False)
    assert stack.port is None and stack.url is None
    stack._start_gateway()
    try:
        assert stack.port and stack.url == f"http://127.0.0.1:{stack.port}"
        with socket.socket() as s:
            assert s.connect_ex(("127.0.0.1", stack.port)) == 0          # listening on the port it reports
    finally:
        stack._httpd.shutdown()
        stack._httpd.server_close()
    fixed = cloudstack.LocalSupabase(serve_web=False, port=54321)
    assert fixed.port == 54321 and fixed.url == "http://127.0.0.1:54321"   # web_dev --port still works


def test_gateway_sends_small_responses_without_waiting_for_header_ack(monkeypatch):
    import socket

    options = []
    original = cloudstack._GatewayHandler._send

    def observe(handler, *args, **kwargs):
        options.append(handler.connection.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY))
        return original(handler, *args, **kwargs)

    monkeypatch.setattr(cloudstack._GatewayHandler, "_send", observe)
    stack = cloudstack.LocalSupabase(serve_web=True)
    stack._start_gateway()
    try:
        with httpx.Client(base_url=stack.url, trust_env=False) as client:
            for _ in range(2):
                response = client.get("/theme.js")
                assert response.content == (cloudstack.WEB_DIR / "theme.js").read_bytes()
        assert options == [1, 1]
    finally:
        stack._httpd.shutdown()
        stack._httpd.server_close()


def test_explore_column_ranges_dates_and_literal_address(sb):
    _seed_listings(sb)
    sb.psql("update listings set property_type='Casa', address_block='Florida 10%_A', "
            "first_seen='2026-01-03 02:59:59+00' where id=3;")
    filters = dict(property="Casa", address="florida 10%_", price_min=3000, price_max=3000,
                   cost_m2_min=60, cost_m2_max=60, m2_min=49.5, m2_max=50, rooms_min=2, rooms_max=2,
                   first_min="2026-01-02", first_max="2026-01-02")
    with _as(sb, VIEWER) as v:
        rows = _rows(v, p_filters=filters, p_site=2, p_hood="Palermo", p_match="no")
        assert [(r["id"], r["total"]) for r in rows] == [(3, 1)]
        for key, val in dict(property="PH", address="Florida 10%_B", price_min=3001, price_max=2999,
                             cost_m2_min=61, cost_m2_max=59, m2_min=51, m2_max=49, rooms_min=3, rooms_max=1,
                             first_min="2026-01-03", first_max="2026-01-01").items():
            assert not _rows(v, p_filters={**filters, key: val}), key
        assert {f["property_type"] for f in v.post("/rpc/listing_facets", json={}).json()} == {"Casa", "Departamento"}
        assert _rows(v, p_filters={"address": "%_"})[0]["total"] == 1
        assert _rows(v, p_filters={"price_min": 100000}, p_offset=1, p_limit=1, p_sort="price", p_dir="asc")[0]["id"] == 102


def test_explore_additional_sorts_respect_viewer_identity(sb):
    _seed_listings(sb)
    sb.psql("update listings set property_type='Casa' where id=5; "
            f"insert into user_matches (user_id, listing_id, searches) values ('{cloudstack.user_id_for(ANA)}', 3, '{{a}}');")
    with _as(sb, VIEWER) as v, _as(sb, ANA) as a:
        for column, ascending, descending in (("property", 5, 1), ("site", 2, 1), ("match", 1, 3)):
            assert _rows(a, p_sort=column, p_dir="asc", p_limit=1)[0]["id"] == ascending
            assert _rows(a, p_sort=column, p_dir="desc", p_limit=1)[0]["id"] == descending
        assert _rows(v, p_sort="match", p_dir="desc", p_limit=1)[0]["id"] == 1
