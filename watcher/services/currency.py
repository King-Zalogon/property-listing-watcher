"""ARS->USD conversion using the blue/MEP rate (NOT the official rate).

Real estate here is overwhelmingly USD-priced; ARS is the exception. The rate
is refreshed per run from a free source (dolarapi.com), and every kind's quote
(official, MEP, blue) is kept per day in ``FxDaily`` (Issue #244), so any USD
figure can be reproduced from the dated rate. If the source is down we reuse the
newest stored quote, then a small on-disk cache, and flag it stale, so a run
never crashes on FX failure.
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


# DolarApi / ArgentinaDatos "casa" -> FxDaily.kind. Other casas (cripto, tarjeta...) are ignored.
CASAS = {"oficial": "oficial", "bolsa": "mep", "blue": "blue"}


def _http_get_json(url):
    resp = httpx.get(url, timeout=15.0, headers={"User-Agent": settings.WATCHER["USER_AGENT"]})
    resp.raise_for_status()
    return resp.json()


def _decimal(value):
    return None if value in (None, "") else Decimal(str(value))


def parse_quotes(data):
    """{kind: (buy, sell, as_of date)} from DolarApi ``/v1/dolares`` (a list, one item per casa)."""
    out = {}
    for item in data if isinstance(data, list) else []:
        kind = CASAS.get(str(item.get("casa", "")).lower())
        sell = _decimal(item.get("venta"))
        if kind is None or not sell:
            continue
        buy = _decimal(item.get("compra")) or sell
        as_of = date.today()
        raw_date = item.get("fechaActualizacion")
        if raw_date:
            try:
                as_of = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).date()
            except ValueError:
                pass
        out[kind] = (buy, sell, as_of)
    return out


def record_quotes(quotes, source):
    """Upsert the day's quotes into ``FxDaily`` (a later fetch the same day refreshes the row)."""
    from django.utils import timezone

    from ..models import FxDaily

    for kind, (buy, sell, as_of) in quotes.items():
        FxDaily.objects.update_or_create(date=as_of, kind=kind, defaults={
            "buy": buy, "sell": sell, "source": source, "fetched_at": timezone.now()})


def rate_on(day, kind=None):
    """The ``FxRate`` in force on ``day``: the newest stored quote of ``kind`` on or before it, or None."""
    from ..models import FxDaily

    kind = kind or settings.WATCHER["FX_RATE_KIND"]
    row = FxDaily.objects.filter(kind=kind, date__lte=day).order_by("-date").first()
    if row is None:
        return None
    return FxRate(rate=row.mid, source=f"{row.source}/{kind}", as_of=row.date, stale=row.date < day)


def fetch_fx_rate(kind=None, get_json=None):
    """Today's rate of ``kind`` (live), recording every kind's quote in ``FxDaily``. When the source is
    down: the newest stored quote, then the on-disk cache, both flagged stale; None if there is none."""
    kind = kind or settings.WATCHER["FX_RATE_KIND"]
    try:
        quotes = parse_quotes((get_json or _http_get_json)(settings.WATCHER["FX_URL_ALL"]))
        buy, sell, as_of = quotes[kind]
    except Exception:
        return _stored_fallback(kind) or _load_cached()
    try:
        record_quotes(quotes, "dolarapi")
    except Exception:  # a database hiccup must not cost the run its rate
        pass
    fx = FxRate(rate=(buy + sell) / 2, source=f"dolarapi/{kind}", as_of=as_of, stale=False)
    _save_cached(fx)
    return fx


def _stored_fallback(kind):
    try:
        fx = rate_on(date.today(), kind)
    except Exception:
        return None
    if fx is not None:
        fx.stale = True
    return fx


def fetch_history(kind, get_json=None):
    """[(date, buy, sell)] of ``kind`` from ArgentinaDatos (one request: the whole series)."""
    casa = next(c for c, k in CASAS.items() if k == kind)
    data = (get_json or _http_get_json)(settings.WATCHER["FX_HISTORY_URL"].format(casa=casa))
    out = []
    for item in data if isinstance(data, list) else []:
        sell = _decimal(item.get("venta"))
        try:
            day = date.fromisoformat(str(item.get("fecha", ""))[:10])
        except ValueError:
            continue
        if sell:
            out.append((day, _decimal(item.get("compra")) or sell, sell))
    return out


def backfill(kinds=("oficial", "mep", "blue"), since=None, dry_run=False, get_json=None):
    """Add the ArgentinaDatos history of ``kinds`` to ``FxDaily`` (one GET per kind). A stored day is
    never overwritten. Returns [(kind, days in the series, (first, last) or None, added)]."""
    from ..models import FxDaily

    out = []
    for kind in kinds:
        series = [row for row in fetch_history(kind, get_json=get_json) if since is None or row[0] >= since]
        have = set(FxDaily.objects.filter(kind=kind).values_list("date", flat=True))
        new = [FxDaily(date=day, kind=kind, buy=buy, sell=sell, source="argentinadatos")
               for day, buy, sell in series if day not in have]
        if not dry_run:
            FxDaily.objects.bulk_create(new, ignore_conflicts=True)
        out.append((kind, len(series), (series[0][0], series[-1][0]) if series else None, len(new)))
    return out


BACKFILL_KEY = "fx_backfill_at"


def backfill_due(now=None):
    """True when the history was never filled, or not for ``FX_BACKFILL_EVERY_DAYS`` (it fills the days
    a turned-off laptop didn't record). 0 disables it."""
    from datetime import timedelta

    from django.utils import timezone

    from ..models import SyncState

    every = settings.WATCHER.get("FX_BACKFILL_EVERY_DAYS", 7)
    if every <= 0:
        return False
    row = SyncState.objects.filter(key=BACKFILL_KEY).first()
    return row is None or row.updated_at < (now or timezone.now()) - timedelta(days=every)


def mark_backfilled():
    from ..models import SyncState

    SyncState.objects.update_or_create(key=BACKFILL_KEY, defaults={"value": date.today().isoformat()})
