"""Issue #45: sort the Matches table by any column header, asc/desc, nulls last."""
import re
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest
from django.utils import timezone

from watcher.models import (
    Currency,
    Listing,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
)
from watcher.services.matching import SORTS, effective_direction, sort_matches, triage

KEYS = list(SORTS)


def _m(price, m2, rooms, hood, address, site, days):
    return NS(
        dismissed=False, seen=False, usd_price=price, vs_area_pct=None,
        cost_per_m2=(price / m2 if price and m2 else None),
        first_seen=timezone.now() - timedelta(days=days),
        observation=NS(match_m2=m2, rooms=rooms),
        listing=NS(neighborhood=hood, address_block=address, site=NS(name=site)),
    )


@pytest.fixture
def rows():
    a = _m(D("60000"), D("40"), 2, "Villa Urquiza", "Álamo 100", "Zeta", 3)
    b = _m(D("70000"), D("58"), 3, "Coghlan", "bravo 20", "alfa", 1)
    c = _m(None, None, None, "", "", "", 9)   # everything missing
    return a, b, c


@pytest.mark.parametrize("sort,asc", [
    ("cost_m2", "ba"), ("price", "ab"), ("m2", "ab"), ("rooms", "ab"),
    ("neighborhood", "ba"), ("address", "ab"), ("site", "ba"),
])
def test_every_sort_orders_both_ways_with_missing_last(rows, sort, asc):
    a, b, c = rows
    by = {"a": a, "b": b}
    expected_asc = [by[ch] for ch in asc]
    assert sort_matches([a, b, c], sort, "asc") == expected_asc + [c]
    assert sort_matches([a, b, c], sort, "desc") == expected_asc[::-1] + [c]


def test_newest_sorts_by_first_seen(rows):
    a, b, c = rows   # first seen 3, 1 and 9 days ago
    assert sort_matches([a, b, c], "newest", "desc") == [b, a, c]
    assert sort_matches([a, b, c], "newest", "asc") == [c, a, b]


def test_text_sort_ignores_case_and_accents(rows):
    a, b, c = rows
    # "Álamo" folds to "alamo" and sorts before "bravo" despite the accent/case.
    assert sort_matches([b, a], "address", "asc") == [a, b]


def test_default_directions_match_the_old_behaviour(rows):
    a, b, c = rows
    assert sort_matches([a, b, c], "cost_m2") == [b, a, c]   # low first
    assert sort_matches([a, b, c], "newest") == [b, a, c]    # newest first
    assert sort_matches([a, b, c], "m2") == [b, a, c]        # large first
    assert effective_direction("price") == "asc"
    assert effective_direction("newest") == "desc"


def test_bad_sort_or_direction_fall_back(rows):
    a, b, c = rows
    assert sort_matches([a, b, c], "bogus", "sideways") == [b, a, c]
    assert effective_direction("price", "sideways") == "asc"
    assert triage([a, b, c], sort="price", direction="desc")[0] == [b, a, c]


# --- the rendered page --------------------------------------------------------

@pytest.fixture
def world(db):
    SearchCriteria.objects.create(
        name="vu", enabled=True, neighborhoods=["Villa Urquiza"], operation_type=Operation.SALE,
        price_currency=Currency.USD, price_min=D("45000"), price_max=D("80000"), m2_min=D("35"))
    out = []
    for i, (price, address, site_name) in enumerate(
            [("60000", "Calle Alfa 1", "Zeta"), ("50000", "Calle Zulu 9", "Alfa"),
             ("70000", "Calle Mike 5", "Mid")]):
        site = Site.objects.create(name=site_name, base_url=f"https://s{i}", platform=Platform.TOKKO)
        listing = Listing.objects.create(
            site=site, publication_id=str(i), canonical_url=f"https://s{i}/p/{i}",
            operation_type=Operation.SALE, property_type="Departamento",
            neighborhood="Villa Urquiza", address_block=address,
            first_seen=timezone.now() - timedelta(days=i + 1))
        Observation.objects.create(listing=listing, native_price=D(price),
                                   native_currency=Currency.USD, total_m2=D("50"),
                                   surface_kind="total", rooms=i + 2)
        out.append(listing)
    return out


def _order(body):
    return re.findall(r'href="/listing/(\d+)/"', body)


