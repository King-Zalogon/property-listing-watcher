"""Instant push alerts (Issue #239), with a fake transport: nothing leaves the machine."""
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from watcher.models import (
    Currency,
    Listing,
    ListingStatus,
    ListingValuation,
    Notification,
    Observation,
    Operation,
    Property,
    SearchCriteria,
    Site,
    SiteHealth,
    ValuationRun,
)
from watcher.notify.push import NtfyChannel, PushMessage, TelegramChannel, configured_channels
from watcher.services.changes import detect_price_change
from watcher.services.ingest import RunReport
from watcher.services.push_alerts import in_quiet_hours, run_push_alerts

BA = ZoneInfo("America/Argentina/Buenos_Aires")
NOON = datetime(2026, 10, 8, 12, 0, tzinfo=BA)


class FakeTransport:
    def __init__(self, status=200):
        self.calls, self.status = [], status

    def __call__(self, method, url, json=None, headers=None):
        self.calls.append((method, url, json, headers or {}))
        return self.status if not callable(self.status) else self.status(url)


@pytest.fixture
def transport():
    return FakeTransport()


@pytest.fixture
def ntfy(transport):
    return NtfyChannel("https://ntfy.example", "my-topic", transport=transport)


@pytest.fixture
def world(db, settings):
    settings.WATCHER = {**settings.WATCHER, "WEB_URL": "https://viewer.example", "PUSH_QUIET_HOURS": "",
                        "PUSH_PRICE_DROPS": True, "PUSH_MIN_DROP_PCT": 3, "PUSH_MAX_PER_RUN": 10,
                        "PUSH_HEARTBEAT": False}
    SearchCriteria.objects.create(name="Urquiza", enabled=True, neighborhoods=["Villa Urquiza"],
                                  operation_type=Operation.SALE, price_currency=Currency.USD,
                                  price_min=45000, price_max=80000, m2_min=35)
    return {name: Site.objects.create(name=name, base_url=f"https://{name}.example", platform="tokko")
            for name in ("Hakim", "Mandia", "Elite")}


def _listing(site, pid, price=60000, prop=None, photo="", **obs):
    listing = Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"{site.base_url}/p/{pid}",
        operation_type=Operation.SALE, property_type="Departamento", neighborhood="Villa Urquiza",
        address_block="Monroe al 5100", property=prop)
    Observation.objects.create(listing=listing, native_price=Decimal(price), native_currency=Currency.USD,
                               covered_m2=Decimal("50"), surface_kind="covered", rooms=2,
                               main_photo_url=photo, **obs)
    return listing


def _bodies(transport):
    return [json for _, _, json, _ in transport.calls]


def test_one_message_per_unit_not_per_agency(world, transport, ntfy):
    unit = Property.objects.create()
    _listing(world["Hakim"], "1", 62000, unit)
    _listing(world["Mandia"], "2", 60000, unit)       # the same flat, cheaper here: it leads
    _listing(world["Elite"], "3", 70000)               # another flat
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 2
    titles = sorted(b["title"] for b in _bodies(transport))
    assert titles == ["NUEVA · Departamento · Villa Urquiza · USD 60.000",
                      "NUEVA · Departamento · Villa Urquiza · USD 70.000"]
    lead = next(b for b in _bodies(transport) if "60.000" in b["title"])
    assert "Mandia · también en Hakim" in lead["message"]
    # A third agency publishing the same flat later sends nothing.
    _listing(world["Elite"], "4", 61000, unit)
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 0
    assert len(transport.calls) == 2


def test_message_content_and_links(world, transport, ntfy):
    li = _listing(world["Hakim"], "1", 60000, photo="https://img.example/1.jpg",
                  expensas_ars=Decimal("125000"), garage=True, age_years=12)
    run = ValuationRun.objects.create(rows=500, passed=True)
    ListingValuation.objects.create(listing=li, run=run, estimate_usd=72000, low_usd=64000, high_usd=81000)
    run_push_alerts([], channels=[ntfy], now=NOON)
    [body] = _bodies(transport)
    assert body["topic"] == "my-topic"
    assert body["click"] == f"https://viewer.example/#/listing/{li.pk}"
    assert body["attach"] == "https://img.example/1.jpg"
    assert body["actions"] == [{"action": "view", "label": "Fuente", "url": li.canonical_url}]
    msg = body["message"]
    assert "Monroe al 5100 · 50 m² · 2 amb." in msg
    assert "USD 1.200/m²" in msg
    assert "Por debajo del rango (estimado USD 64.000–USD 81.000)" in msg
    assert "expensas ARS 125.000 · cochera · 12 años" in msg
    assert "Coincide con: Urquiza" in msg


