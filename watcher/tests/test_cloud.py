"""Cloud copy: row-level security and laptop<->cloud sync, against the local
Supabase emulator (real Postgres + PostgREST). Skipped when the binaries
aren't installed (scripts/get-postgrest.sh + a Postgres server)."""
import os
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from django.utils import timezone

from watcher.cloud.client import CloudClient
from watcher.cloud.sync import pull_triage, push, sync
from watcher.devtools import cloudstack
from watcher.models import Listing, Observation

_ok, _why = cloudstack.available()
if not _ok and os.environ.get("PW_REQUIRE_CLOUDSTACK"):  # CI: never skip silently
    raise RuntimeError(f"PW_REQUIRE_CLOUDSTACK is set but the emulator is unavailable: {_why}")
pytestmark = pytest.mark.skipif(not _ok, reason=f"local Supabase emulator unavailable: {_why}")

VIEWER = "viewer@example.com"
STRANGER = "stranger@example.com"
TABLES = "viewers, sites, listings, price_points, triage, runs, site_requests, sync_meta"


@pytest.fixture(scope="module")
def stack():
    with cloudstack.LocalSupabase(users={VIEWER: "pw", STRANGER: "pw"}, serve_web=False) as sb:
        yield sb


@pytest.fixture
def sb(stack, settings, db):
    stack.psql(f"truncate {TABLES} restart identity cascade;")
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
