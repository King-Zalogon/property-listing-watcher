"""Price history for one listing: change points + server-side SVG geometry.

Every run appends an Observation, so most rows repeat the previous price. The
history the user cares about is the *change points* (first price, then every
different native price), drawn as a step line from first seen to last seen.
Geometry is computed here so the template only emits SVG (no JS charting lib).
"""
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal


@dataclass
class PricePoint:
    at: object            # datetime
    price: Decimal
    currency: str
    delta_pct: float | None = None  # vs the previous point


def price_points(listing):
    """Change points oldest-first (observations with no price are skipped)."""
    points = []
    for obs in listing.observations.order_by("scraped_at", "id"):
        if obs.native_price is None:
            continue
        prev = points[-1] if points else None
        if prev and prev.price == obs.native_price and prev.currency == obs.native_currency:
            continue
        pct = None
        if prev and prev.currency == obs.native_currency and prev.price:
            pct = float((obs.native_price - prev.price) / prev.price * 100)
        points.append(PricePoint(obs.scraped_at, obs.native_price, obs.native_currency, pct))
    return points


def nice_ticks(lo, hi, count=4):
    """Round-number axis ticks covering [lo, hi] (e.g. 60000..80000 by 5000)."""
    lo, hi = float(lo), float(hi)
    if hi <= lo:
        pad = abs(lo) * 0.05 or 1.0
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / count
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    end = math.ceil(hi / step) * step
    ticks, v = [], start
    while v <= end + step / 2:
        ticks.append(v)
        v += step
    return ticks


@dataclass
class Chart:
    width: int
    height: int
    line_path: str
    area_path: str
    markers: list = field(default_factory=list)   # [{x, y, point}]
    y_ticks: list = field(default_factory=list)   # [{y, value}]
    x_ticks: list = field(default_factory=list)   # [{x, label}]
    plot: dict = field(default_factory=dict)      # left/right/top/bottom
    end: dict = field(default_factory=dict)       # {x, y, point} for the end label


def build_chart(points, until, *, width=720, height=240, left=72, x_tick_count=3):
    """Step-line geometry from the first point to ``until`` (last seen).

    Returns None when there is nothing to plot. X is time, Y is native price
    on a round-number scale (not zero-based: a price moving 78k -> 74k must be
    visible; the axis labels make the offset explicit).
    """
    if not points:
        return None
    right, top, bottom = 16, 16, 32
    pw, ph = width - left - right, height - top - bottom
    t0 = points[0].at.timestamp()
    t1 = max(until.timestamp(), points[-1].at.timestamp())
    if t1 - t0 < 86400:  # at least a day wide, so a brand-new listing isn't a dot
        t1 = t0 + 86400
    ticks = nice_ticks(min(p.price for p in points), max(p.price for p in points))
    y_lo, y_hi = ticks[0], ticks[-1]

    def x(ts):
        return round(left + (ts - t0) / (t1 - t0) * pw, 1)

    def y(v):
        return round(top + (1 - (float(v) - y_lo) / (y_hi - y_lo)) * ph, 1)

    parts, markers = [], []
    for i, p in enumerate(points):
        px, py = x(p.at.timestamp()), y(p.price)
        parts.append(f"M{px},{py}" if i == 0 else f"H{px}V{py}")
        markers.append({"x": px, "y": py, "point": p})
    end_x = x(t1)
    end_y = markers[-1]["y"]
    parts.append(f"H{end_x}")
    line = "".join(parts)
    base = top + ph
    area = f"{line}V{base}H{markers[0]['x']}Z"

    x_ticks = []
    for frac in ((0, 0.5, 1) if x_tick_count == 3 else (0, 1)):
        ts = t0 + (t1 - t0) * frac
        x_ticks.append({"x": x(ts), "label": datetime.fromtimestamp(ts, tz=UTC)})
    return Chart(
        width=width, height=height, line_path=line, area_path=area, markers=markers,
        y_ticks=[{"y": y(v), "value": v} for v in ticks],
        x_ticks=x_ticks,
        plot={"left": left, "right": width - right, "top": top, "bottom": base},
        end={"x": end_x, "y": end_y, "point": points[-1]},
    )


@dataclass
class PriceSignals:
    """Negotiation facts from a listing's price history (Issues #235, #244). Same rule as
    web/negotiation.js (test_web_logic.py keeps the two in step)."""
    currency: str
    cuts: int
    raises: int
    first_price: Decimal
    current_price: Decimal
    total_pct: float
    days_since_last_cut: int | None
    days_to_first_cut: int | None


def price_signals(points, now):
    """``points`` oldest-first (``price_points``). Only the current currency's points count: an ARS->USD
    switch is no cut. None without a usable point."""
    valid = [p for p in points if p.price is not None and p.price > 0]
    if not valid:
        return None
    currency = valid[-1].currency
    same = [p for p in valid if p.currency == currency]
    cuts = raises = 0
    first_cut = last_cut = None
    for prev, cur in zip(same, same[1:], strict=False):
        if cur.price < prev.price:
            cuts += 1
            last_cut = cur.at
            first_cut = first_cut or cur.at
        elif cur.price > prev.price:
            raises += 1
    first, last = same[0], same[-1]
    total = float((last.price - first.price) / first.price * 100) if len(same) > 1 else 0.0

    def days(delta):
        return max(0, int(delta.total_seconds() // 86400))

    return PriceSignals(currency, cuts, raises, first.price, last.price, total,
                        days(now - last_cut) if last_cut else None,
                        days(first_cut - first.at) if first_cut else None)