def test_estimates_from_a_failed_model_are_not_mentioned(world, transport, ntfy):
    li = _listing(world["Hakim"], "1")
    run = ValuationRun.objects.create(rows=500, passed=False)
    ListingValuation.objects.create(listing=li, run=run, estimate_usd=72000, low_usd=64000, high_usd=81000)
    run_push_alerts([], channels=[ntfy], now=NOON)
    assert "rango" not in _bodies(transport)[0]["message"]


def test_flags_only_say_below_expected_without_a_price(world, transport, ntfy):
    """Option B (2026-10-14): no estimate or range in the message, only the flag, and only under the floor."""
    li = _listing(world["Hakim"], "1", 60000)
    other = _listing(world["Mandia"], "2", 75000)
    run = ValuationRun.objects.create(rows=500, passed=False, flags_shown=True)
    ListingValuation.objects.create(listing=li, run=run, estimate_usd=72000, low_usd=64000, high_usd=81000)
    ListingValuation.objects.create(listing=other, run=run, estimate_usd=72000, low_usd=64000, high_usd=81000)
    run_push_alerts([], channels=[ntfy], now=NOON)
    bodies = {b["click"].rsplit("/", 1)[1]: b["message"] for b in _bodies(transport)}
    assert "Por debajo de lo esperado para unidades parecidas" in bodies[str(li.pk)]
    assert "Por debajo de lo esperado" not in bodies[str(other.pk)]
    assert not any("rango" in m or "72.000" in m for m in bodies.values())


def test_the_message_states_the_price_cuts_like_the_listing_page(world, transport, ntfy):
    """Issue #235: the same facts as the viewer's Negociación card, in one line."""
    from datetime import timedelta

    li = _listing(world["Hakim"], "1", 84000)
    first = li.observations.get()
    Observation.objects.filter(pk=first.pk).update(scraped_at=NOON - timedelta(days=12))
    for days, price in ((8, 82000), (0, 78500)):
        Observation.objects.create(listing=li, native_price=Decimal(price), native_currency="USD",
                                   covered_m2=Decimal("50"), surface_kind="covered",
                                   scraped_at=NOON - timedelta(days=days))
    run_push_alerts([], channels=[ntfy], now=NOON)
    assert "Bajó 2 veces (-6,5% desde el primer precio) · última baja hoy" in _bodies(transport)[0]["message"]


def test_price_cut_pushes_once_per_unit_and_price(world, transport, ntfy):
    li = _listing(world["Hakim"], "1", 70000)
    run_push_alerts([], channels=[ntfy], now=NOON)
    Observation.objects.create(listing=li, native_price=Decimal("66000"), native_currency=Currency.USD,
                               covered_m2=Decimal("50"), surface_kind="covered", rooms=2)
    report = RunReport(site=world["Hakim"])
    report.price_changes = [detect_price_change(li)]
    assert run_push_alerts([report], channels=[ntfy], now=NOON) == 1
    assert _bodies(transport)[-1]["title"].startswith("BAJÓ -6% · ")
    assert run_push_alerts([report], channels=[ntfy], now=NOON) == 0


def test_small_cuts_and_disabled_cuts_stay_quiet(world, transport, ntfy, settings):
    li = _listing(world["Hakim"], "1", 70000)
    run_push_alerts([], channels=[ntfy], now=NOON)
    Observation.objects.create(listing=li, native_price=Decimal("69000"), native_currency=Currency.USD,
                               covered_m2=Decimal("50"), surface_kind="covered", rooms=2)
    report = RunReport(site=world["Hakim"])
    report.price_changes = [detect_price_change(li)]                     # -1.4%: under the 3% floor
    assert run_push_alerts([report], channels=[ntfy], now=NOON) == 0
    settings.WATCHER = {**settings.WATCHER, "PUSH_MIN_DROP_PCT": 0, "PUSH_PRICE_DROPS": False}
    assert run_push_alerts([report], channels=[ntfy], now=NOON) == 0


def test_quiet_hours_hold_messages_until_after(world, transport, ntfy, settings):
    settings.WATCHER = {**settings.WATCHER, "PUSH_QUIET_HOURS": "23-8"}
    _listing(world["Hakim"], "1")
    night = datetime(2026, 10, 8, 2, 30, tzinfo=BA)
    assert run_push_alerts([], channels=[ntfy], now=night) == 0
    assert transport.calls == [] and not Notification.objects.exists()
    assert run_push_alerts([], channels=[ntfy], now=datetime(2026, 10, 8, 8, 5, tzinfo=BA)) == 1


@pytest.mark.parametrize("hour, spec, quiet", [(2, "23-8", True), (23, "23-8", True), (8, "23-8", False),
                                                (14, "13-15", True), (15, "13-15", False), (2, "", False)])
def test_in_quiet_hours(hour, spec, quiet):
    assert in_quiet_hours(datetime(2026, 10, 8, hour, 0, tzinfo=BA), spec) is quiet