def test_header_links_aria_sort_and_arrow(admin_client, world):
    body = admin_client.get("/?sort=price&dir=asc").content.decode()
    # Active column: ascending, arrow shown, link flips to descending.
    assert re.search(r'<th class="num" aria-sort="ascending"><a class="sort-link on" '
                     r'href="\?show=open&amp;sort=price&amp;dir=desc"', body)
    thead = body.split("<thead>")[1].split("</thead>")[0]
    assert thead.count("▲") == 1 and "▼" not in thead   # persistent arrow on the active column only
    # Other sortable headers: none, link uses that column's default direction.
    assert 'aria-sort="none"><a class="sort-link" href="?show=open&amp;sort=newest&amp;dir=desc"' in body
    assert 'href="?show=open&amp;sort=address&amp;dir=asc"' in body
    # Non-sortable columns stay plain.
    assert "<th>Status</th>" in body and "<th>Source</th>" in body


@pytest.mark.parametrize("sort,direction,order", [
    ("price", "asc", [1, 0, 2]), ("price", "desc", [2, 0, 1]),
    ("address", "asc", [0, 2, 1]), ("address", "desc", [1, 2, 0]),
    ("site", "asc", [1, 2, 0]), ("site", "desc", [0, 2, 1]),
    ("rooms", "asc", [0, 1, 2]), ("rooms", "desc", [2, 1, 0]),
    ("newest", "asc", [2, 1, 0]), ("newest", "desc", [0, 1, 2]),
])
def test_clicking_a_header_sorts_the_table(admin_client, world, sort, direction, order):
    body = admin_client.get(f"/?sort={sort}&dir={direction}").content.decode()
    assert _order(body) == [str(world[i].pk) for i in order]


def test_no_dir_uses_the_columns_default(admin_client, world):
    default = admin_client.get("/?sort=newest").content.decode()
    explicit = admin_client.get("/?sort=newest&dir=desc").content.decode()
    assert _order(default) == _order(explicit)
    assert 'aria-sort="descending"' in default


def test_filters_survive_a_sort_click(admin_client, world):
    world[0].seen = True
    world[0].save(update_fields=["seen"])
    body = admin_client.get("/?show=open&hide_seen=1&sort=price&dir=asc").content.decode()
    assert 'href="?show=open&amp;hide_seen=1&amp;sort=address&amp;dir=asc"' in body
    assert str(world[0].pk) not in " ".join(_order(body))


def test_every_filter_is_kept_in_header_links():
    from watcher.views import _sort_headers
    h = _sort_headers("dismissed", "price", "asc", 7, True, True)
    assert h["address"]["url"] == "?show=dismissed&search=7&hide_seen=1&changed=1&sort=address&dir=asc"
    assert h["price"]["url"].endswith("sort=price&dir=desc")   # active column flips
    assert h["price"]["aria_sort"] == "ascending" and h["address"]["aria_sort"] == "none"


def test_dropdown_lists_every_sort_key(admin_client, world):
    body = admin_client.get("/").content.decode()
    for key in KEYS:
        assert f'<option value="{key}"' in body


def test_invalid_params_do_not_break_the_page(admin_client, world):
    resp = admin_client.get("/?sort=bogus&dir=sideways")
    assert resp.status_code == 200
    assert 'aria-sort="ascending"' in resp.content.decode()   # cost/m² low first


# --- Issue #46: the "Hide seen (n)" toggle -----------------------------------

def _mark_seen(listing):
    listing.seen = True
    listing.save(update_fields=["seen"])


def _toggle(body):
    m = re.search(r'<button type="submit" name="hide_seen" value="(\d)" class="([^"]*)" '
                  r'aria-pressed="(\w+)"[^>]*>Hide seen \((\d+)\)</button>', body)
    assert m, "toggle button missing"
    return {"value": m[1], "on": "on" in m[2].split(), "pressed": m[3], "count": int(m[4])}


def test_hide_seen_button_states_and_count(admin_client, world):
    _mark_seen(world[0])
    off = _toggle(admin_client.get("/").content.decode())
    assert off == {"value": "1", "on": False, "pressed": "false", "count": 1}
    on = _toggle(admin_client.get("/?hide_seen=1").content.decode())
    assert on == {"value": "0", "on": True, "pressed": "true", "count": 1}   # still the number it hides
    assert 'name="hide_seen" value="1" onchange' not in admin_client.get("/").content.decode()  # no checkbox


