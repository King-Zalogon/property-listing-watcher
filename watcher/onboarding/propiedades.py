"""Review catalogs publishing const PROPIEDADES as JSON. Never evaluate site code."""
import json
import re
from urllib.parse import urlencode, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from ..normalize import canonical_property_type, normalize_operation, parse_m2, parse_price
from ..platforms.base import ParsedListing


def script_url(html, catalog, filename):
    """Only follow one explicitly configured script on the registered HTTPS origin."""
    origin = urlsplit(catalog)
    urls = set()
    for tag in LexborHTMLParser(html).css("script[src]"):
        src = tag.attributes.get("src") or ""
        if "\\" in src:
            continue
        url = urlsplit(urljoin(catalog, src))
        if url.scheme == "https" and url.netloc == origin.netloc and url.path.split("/")[-1] == filename:
            urls.add(url._replace(fragment="").geturl())
    if len(urls) > 1:
        raise ValueError("Ambiguous catalog script")
    return next(iter(urls), None)


def sale_records(source, base_url):
    match = re.match(r"\s*const\s+PROPIEDADES\s*=\s*", source.removeprefix("\ufeff"))
    if not match or len(source) > 2_000_000:
        raise ValueError("Unexpected catalog script")
    rows = json.loads(match.string[match.end():].strip().removesuffix(";"))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Expected a list of properties")
    listings = []
    codes, slugs = set(), set()
    for row in rows:
        operation = normalize_operation(row.get("operacion"))
        if not operation:
            raise ValueError("Unknown operation")
        if operation != "sale":
            continue
        if any(not isinstance(row.get(key, False), bool) for key in ("reservada", "vendida")):
            raise ValueError("Invalid availability")
        availability = "sold" if row.get("vendida") else "reserved" if row.get("reservada") else "available"
        code, slug = row.get("codigo"), row.get("id")
        if not isinstance(code, str) or not code.strip() or not isinstance(slug, str) or not slug.strip():
            raise ValueError("Missing publication identity")
        if code in codes or slug in slugs:
            raise ValueError("Duplicate publication identity")
        codes.add(code)
        slugs.add(slug)
        price, currency = parse_price(row.get("precio"))
        facts = row.get("datos") or []
        total = next((parse_m2(v) for v in facts if "m² totales" in v.lower()), None)
        covered = next((parse_m2(v) for v in facts if "m² cubiertos" in v.lower()), None)
        rooms = row.get("ambientes")
        listings.append(ParsedListing(
            publication_id=code, canonical_url=urljoin(base_url, "/propiedad.html") + "?" + urlencode({"p": slug}),
            operation_type="sale", availability=availability, property_type=canonical_property_type(row.get("tipo")),
            neighborhood=row.get("localidad") or "", address_block=row.get("direccion") or "",
            native_price=price, native_currency=currency, total_m2=total, covered_m2=covered,
            surface_kind="total" if total else "covered" if covered else "unknown",
            rooms=rooms if type(rooms) is int and rooms > 0 else None,
        ))
    return listings, len(rows)


def available_sales(source, base_url):
    listings, total = sale_records(source, base_url)
    return [item for item in listings if item.availability == "available"], total


def review_script(client, url, base_url):
    response = client.get(url)
    if response.status_code != 200:
        return None, f"Catalog script HTTP {response.status_code}. Not enabled."
    try:
        listings, total = available_sales(response.text, base_url)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None, "Invalid catalog script or publication identity. Not enabled."
    count = len(listings)
    prices = sum(bool(item.native_price) for item in listings)
    types = sum(bool(item.property_type) for item in listings)
    return count, (f"Catalog script: {count} available sales of {total} records, "
                   f"prices {prices / (count or 1):.0%}, types {types / (count or 1):.0%}. "
                   "Verify sale scope and completeness before approval.")
