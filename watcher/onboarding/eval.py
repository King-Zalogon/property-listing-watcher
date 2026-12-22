"""Ground-truth evaluation of synth.py on saved fixture pages."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urldefrag, urljoin

from ..models import Platform
from ..platforms.generic import GenericConfigAdapter
from ..platforms.pixel import PixelAdapter
from ..platforms.presets import preset_for
from ..platforms.site_specs import spec_for_host
from ..platforms.tokko import TokkoAdapter
from .synth import synthesize

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"

# (fixture, base_url, ground-truth parser)
CASES = [
    ("venta_page1.html", "https://www.hakimprop.com.ar",
     lambda site: TokkoAdapter(site, client=None)),
    ("tokko_theme_b.html", "https://tokko-b.example", lambda site: TokkoAdapter(site, client=None)),
    ("tokko_theme_c_beit.html", "https://tokko-c.example", lambda site: TokkoAdapter(site, client=None)),
    ("mandia_sale_p1.html", "https://mandiapropiedades.com",
     lambda site: PixelAdapter(SimpleNamespace(base_url=site.base_url, site_config={"user_id": "600"}),
                               client=None)),
    ("elite_venta.html", "https://elitepropiedades.com.ar",
     lambda site: GenericConfigAdapter(site, client=None, spec=preset_for(Platform.REALHOMES))),
    ("marcolini_resultados_venta.html", "https://marcoliniprop.com",
     lambda site: GenericConfigAdapter(site, client=None, spec=spec_for_host("marcoliniprop.com"))),
    ("ashardjian_ventacasa.html", "https://ashardjian.com.ar",
     lambda site: GenericConfigAdapter(site, client=None, spec=spec_for_host("ashardjian.com.ar"))),
    ("ashardjian_ventadeptos.html", "https://ashardjian.com.ar",
     lambda site: GenericConfigAdapter(site, client=None, spec=spec_for_host("ashardjian.com.ar"))),
    ("lopezmagnolio_venta.html", "https://lopezmagnolio.com",
     lambda site: GenericConfigAdapter(site, client=None, spec=spec_for_host("lopezmagnolio.com"))),
    ("desimonegrillo_venta.html", "https://desimonegrillo.com.ar",
     lambda site: GenericConfigAdapter(site, client=None, spec=spec_for_host("desimonegrillo.com.ar"))),
    ("oppel_venta.html", "https://oppel.com.ar",
     lambda site: GenericConfigAdapter(site, client=None, spec=spec_for_host("oppel.com.ar"))),
]

INDEX_URLS = {
    "marcolini_resultados_venta.html": "/resultados-de-busqueda?operacion=venta",
    "ashardjian_ventacasa.html": "/ventacasa.php",
    "ashardjian_ventadeptos.html": "/ventadeptos.php",
    "lopezmagnolio_venta.html": "/search-results/?status%5B%5D=venta",
    "desimonegrillo_venta.html": "/propiedades.php?operacion%5B%5D=1",
    "oppel_venta.html": "/propiedades?p=0&b=All&ope=V&tipo=All&a1=All&m=&hasta=&loc=All&cal=All&cod=",
}


@dataclass
class EvalRow:
    page: str
    truth: int
    found: int
    precision: float
    recall: float
    price_agree: float
    m2: float
    card_selector: str
    spec: dict


def _identities(rows, base):
    index = defaultdict(set)
    for pos, row in enumerate(rows):
        if row.publication_id:
            index["id", str(row.publication_id)].add(pos)
        if row.canonical_url:
            url = urldefrag(urljoin(base, row.canonical_url)).url
            index["url", url].add(pos)
    return index


def agreement(truth, found, base):
    """Match only unambiguous pairs within one site, retaining query-based identities."""
    expected = _identities(truth, base)
    actual = _identities(found, base)
    # A duplicated publication ID cannot become two independent matches
    # through distinct URL aliases, even if both sets contain those links.
    def repeated_ids(index):
        return {pos for (kind, _), positions in index.items()
                if kind == "id" and len(positions) > 1 for pos in positions}

    invalid_truth, invalid_found = repeated_ids(expected), repeated_ids(actual)
    forward, reverse = defaultdict(set), defaultdict(set)
    for key in expected.keys() & actual.keys():
        if len(expected[key]) == len(actual[key]) == 1:
            i, = expected[key]
            j, = actual[key]
            if i in invalid_truth or j in invalid_found:
                continue
            forward[i].add(j)
            reverse[j].add(i)

    matched = prices = 0
    for i, candidates in forward.items():
        if len(candidates) != 1:
            continue
        j, = candidates
        if len(reverse[j]) != 1:
            continue
        matched += 1
        ref, row = truth[i], found[j]
        if (ref.native_price is not None and ref.native_price == row.native_price
                and ref.native_currency == row.native_currency):
            prices += 1
    priced = sum(row.native_price is not None for row in truth)
    return (matched / len(found) if found else 0.0,
            matched / len(truth) if truth else 0.0,
            prices / priced if priced else 0.0)


def evaluate():
    rows = []
    for name, base, truth_parser in CASES:
        html = (FIXTURES / name).read_text(encoding="utf-8")
        site = SimpleNamespace(base_url=base, platform="other")
        truth = truth_parser(site).parse_cards(html)
        spec, score = synthesize(html, index_url=INDEX_URLS.get(name, "/"), base_url=base)
        found = score.listings
        precision, recall, price_agree = agreement(truth, found, base)
        rows.append(EvalRow(
            page=name, truth=len(truth), found=len(found),
            precision=precision, recall=recall, price_agree=price_agree,
            m2=score.m2,
            card_selector=(spec.get("card_selector") or spec.get("json", {}).get("selector", "")) if spec else "",
            spec=spec))
    return rows