def test_hide_seen_count_is_scoped_to_the_view(admin_client, world):
    _mark_seen(world[0])
    world[1].dismissed_at = timezone.now()
    world[1].save(update_fields=["dismissed_at"])
    _mark_seen(world[1])
    assert _toggle(admin_client.get("/?show=open").content.decode())["count"] == 1
    assert _toggle(admin_client.get("/?show=dismissed").content.decode())["count"] == 1


def test_hide_seen_click_hides_and_second_click_shows(admin_client, world):
    _mark_seen(world[0])
    shown = _order(admin_client.get("/?hide_seen=0").content.decode())
    hidden = _order(admin_client.get("/?hide_seen=1").content.decode())
    assert str(world[0].pk) in shown and str(world[0].pk) not in hidden
    assert len(hidden) == len(shown) - 1


def test_hide_seen_is_remembered_per_session(admin_client, world):
    _mark_seen(world[0])
    admin_client.get("/?hide_seen=1")
    remembered = admin_client.get("/").content.decode()          # no param: last choice applies
    assert _toggle(remembered)["pressed"] == "true"
    assert str(world[0].pk) not in _order(remembered)
    admin_client.get("/?hide_seen=0")                             # explicit off wins and sticks
    assert _toggle(admin_client.get("/").content.decode())["pressed"] == "false"


def test_toggle_form_keeps_sort_direction_and_changed(admin_client, world):
    body = admin_client.get("/?sort=price&dir=desc&changed=1").content.decode()
    assert 'name="dir" value="desc"' in body and 'name="changed" value="1"' in body
    # Picking another sort from the dropdown drops the stale direction first.
    assert "getElementById('sort-dir-field')" in body


def test_empty_state_link_shows_seen_even_when_remembered(admin_client, world):
    for listing in world:
        _mark_seen(listing)
    body = admin_client.get("/?hide_seen=1").content.decode()
    assert "Everything open is marked seen" in body
    assert 'href="?show=open&amp;sort=cost_m2&amp;hide_seen=0"' in body
    assert _order(admin_client.get("/?show=open&sort=cost_m2&hide_seen=0").content.decode())


# --- Issue #69: direction toggle in the filter bar (the only control on mobile) --

def _dir_link(body):
    m = re.search(r'<a class="btn sort-dir" href="([^"]+)" data-dir="(\w+)"\s+'
                  r'aria-label="([^"]+)"\s+title="([^"]+)">(.)</a>', body)
    assert m, "direction toggle missing"
    return {"href": m[1].replace("&amp;", "&"), "dir": m[2], "label": m[3], "arrow": m[5]}


def test_direction_toggle_states(admin_client, world):
    asc = _dir_link(admin_client.get("/?sort=price&dir=asc").content.decode())
    assert asc["dir"] == "asc" and asc["arrow"] == "▲"
    assert asc["label"] == "Sort direction: ascending. Activate to reverse."
    assert asc["href"] == "?show=open&sort=price&dir=desc"
    desc = _dir_link(admin_client.get("/?sort=price&dir=desc").content.decode())
    assert desc["dir"] == "desc" and desc["arrow"] == "▼" and "descending" in desc["label"]
    assert desc["href"].endswith("sort=price&dir=asc")


def test_direction_toggle_uses_the_default_when_no_dir(admin_client, world):
    link = _dir_link(admin_client.get("/").content.decode())        # cost/m² is asc by default
    assert link["dir"] == "asc" and link["href"].endswith("sort=cost_m2&dir=desc")
    newest = _dir_link(admin_client.get("/?sort=newest").content.decode())
    assert newest["dir"] == "desc" and newest["href"].endswith("sort=newest&dir=asc")


def test_one_tap_reverses_the_order(admin_client, world):
    before = _order(admin_client.get("/?sort=price&dir=asc").content.decode())
    link = _dir_link(admin_client.get("/?sort=price&dir=asc").content.decode())["href"]
    after = _order(admin_client.get("/" + link).content.decode())
    assert after == before[::-1] and len(before) == 3


def test_direction_toggle_keeps_filters(admin_client, world):
    _mark_seen(world[0])
    body = admin_client.get("/?show=open&search=1&hide_seen=1&changed=1&sort=address&dir=asc").content.decode()
    href = _dir_link(body)["href"]
    assert href.startswith("?show=open&search=1&hide_seen=1&changed=1&sort=address&dir=desc")
