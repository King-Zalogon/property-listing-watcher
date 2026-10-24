"""The UVA index from the BCRA (Issue #237): parsed from the API's series response, kept per day, refreshed by
cycle once a day after the crawl. Offline: the BCRA response is a fake shaped like the published API."""
from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command

from watcher.models import UvaDaily
from watcher.services import uva

# v4.0: the points nest under results[].detalle[]; v3.0 listed them under results[] directly.
V4 = {"status": 200, "metadata": {"resultset": {"count": 1, "offset": 0, "limit": 1000}},
      "results": [{"idVariable": 31, "detalle": [
          {"fecha": "2026-10-22", "valor": 1630.12}, {"fecha": "2026-10-23", "valor": 1631.4},
          {"fecha": "2026-10-24", "valor": "1632.65"}, {"fecha": "garbage", "valor": 1}, {"fecha": "2026-10-25"},
          {"fecha": "2026-10-26", "valor": -3}]}]}
V3 = {"status": 200, "results": [{"idVariable": 31, "fecha": "2026-10-23", "valor": 1631.4}]}


def test_the_series_reads_both_api_shapes_and_skips_what_it_cannot_read():
    assert uva.parse_series(V4) == [(date(2026, 10, 22), Decimal("1630.12")), (date(2026, 10, 23), Decimal("1631.4")),
                                    (date(2026, 10, 24), Decimal("1632.65"))]
    assert uva.parse_series(V3) == [(date(2026, 10, 23), Decimal("1631.4"))]
    assert uva.parse_series({"status": 400, "errorMessages": ["x"]}) == []
    assert uva.parse_series([]) == uva.parse_series(None) == []


def test_a_refresh_asks_only_for_the_missing_days_and_never_overwrites_one(db):
    urls = []

    def get_json(url):
        urls.append(url)
        return V4

    assert uva.refresh(today=date(2026, 10, 24), get_json=get_json) == (3, 3)
    assert "/monetarias/31?desde=2026-07-26&hasta=2026-10-24" in urls[0]         # the first time: 90 days back
    UvaDaily.objects.filter(date=date(2026, 10, 24)).update(value=Decimal("1"))
    assert uva.refresh(today=date(2026, 10, 26), get_json=get_json) == (0, 0)   # older days in a reply: ignored
    assert "desde=2026-10-25&hasta=2026-10-26" in urls[1]                       # from the day after the newest
    assert UvaDaily.objects.get(date=date(2026, 10, 24)).value == Decimal("1")   # kept as stored
    assert uva.refresh(today=date(2026, 10, 24), get_json=get_json) == (0, 0)   # nothing to ask for
    assert len(urls) == 2


def test_the_refresh_is_due_daily_and_can_be_disabled(db, settings):
    settings.WATCHER = {**settings.WATCHER, "UVA_EVERY_DAYS": 1}
    assert uva.due()
    uva.mark_refreshed()
    assert not uva.due()
    settings.WATCHER = {**settings.WATCHER, "UVA_EVERY_DAYS": 0}
    assert not uva.due()


def test_cycle_refreshes_the_uva_after_the_crawl_once_a_day(db, settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "UVA_EVERY_DAYS": 1, "REQUEST_DELAY_SECONDS": 0}
    calls = []
    monkeypatch.setattr("watcher.services.uva._http_get_json", lambda url: calls.append(url) or V4)
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert "== uva" in out.getvalue() and "new UVA day(s) (3 in the response)" in out.getvalue()
    call_command("cycle", "--no-cloud", stdout=StringIO())
    call_command("cycle", "--no-cloud", "--no-crawl", stdout=StringIO())
    assert len(calls) == 1                                 # refreshed today; --no-crawl never asks


def test_a_source_that_is_down_is_a_warning_and_is_asked_again_next_cycle(db, settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "UVA_EVERY_DAYS": 1, "REQUEST_DELAY_SECONDS": 0}

    def down(url):
        raise OSError("connection refused")

    monkeypatch.setattr("watcher.services.uva._http_get_json", down)
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert "UVA not refreshed (OSError: connection refused)" in out.getvalue()
    assert uva.due()                                         # not marked: the next cycle tries again
