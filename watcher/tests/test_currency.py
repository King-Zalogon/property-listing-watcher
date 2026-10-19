"""FX conversion helper and the daily FX table (no network)."""
import json
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from watcher.models import FxDaily
from watcher.services import currency
from watcher.services.currency import FxRate


def test_to_usd_divides_by_rate():
    fx = FxRate(rate=Decimal("1200"), source="dolarapi/blue", as_of=date.today())
    assert fx.to_usd(Decimal("72000000")) == Decimal("60000.00")


def test_to_usd_handles_none_amount():
    fx = FxRate(rate=Decimal("1200"), source="x", as_of=date.today())
    assert fx.to_usd(None) is None


def test_to_usd_guards_zero_rate():
    fx = FxRate(rate=Decimal("0"), source="x", as_of=date.today())
    assert fx.to_usd(Decimal("1000")) is None


# -- the daily FX table (Issue #244); fixtures are BUILT from the documented formats -----------------

FX = Path(__file__).parent / "fixtures" / "fx"


def _fake(name):
    calls = []

    def get_json(url):
        calls.append(url)
        if isinstance(name, Exception):
            raise name
        return json.loads((FX / name).read_text(encoding="utf-8"))
    get_json.calls = calls
    return get_json


@pytest.fixture
def no_cache(tmp_path, settings):
    settings.BASE_DIR = tmp_path          # the on-disk cache goes to a throwaway dir
    return tmp_path


def test_parse_quotes_keeps_the_three_kinds():
    quotes = currency.parse_quotes(json.loads((FX / "dolarapi_dolares.json").read_text(encoding="utf-8")))
    assert set(quotes) == {"oficial", "mep", "blue"}
    assert quotes["blue"] == (Decimal("1520"), Decimal("1560"), date(2026, 10, 13))
    assert quotes["mep"][1] == Decimal("1508.9")


def test_one_request_records_every_kind_and_returns_the_configured_one(db, no_cache):
    get_json = _fake("dolarapi_dolares.json")
    fx = currency.fetch_fx_rate("blue", get_json=get_json)
    assert len(get_json.calls) == 1
    assert (fx.rate, fx.source, fx.as_of, fx.stale) == (Decimal("1540"), "dolarapi/blue", date(2026, 10, 13), False)
    assert set(FxDaily.objects.values_list("kind", flat=True)) == {"oficial", "mep", "blue"}
    assert FxDaily.objects.get(kind="mep").mid == Decimal("1505.1")
    # A second fetch the same day refreshes the row, never duplicates it.
    currency.fetch_fx_rate("mep", get_json=get_json)
    assert FxDaily.objects.count() == 3


def test_source_down_falls_back_to_the_newest_stored_quote(db, no_cache):
    FxDaily.objects.create(date=date(2026, 10, 10), kind="blue", buy=Decimal("1500"), sell=Decimal("1530"),
                           source="dolarapi")
    fx = currency.fetch_fx_rate("blue", get_json=_fake(OSError("down")))
    assert fx.stale and fx.rate == Decimal("1515") and fx.as_of == date(2026, 10, 10)


def test_source_down_and_nothing_stored_is_none(db, no_cache):
    assert currency.fetch_fx_rate("blue", get_json=_fake(OSError("down"))) is None


def test_rate_on_a_day_is_the_newest_quote_on_or_before_it(db):
    for day, sell in ((date(2026, 10, 9), "1510"), (date(2026, 10, 13), "1560")):
        FxDaily.objects.create(date=day, kind="blue", buy=Decimal(sell), sell=Decimal(sell), source="x")
    assert currency.rate_on(date(2026, 10, 9), "blue").rate == Decimal("1510")
    weekend = currency.rate_on(date(2026, 10, 11), "blue")    # no quote on a weekend: Friday's, flagged
    assert weekend.rate == Decimal("1510") and weekend.stale
    assert currency.rate_on(date(2026, 10, 1), "blue") is None
    assert currency.rate_on(date(2026, 10, 13), "mep") is None


def test_backfill_adds_history_once_and_never_overwrites_a_run_quote(db):
    FxDaily.objects.create(date=date(2026, 10, 13), kind="blue", buy=Decimal("1521"), sell=Decimal("1561"),
                           source="dolarapi")
    out = StringIO()
    get_json = _fake("argentinadatos_blue.json")
    call_command("fx_backfill", "--kinds", "blue", get_json=get_json, stdout=out)
    assert get_json.calls == ["https://api.argentinadatos.com/v1/cotizaciones/dolares/blue"]
    assert "blue: 4 day(s) (2026-10-08..2026-10-13); added 3, kept 1 already stored" in out.getvalue()
    assert FxDaily.objects.get(date=date(2026, 10, 13)).sell == Decimal("1561")     # the run's quote wins
    assert FxDaily.objects.get(date=date(2026, 10, 9)).source == "argentinadatos"
    call_command("fx_backfill", "--kinds", "blue", get_json=_fake("argentinadatos_blue.json"), stdout=StringIO())
    assert FxDaily.objects.count() == 4


def test_backfill_since_and_dry_run(db):
    out = StringIO()
    call_command("fx_backfill", "--kinds", "blue", "--since", "2026-10-10", "--dry-run",
                 get_json=_fake("argentinadatos_blue.json"), stdout=out)
    assert "would add 2" in out.getvalue() and not FxDaily.objects.exists()


def test_backfill_rejects_an_unknown_kind(db):
    with pytest.raises(CommandError, match="unknown kind"):
        call_command("fx_backfill", "--kinds", "dolar", get_json=_fake("argentinadatos_blue.json"))


# -- cycle keeps the history filled (Issue #244) -------------------------------------------------------

def test_backfill_is_due_first_then_weekly_and_can_be_disabled(db, settings):
    from datetime import timedelta

    from django.utils import timezone

    from watcher.models import SyncState

    settings.WATCHER = {**settings.WATCHER, "FX_BACKFILL_EVERY_DAYS": 7}
    assert currency.backfill_due()
    currency.mark_backfilled()
    assert not currency.backfill_due()
    SyncState.objects.filter(key=currency.BACKFILL_KEY).update(updated_at=timezone.now() - timedelta(days=8))
    assert currency.backfill_due()
    settings.WATCHER = {**settings.WATCHER, "FX_BACKFILL_EVERY_DAYS": 0}
    assert not currency.backfill_due()


def test_the_command_marks_the_history_as_filled(db, settings):
    settings.WATCHER = {**settings.WATCHER, "FX_BACKFILL_EVERY_DAYS": 7}
    call_command("fx_backfill", "--kinds", "blue", "--dry-run", get_json=_fake("argentinadatos_blue.json"),
                 stdout=StringIO())
    assert currency.backfill_due()                       # a dry run fills nothing
    call_command("fx_backfill", "--kinds", "blue", get_json=_fake("argentinadatos_blue.json"), stdout=StringIO())
    assert not currency.backfill_due()


def test_cycle_fills_the_fx_history_when_due_and_not_again(db, settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "FX_BACKFILL_EVERY_DAYS": 7, "REQUEST_DELAY_SECONDS": 0}
    calls = []

    def fake_backfill(kinds=("oficial", "mep", "blue"), **kw):
        calls.append(kinds)
        return [(k, 10, None, 4) for k in kinds]

    monkeypatch.setattr("watcher.management.commands.cycle.backfill", fake_backfill)
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert "== fx history" in out.getvalue() and "12 day(s) of official/MEP/blue quotes added" in out.getvalue()
    call_command("cycle", "--no-cloud", stdout=StringIO())
    assert len(calls) == 1                               # filled this week: not asked again
