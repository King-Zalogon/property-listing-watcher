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
* **Only trusted matches**: a result is used when it is unambiguous: a single comuna/partido among
  the matches, or, for a street crossing comunas, a single match in the published barrio's comuna.
  A single CABA match in another comuna than the published barrio (``mismatch``) is used too:
  agencies stretch barrios across borders, and in CABA a street and door name one place. Anything
  ambiguous is cached as such and the listing keeps no coordinates: a wrong point is worse than none.
* **Fallbacks** when nothing is found: the street without initials ("J. de Garay" -> "garay"), and
  outside CABA the whole province instead of a locality Georef doesn't know (see ``fallbacks``).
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
    if fold(place) in CABA_AREAS:               # a CABA area that spans barrios ("Congreso")
        place = ""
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


# Names of CABA areas that are no single barrio (Congreso spans three): searched in CABA, unjudged
# by comuna. Owner data, 2026-10-10: they were sent to the Provincia and never found.
CABA_AREAS = {"congreso"}


def fallbacks(params):
    """Further requests to try, in order, when ``params`` finds nothing (owner data, 2026-10-10):

    * the street without its initials: agencies write "J. de Garay", "J. Salguero", which Georef
      doesn't match, while "garay" finds JUAN DE GARAY;
    * outside CABA, the whole province instead of the locality: gated communities and market names
      ("Pilar Golf", "Olivos-Vias/Maipu") are no census locality. The result must still be
      unambiguous (one partido), so a street name repeated across partidos stays unlocated."""
    street, _, number = params["direccion"].rpartition(" ")
    words = street.split()
    short = [w for w in words if len(w) > 1]
    while short and short[0] in ("de", "del", "la", "los"):
        short.pop(0)
    out = []
    if short and short != words:
        out.append({**params, "direccion": f"{' '.join(short)} {number}"})
    if "localidad_censal" in params:
        out += [{k: v for k, v in p.items() if k != "localidad_censal"} for p in [params, *out]]
    return out


def _place(neighborhood):
    for part in (neighborhood or "").split(","):
        folded = fold(part)
        if folded and folded not in QUALIFIERS:
            return part.strip()
    return ""


def url_for(params):
    return f"{API}?{urlencode(params)}"


_COMUNA_RE = re.compile(r"comuna\s+(\d+)", re.I)


def _area(d):
    return (d.get("departamento") or {}).get("nombre", "")


def _comuna(area):
    m = _COMUNA_RE.search(area or "")
    return int(m.group(1)) if m else None


def judge(payload, listing):
    """(status, lat, lon, matched, area) from a Georef /direcciones response."""
    from ..models import Geocode

    found = [d for d in (payload or {}).get("direcciones", []) if (d.get("ubicacion") or {}).get("lat") is not None]
    if not found:
        return Geocode.Status.NOT_FOUND, None, None, "", ""
    barrio = canonical_barrio(listing.neighborhood)
    areas = {_area(d) for d in found}
    if len(areas) > 1 and barrio:
        # A street that crosses comunas (Cabildo, Río de Janeiro): the published barrio says which.
        mine = [d for d in found if _comuna(_area(d)) == COMUNA[barrio]]
        if mine:
            found, areas = mine, {_area(mine[0])}
    if len(areas) > 1:
        return Geocode.Status.AMBIGUOUS, None, None, "", " / ".join(sorted(areas))[:120]
    best = found[0]
    area = areas.pop()
    lat, lon = best["ubicacion"]["lat"], best["ubicacion"]["lon"]
    matched = (best.get("nomenclatura") or "")[:300]
    if barrio:
        m = _COMUNA_RE.search(area)
        if not m or int(m.group(1)) != COMUNA[barrio]:
            return Geocode.Status.MISMATCH, lat, lon, matched, area
    return Geocode.Status.OK, lat, lon, matched, area


def pending(listings, retry=()):
    """{query key: (params, first listing)} for listings whose address was never asked, errored,
    or got one of the ``retry`` statuses (after the lookup itself improved)."""
    from ..models import Geocode

    again = {Geocode.Status.ERROR, *retry}
    done = set(Geocode.objects.exclude(status__in=again).values_list("query", flat=True))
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
        for attempt in [params, *fallbacks(params)]:
            resp = client.get(url_for(attempt))
            if resp.status_code >= 500 or resp.status_code == 429:
                raise OSError(f"HTTP {resp.status_code}")
            payload = json.loads(resp.text) if resp.status_code == 200 else {}
            status, lat, lon, matched, area = judge(payload, listing)
            if status != Geocode.Status.NOT_FOUND:
                break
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
    # A mismatch is a single, unambiguous CABA match in a comuna next to the agency's barrio: in CABA a
    # street and door name one place, and agencies stretch barrios ("Núñez" for Saavedra; owner data,
    # 2026-10-10: 300 of them, nearly all on a border). Georef's point is the one to trust.
    ok = {g.query: (g.lat, g.lon) for g in Geocode.objects.filter(
        status__in=(Geocode.Status.OK, Geocode.Status.MISMATCH), lat__isnull=False)}
    changed = []
    for li in listings:
        q = query_for(li)
        coords = ok.get(q[0], (None, None)) if q else (None, None)
        if (li.lat, li.lon) != coords:
            li.lat, li.lon = coords
            changed.append(li)
    Listing.objects.bulk_update(changed, ["lat", "lon"], batch_size=500)
    return len(changed)
