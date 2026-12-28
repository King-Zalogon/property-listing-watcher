"""Xintel adapter (e.g. Bonillo Propiedades).

Xintel is a shared real-estate SaaS platform: listings are not server-
rendered HTML, the page's own JS calls a JSON API directly at
``https://xintelapi.com.ar/?json=resultados.fichas&inm={code}&apiK={key}``.
The user has explicitly approved calling this API directly (same public data
the page itself displays) -- the one hard constraint is rate discipline: this
is a *shared* third-party backend serving many agencies, so it gets the same
minimum interval as HTML scraping, never bursted, never parallelized.

Per-agency ``inm``/``apiK`` live on ``Site.site_config`` (same pattern as
Pixel's ``user_id``), not hardcoded -- other Xintel agencies can be added
later with their own values.

The raw API response is a wide internal CRM export: alongside listing fields
it also carries extensive agent PII (DNI, phone, email, WhatsApp number --
``pe_dni``/``pe_tel``/``pe_cel``/``pe_mai``/``vendedor_telefono``/
``vendedor_correo``/etc.) and internal business fields (commissions, payment
terms). ``_build_listing`` below reads ONLY the specific keys needed for the
project's minimal-field set -- nothing else from the raw dict is ever
touched, logged, or stored.
"""
import json
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urljoin

from ..fetch.fetcher import RobotsDisallowed
from ..fetch.robots import RobotsPolicy
from ..models import Currency, Platform
from ..normalize import infer_property_type, normalize_neighborhood, normalize_operation
from .base import Adapter, CrawlResult, ParsedListing
from .catalog import read_page

_XINTEL_BASE = "https://xintelapi.com.ar/"
_XINTEL_ROBOTS_URL = _XINTEL_BASE + "robots.txt"
_PAGE_SIZE_REQUEST = 20  # the API caps rppagina at 20 regardless of what's asked
_MAX_PAGES = 60  # safety bound (observed: 16 pages for ~325 Bonillo sale listings)

# in_esi: listing status code. N(ormal) is the only "still available" state;
# everything else means it's not an active opportunity (sold/rented/reserved/
# temporarily pulled) -- conservative by design, matches Pixel's sold/
# reserved/available trichotomy.
_AVAILABILITY = {"V": "sold", "A": "sold", "S": "sold", "R": "reserved"}


def _decimal(raw):
    """Parse a numeric string; '0'/''/None -> None (the API uses '0.00' to
    mean "not applicable", not a real zero-area listing)."""
    try:
        val = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        return None
    return val if val > 0 else None


def _int_or_none(raw):
    """'0' is a real value here (e.g. a commercial listing with 0 bedrooms);
    only '' / None means missing."""
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return int(Decimal(s))
    except (InvalidOperation, ValueError):
        return None


def _currency_from(raw):
    low = (raw or "").lower()
    if "u$s" in low or "usd" in low:
        return Currency.USD
    if "$" in low:
        return Currency.ARS
    return ""


