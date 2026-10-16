"""What is near a listing: subte, train, metrobús and parks (Issue #236). Offline, no network.

Reads ``data/places.json`` (built by ``build_places`` from the Buenos Aires City open data, CC-BY-2.5-AR; see
``data/SOURCES.md``). Distances are straight-line (haversine) in meters from the listing's geocoded point; they say
"near", not "a N-minute walk". ``nearest_places`` is pure; ``update_all`` stores the result per listing.
"""
import json
import math
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "places.json"
EARTH_M = 6_371_000.0
# Beyond this a place is not "near" anything: nothing is stored (a listing in the south of the province should not
# claim a subte station 40 km away).
MAX_M = 5000


@lru_cache(maxsize=1)
def _places():
    return json.loads(DATA.read_text(encoding="utf-8"))


def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_M * math.asin(math.sqrt(a))


def _nearest(lat, lon, rows, lat_i, lon_i):
    best = None
    for row in rows:
        d = haversine_m(lat, lon, row[lat_i], row[lon_i])
        if best is None or d < best[0]:
            best = (d, row)
    return best


def _local_xy(lat, lon, lat0):
    """Equirectangular meters around ``lat0``: exact enough over a park."""
    return (math.radians(lon) * EARTH_M * math.cos(math.radians(lat0)), math.radians(lat) * EARTH_M)


def _segment_distance(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _inside(p, ring):
    inside = False
    for i in range(len(ring)):
        (x1, y1), (x2, y2) = ring[i - 1], ring[i]
        if (y1 > p[1]) != (y2 > p[1]) and p[0] < (x2 - x1) * (p[1] - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _park_distance(lat, lon, park):
    ring = [_local_xy(la, lo, lat) for la, lo in park["ring"]]
    p = _local_xy(lat, lon, lat)
    if _inside(p, ring):
        return 0.0
    return min(_segment_distance(p, ring[i - 1], ring[i]) for i in range(len(ring)))


def nearest_places(lat, lon):
    """{'subte': {...}, 'tren': {...}, 'metrobus': {...}, 'park': {...}} for the places within ``MAX_M``; a mode
    with nothing that close is left out. Each value has ``m`` (rounded meters) and a ``name`` (+ ``line`` or ``ha``)."""
    data = _places()
    out = {}
    for mode in ("subte", "tren"):
        hit = _nearest(lat, lon, data[mode], 2, 3)
        if hit and hit[0] <= MAX_M:
            out[mode] = {"m": round(hit[0]), "name": hit[1][0], "line": hit[1][1]}
    hit = _nearest(lat, lon, data["metrobus"], 1, 2)
    if hit and hit[0] <= MAX_M:
        out["metrobus"] = {"m": round(hit[0]), "name": hit[1][0]}
    best = None
    for park in data["parks"]:
        c = park["ring"][0]
        if haversine_m(lat, lon, c[0], c[1]) > MAX_M + 3000:     # a big park's first sample can be 3 km from its edge
            continue
        d = _park_distance(lat, lon, park)
        if d <= MAX_M and (best is None or d < best[0]):
            best = (d, park)
    if best:
        out["park"] = {"m": round(best[0]), "name": best[1]["name"], "ha": best[1]["ha"]}
    return out


def update_all():
    """Store the nearest places of every located listing whose point changed (or has none stored). Returns the
    number of listings written."""
    from ..models import Listing, ListingPlaces

    stored = {p.listing_id: (p.lat, p.lon) for p in ListingPlaces.objects.all()}
    written = 0
    for listing in Listing.objects.exclude(lat__isnull=True).exclude(lon__isnull=True).only("id", "lat", "lon"):
        if stored.get(listing.id) == (listing.lat, listing.lon):
            continue
        near = nearest_places(listing.lat, listing.lon)
        ListingPlaces.objects.update_or_create(listing_id=listing.id, defaults={
            "lat": listing.lat, "lon": listing.lon,
            "subte_m": near.get("subte", {}).get("m"), "subte_name": _label(near.get("subte")),
            "tren_m": near.get("tren", {}).get("m"), "tren_name": near.get("tren", {}).get("name", ""),
            "metrobus_m": near.get("metrobus", {}).get("m"),
            "park_m": near.get("park", {}).get("m"), "park_name": near.get("park", {}).get("name", ""),
            "park_ha": near.get("park", {}).get("ha"),
        })
        written += 1
    return written


def _label(place):
    if not place:
        return ""
    return f"{place['name']} ({place['line']})" if place.get("line") else place["name"]
