"""ARS->USD conversion using the blue/MEP rate (NOT the official rate).

Real estate here is overwhelmingly USD-priced; ARS is the exception. The rate
is refreshed per run from a free source (dolarapi.com). If the source is down
we reuse the last-known rate from a small on-disk cache and flag it stale, so a
run never crashes on FX failure. The cache file lets the rate survive across
the separate processes that Windows Task Scheduler spawns.
"""
import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

import httpx
from django.conf import settings

_CENT = Decimal("0.01")


@dataclass
class FxRate:
    rate: Decimal          # ARS per 1 USD
    source: str
    as_of: date
    stale: bool = False

    def to_usd(self, ars_amount):
        if ars_amount is None or not self.rate:
            return None
        return (Decimal(ars_amount) / self.rate).quantize(_CENT, ROUND_HALF_UP)


def _cache_path():
    return settings.BASE_DIR / "fx_cache.json"


def _load_cached():
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
        return FxRate(
            rate=Decimal(data["rate"]),
            source=data["source"],
            as_of=date.fromisoformat(data["as_of"]),
            stale=True,
        )
    except Exception:
        return None


def _save_cached(fx):
    try:
        _cache_path().write_text(
            json.dumps(
                {"rate": str(fx.rate), "source": fx.source, "as_of": fx.as_of.isoformat()}
            ),
            encoding="utf-8",
        )
    except Exception:
        pass


def fetch_fx_rate(kind=None):
    """Return a FxRate (live, or stale from cache), or None if neither exists."""
    cfg = settings.WATCHER
    kind = kind or cfg["FX_RATE_KIND"]
    url = cfg["FX_URL_MEP"] if kind == "mep" else cfg["FX_URL_BLUE"]
    try:
        resp = httpx.get(url, timeout=15.0, headers={"User-Agent": cfg["USER_AGENT"]})
        resp.raise_for_status()
        data = resp.json()
        venta = Decimal(str(data["venta"]))
        compra = Decimal(str(data.get("compra") or venta))
        rate = (venta + compra) / 2  # mid-market of the blue/MEP spread
        as_of = date.today()
        raw_date = data.get("fechaActualizacion")
        if raw_date:
            try:
                as_of = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).date()
            except ValueError:
                pass
        fx = FxRate(rate=rate, source=f"dolarapi/{kind}", as_of=as_of, stale=False)
        _save_cached(fx)
        return fx
    except Exception:
        return _load_cached()