class XintelAdapter(Adapter):
    platform = Platform.XINTEL
    operation_default = "sale"

    def __init__(self, site, client):
        super().__init__(site, client)
        cfg = site.site_config or {}
        self.inm = cfg.get("inm", "")
        self.api_key = cfg.get("apiK", "")
        self._xintel_robots_cache = None

    # --- robots.txt for xintelapi.com.ar specifically ------------------------
    # SiteClient.robots is scoped to the *site's own* domain (bonillopropiedades
    # .com.ar), which is the wrong robots.txt for calls to a different host.
    # Fetch and cache xintelapi.com.ar's own robots.txt once per adapter
    # instance, via the bare (robots-unaware) Fetcher underneath the SiteClient
    # -- reusing that same Fetcher also means its existing >=5s throttle
    # applies to every Xintel call, with no extra rate-limit code needed here.
    def _xintel_robots(self):
        if self._xintel_robots_cache is None:
            fetcher = self.client.fetcher
            try:
                resp = fetcher.get(_XINTEL_ROBOTS_URL, check_robots=False)
                body = resp.text if resp.status_code == 200 else ""
            except Exception:
                body = ""
            self._xintel_robots_cache = RobotsPolicy(body, fetcher.user_agent)
        return self._xintel_robots_cache

    def _fetch_page(self, page):
        params = {
            "json": "resultados.fichas",
            "inm": self.inm,
            "apiK": self.api_key,
            "page": page,
            "tipo_operacion": "V",  # sale only, matching every other adapter's scope
            "rppagina": _PAGE_SIZE_REQUEST,
        }
        url = _XINTEL_BASE + "?" + urlencode(params)
        if not self._xintel_robots().allowed(url):
            raise RobotsDisallowed(url)
        return self.client.fetcher.get(url, check_robots=False)

    def parse_cards(self, response_text):
        """Pure: raw JSON response body -> list[ParsedListing]. No network.
        Not literally "cards" (there's no HTML), but keeps the same
        HTML-in/ParsedListing-out contract every other adapter uses."""
        try:
            fichas = json.loads(response_text or "")["resultado"]["fichas"]
        except (ValueError, KeyError, TypeError):
            return []
        out = []
        for raw in fichas:
            pl = self._build_listing(raw)
            if pl is not None:
                out.append(pl)
        return out

    def _build_listing(self, raw):
        pub_id = (raw.get("in_fic") or "").strip()
        slug = raw.get("amigable") or ""
        if not pub_id or not slug:
            return None
        canonical_url = urljoin(self.site.base_url, slug)

        operation = normalize_operation(raw.get("operacion", ""))
        property_type = (raw.get("tipo") or "").strip()
        neighborhood = normalize_neighborhood(raw.get("in_bar") or "")
        address_block = (raw.get("direccion_completa") or "").strip()
        property_type = property_type or infer_property_type(canonical_url)

        # "Consultar" means the agency chose not to publish a price publicly --
        # respect that and store null, never fall back to the backend value
        # (same precedent as RealHomes's "Consultar" -> null price).
        price_display = raw.get("precio") or ""
        native_currency = _currency_from(raw.get("venta_moneda"))
        if "consultar" in price_display.lower():
            native_price = None
        else:
            native_price = _decimal(raw.get("venta_precio"))

        # in_sto (displayed as "Superficie" on the site itself) = in_cub +
        # in_sul in every sampled listing -- covered + land/lot. Prefer
        # covered (matches Observation.match_m2's own covered-first priority);
        # a land-only listing (Lote/Terreno) has no covered area, so falls
        # through to the land figure with surface_kind="land".
        covered = _decimal(raw.get("in_cub"))
        total = _decimal(raw.get("in_sto"))
        land = _decimal(raw.get("in_sul"))
        if covered is not None:
            covered_m2, total_m2, surface_kind = covered, total, "covered"
        elif total is not None:
            covered_m2, total_m2, surface_kind = None, total, "total"
        elif land is not None:
            covered_m2, total_m2, surface_kind = None, land, "land"
        else:
            covered_m2, total_m2, surface_kind = None, None, "unknown"

        rooms = _int_or_none(raw.get("cantidad_dormitorios"))
        availability = _AVAILABILITY.get(raw.get("in_esi"), "available")

        return ParsedListing(
            publication_id=pub_id,
            canonical_url=canonical_url,
            operation_type=operation,
            property_type=property_type,
            neighborhood=neighborhood,
            address_block=address_block,
            native_price=native_price,
            native_currency=native_currency,
            covered_m2=covered_m2,
            total_m2=total_m2,
            surface_kind=surface_kind,
            rooms=rooms,
            availability=availability,
        )

    def _catalog_page(self, body):
        try:
            result = json.loads(body)["resultado"]
            items = result["fichas"]
            total = result.get("datos", {}).get("cantidadFichas")
        except (ValueError, KeyError, TypeError, AttributeError):
            return [], {"invalid": True}
        rows = [self._build_listing(raw) for raw in items or []]
        return [r for r in rows if r is not None], {"total": total, "empty": not items}

    def crawl(self):
        result = CrawlResult()
        seen = set()
        page = 0
        total_expected = None
        while page < _MAX_PAGES:
            resp = read_page(self, page, self._catalog_page, request=lambda page=page: self._fetch_page(page))
            result.pages_fetched += 1
            if resp.status != 200:
                result.note = f"page {page} returned HTTP {resp.status}"
                return result
            if resp.meta.get("invalid"):
                # Confirmed live (Prompt #13): past the last real page, the API
                # does NOT reliably return a clean empty result -- it can
                # return a differently-shaped (or malformed) body instead. If
                # we've already collected as many listings as page 0 told us
                # to expect, that's the natural end of enumeration, not
                # breakage. Only genuinely unexpected shapes (before reaching
                # the expected count) are a real anomaly.
                if total_expected is not None and len(result.listings) >= total_expected:
                    result.complete = True
                    return result
                result.anomaly = True
                result.note = f"page {page}: HTTP 200 but response is not the expected JSON shape"
                return result

            if page == 0:
                total_expected = resp.meta["total"]
                if total_expected not in (0, None) and resp.meta["empty"]:
                    result.anomaly = True
                    result.note = (
                        f"page 0: API reports {total_expected} listings but returned none"
                    )
                    return result

            if resp.meta["empty"]:
                result.complete = total_expected is None or len(seen) >= total_expected
                return result

            for pl in resp.rows:
                if pl.publication_id not in seen:
                    seen.add(pl.publication_id)
                    result.listings.append(pl)

            # Stop as soon as we've matched the expected count -- avoids ever
            # probing the problematic past-the-end page in the first place.
            if total_expected is not None and len(result.listings) >= total_expected:
                result.complete = True
                return result

            page += 1

        result.note = f"hit MAX_PAGES={_MAX_PAGES} safety bound"
        return result
