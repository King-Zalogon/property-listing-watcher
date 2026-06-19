"""FX conversion helper (no network)."""
from datetime import date
from decimal import Decimal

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