def test_quiet_sites_and_dismissed_listings_never_push(world, transport, ntfy):
    _listing(world["Hakim"], "1")
    SiteHealth.objects.create(site=world["Mandia"], probation_runs_left=2)
    _listing(world["Mandia"], "2", 61000)
    Listing.objects.filter(pk=_listing(world["Elite"], "3", 62000).pk).update(dismissed_at=NOON)
    suspect = RunReport(site=world["Hakim"], quality_verdict="suspect")
    assert run_push_alerts([suspect], channels=[ntfy], now=NOON) == 0


def test_a_flood_is_capped(world, transport, ntfy, settings):
    settings.WATCHER = {**settings.WATCHER, "PUSH_MAX_PER_RUN": 3}
    for i in range(6):
        _listing(world["Hakim"], str(i), 60000 + i * 1000)
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 6
    titles = [b["title"] for b in _bodies(transport)]
    assert len(titles) == 3 and titles[-1] == "Y 4 más en esta corrida"
    assert Notification.objects.filter(kind="push_new").count() == 6       # the rest never re-push
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 0


def test_a_failed_send_is_retried_next_run(world, ntfy, transport):
    _listing(world["Hakim"], "1")
    transport.status = 500
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 0
    assert not Notification.objects.exists()
    transport.status = 200
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 1


def test_leaving_the_searches_and_coming_back_pushes_again(world, transport, ntfy):
    li = _listing(world["Hakim"], "1")
    run_push_alerts([], channels=[ntfy], now=NOON)
    Listing.objects.filter(pk=li.pk).update(status=ListingStatus.DELISTED)
    run_push_alerts([], channels=[ntfy], now=NOON)
    Listing.objects.filter(pk=li.pk).update(status=ListingStatus.ACTIVE)
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 1


def test_heartbeat_once_a_day(world, transport, ntfy, settings):
    settings.WATCHER = {**settings.WATCHER, "PUSH_HEARTBEAT": True}
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 1
    assert _bodies(transport)[0]["title"] == "Property Watcher sigue andando"
    assert run_push_alerts([], channels=[ntfy], now=NOON) == 0
    assert run_push_alerts([], channels=[ntfy], now=datetime(2026, 10, 9, 9, 0, tzinfo=BA)) == 1


# -- channels ------------------------------------------------------------------------------------

def test_telegram_sends_a_photo_with_an_escaped_caption():
    t = FakeTransport()
    msg = PushMessage(title="NUEVA · PH <3 amb>", lines=["a & b"], url="https://s/p/1",
                      app_url="https://v/#/listing/1", photo_url="https://img/1.jpg")
    assert TelegramChannel("TOKEN", "42", transport=t).send(msg)
    [(method, url, body, _)] = t.calls
    assert url == "https://api.telegram.org/botTOKEN/sendPhoto"
    assert body["chat_id"] == "42" and body["photo"] == "https://img/1.jpg" and body["parse_mode"] == "HTML"
    assert "<b>NUEVA · PH &lt;3 amb&gt;</b>" in body["caption"] and "a &amp; b" in body["caption"]
    assert '<a href="https://v/#/listing/1">Ver</a> · <a href="https://s/p/1">Fuente</a>' in body["caption"]


def test_telegram_falls_back_to_text_when_the_photo_fails():
    t = FakeTransport(status=lambda url: 400 if url.endswith("sendPhoto") else 200)
    msg = PushMessage(title="x", lines=["y"], photo_url="https://img/broken.jpg")
    assert TelegramChannel("T", "1", transport=t).send(msg)
    assert [url.rsplit("/", 1)[1] for _, url, _, _ in t.calls] == ["sendPhoto", "sendMessage"]


def test_one_channel_down_does_not_stop_the_other(world, transport, ntfy):
    def broken(*a, **k):
        raise OSError("network down")
    _listing(world["Hakim"], "1")
    assert run_push_alerts([], channels=[TelegramChannel("T", "1", transport=broken), ntfy], now=NOON) == 1
    assert len(transport.calls) == 1


def test_push_is_off_unless_configured(settings):
    settings.WATCHER = {**settings.WATCHER, "PUSH_CHANNELS": []}
    assert configured_channels() == []
    settings.WATCHER = {**settings.WATCHER, "PUSH_CHANNELS": ["telegram", "ntfy"], "TELEGRAM_BOT_TOKEN": "",
                        "TELEGRAM_CHAT_ID": "", "NTFY_TOPIC": "t", "NTFY_URL": "https://ntfy.sh"}
    assert [c.name for c in configured_channels()] == ["ntfy"]       # telegram lacks its secrets


def test_ntfy_sends_the_token_when_set():
    t = FakeTransport()
    NtfyChannel("https://ntfy.example", "topic", token="tk", transport=t).send(PushMessage(title="x"))
    assert t.calls[0][3] == {"Authorization": "Bearer tk"}
