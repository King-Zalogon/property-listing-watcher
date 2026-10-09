"""Coordinates for listing addresses (Issue #224), from Georef, the national address API.

Georef (``apis.datos.gob.ar/georef``, Secretaría de Innovación Pública) normalizes an Argentine
street address and interpolates its position along the street. It is public, needs no key, and
covers CABA and the Provincia de Buenos Aires alike.

* **Read-only, polite**: one ``GET`` per address through the project's ``Fetcher`` (robots.txt,
  honest User-Agent, >= 5 s between requests), run by ``manage.py geocode_listings`` on the
  laptop, under the crawl lock. Never during a crawl.
* **Asked once**: every answer, found or not, is cached in ``Geocode`` by its normalized query,
  so a stopped run resumes where it was and agencies publishing one address share the lookup.
  Only errors (timeouts, 5xx) are asked again.
* **Only trusted matches**: a result is used when it is unambiguous (a single comuna/partido
  among the matches) and, for a listing published in a CABA barrio, when Georef's comuna is that
  barrio's comuna. Anything else is cached as ambiguous / mismatch and the listing keeps no
  coordinates: a wrong point is worse than none.
"""
import re
from urllib.parse import urlencode

from django.utils import timezone

from ..fetch.fetcher import RobotsDisallowed
from ..normalize import address_block_key, exact_house_number, key_has_house_block
from .barrios import COMUNA, QUALIFIERS, canonical_barrio, fold

API = "https://apis.datos.gob.ar/georef/api/direcciones"
CABA, PBA = "02", "06"          # Georef province ids


def query_for(listing):
    """(query key, request params) for a listing's address, or None when it has no house number.

    The key is what the cache is keyed on: province, comuna or place, and "street number"."""
    key = listing.address_block_key or address_block_key(listing.address_block)
    if not key or not key_has_house_block(key):
        return None
    street, _, block = key.rpartition(" ")
    number = exact_house_number(listing.address_block) or int(block)
    barrio = canonical_barrio(listing.neighborhood)
    place = "" if barrio else _place(listing.neighborhood)
    params = {"direccion": f"{street} {number}", "max": 5, "campos": "completo"}
    if place:                                   # a GBA locality: search the province, in that place
        params.update(provincia=PBA, localidad_censal=place)
        province = PBA
    else:                                       # a CABA barrio, or no place (the sites are CABA agencies)
        params["provincia"] = CABA
        province = CABA
    # The comuna is part of the key: the answer is judged against it (see judge).
    area = f"c{COMUNA[barrio]}" if barrio else place
    return f"{province}|{area}|{street} {number}", params


def _place(neighborhood):
    for part in (neighborhood or "").split(","):
        folded = fold(part)
        if folded and folded not in QUALIFIERS:
            return part.strip()
    return ""


def url_for(params):
    return f"{API}?{urlencode(params)}"


_COMUNA_RE = re.compile(r"comuna\s+(\d+)", re.I)


def judge(payload, listing):
    """(status, lat, lon, matched, area) from a Georef /direcciones response."""
    from ..models import Geocode

    found = [d for d in (payload or {}).get("direcciones", []) if (d.get("ubicacion") or {}).get("lat") is not None]
    if not found:
        return Geocode.Status.NOT_FOUND, None, None, "", ""
    areas = {(d.get("departamento") or {}).get("nombre", "") for d in found}
    if len(areas) > 1:
        return Geocode.Status.AMBIGUOUS, None, None, "", " / ".join(sorted(areas))[:120]
    best = found[0]
    area = areas.pop()
    lat, lon = best["ubicacion"]["lat"], best["ubicacion"]["lon"]
    matched = (best.get("nomenclatura") or "")[:300]
    barrio = canonical_barrio(listing.neighborhood)
    if barrio:
        m = _COMUNA_RE.search(area)
        if not m or int(m.group(1)) != COMUNA[barrio]:
            return Geocode.Status.MISMATCH, lat, lon, matched, area
    return Geocode.Status.OK, lat, lon, matched, area


def pending(listings):
    """{query key: (params, first listing)} for listings whose address was never asked (or errored)."""
    from ..models import Geocode

    done = set(Geocode.objects.exclude(status=Geocode.Status.ERROR).values_list("query", flat=True))
    todo = {}
    for li in listings:
        q = query_for(li)
        if q and q[0] not in done and q[0] not in todo:
            todo[q[0]] = (q[1], li)
    return todo


def lookup(client, key, params, listing):
    """Ask Georef for one address and cache the answer. Returns the Geocode."""
    import json

    from ..models import Geocode

    try:
        resp = client.get(url_for(params))
        if resp.status_code >= 500 or resp.status_code == 429:
            raise OSError(f"HTTP {resp.status_code}")
        payload = json.loads(resp.text) if resp.status_code == 200 else {}
        status, lat, lon, matched, area = judge(payload, listing)
    except RobotsDisallowed:
        raise                     # the API's robots.txt says no: stop asking, don't cache an error per address
    except Exception as exc:  # network trouble: cached as an error, asked again next run
        status, lat, lon, matched, area = Geocode.Status.ERROR, None, None, str(exc)[:300], ""
    geo, _ = Geocode.objects.update_or_create(query=key, defaults={
        "status": status, "lat": lat, "lon": lon, "matched": matched, "area": area,
        "looked_up_at": timezone.now()})
    return geo


def apply_geocodes(listings=None):
    """Copy trusted coordinates from the cache onto listings (and clear any no longer trusted).
    Returns how many listings changed."""
    from ..models import Geocode, Listing

    listings = list(listings if listings is not None else Listing.objects.only(
        "id", "address_block", "address_block_key", "neighborhood", "lat", "lon"))
    ok = {g.query: (g.lat, g.lon) for g in Geocode.objects.filter(status=Geocode.Status.OK)}
    changed = []
    for li in listings:
        q = query_for(li)
        coords = ok.get(q[0], (None, None)) if q else (None, None)
        if (li.lat, li.lon) != coords:
            li.lat, li.lon = coords
            changed.append(li)
    Listing.objects.bulk_update(changed, ["lat", "lon"], batch_size=500)
    return len(changed)
