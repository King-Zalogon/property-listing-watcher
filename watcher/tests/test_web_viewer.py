"""The web viewer (web/) end to end: a real browser against the local Supabase
emulator filled through the real cloud_sync push (DemoCloud). Skipped unless
Playwright/Chromium and the emulator are available; CI requires them."""
import os
import re
from datetime import datetime

import pytest

from watcher.devtools import cloudstack
from watcher.devtools.screenshots import TILE_URL, serve_blank_tile

_ok, _why = cloudstack.available()
if not _ok and os.environ.get("PW_REQUIRE_CLOUDSTACK"):
    raise RuntimeError(f"PW_REQUIRE_CLOUDSTACK is set but the emulator is unavailable: {_why}")
playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
pytestmark = pytest.mark.skipif(not _ok, reason=f"emulator unavailable: {_why}")

EMAIL, PASSWORD = cloudstack.DEMO_VIEWER


@pytest.fixture
def cloud():
    """Give every browser test a fresh database with the canonical demo rows.

    Tests in this module exercise real Postgres/PostgREST and several deliberately
    insert, update, and delete rows. Sharing this database at module scope made a
    test's result depend on which test had run before it.
    """
    with cloudstack.DemoCloud() as sb:
        sb.test_now = datetime.fromisoformat(sb.psql("select now()"))
        yield sb


# Module, never session (Issue #312): Playwright's sync API runs an event loop while a browser is
# open, and Django refuses database calls from any test that runs while that loop exists.
@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(executable_path=os.environ.get("PW_CHROMIUM_EXECUTABLE") or None)
        except Exception as exc:  # no browser installed
            if os.environ.get("PW_REQUIRE_CLOUDSTACK"):
                raise
            pytest.skip(f"Chromium unavailable: {exc}")
        yield b
        b.close()


ENGLISH = "try { if (!localStorage.getItem('pw.lang')) localStorage.setItem('pw.lang', 'en'); } catch (e) {}"


@pytest.fixture
def new_context(browser, cloud):
    """Fixture-owned sessions: close them before destroying this test's database.

    Fix Date to the database anchor; ordinary timers keep running. Tests that
    need timer boundaries install/advance Playwright Clock explicitly.
    """
    contexts = []

    def create():
        ctx = browser.new_context()
        ctx.route(TILE_URL, serve_blank_tile)        # the Map page's tiles: no network in tests
        contexts.append(ctx)
        pg = ctx.new_page()
        pg.clock.set_fixed_time(cloud.test_now)
        return ctx, pg

    yield create
    for ctx in reversed(contexts):
        ctx.close()


@pytest.fixture
def page(new_context, cloud):
    ctx, pg = new_context()
    ctx.add_init_script(ENGLISH)          # the viewer's default is Spanish; these tests read English
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(cloud.url + "/")
    yield pg
    assert not errors, f"JavaScript errors: {errors}"


@pytest.fixture
def open_as(new_context, cloud):
    """Open an isolated, fixture-owned signed-in browser session."""
    def _open(email, password):
        ctx, pg = new_context()
        ctx.add_init_script(ENGLISH)
        pg.goto(cloud.url + "/")
        _sign_in(pg, email, password)
        return pg

    return _open


def _clock_sql(cloud, statement):
    """Construct temporal rows at the browser's fixed instant, not query time.

    Only test SQL is substituted; PostgREST/RPC/server timestamps remain real.
    """
    anchor = "'" + cloud.test_now.isoformat() + "'::timestamptz"
    return cloud.psql(statement.replace("now()", anchor))


def _sign_in(page, email=EMAIL, password=PASSWORD):
    page.fill("#email", email)
    page.fill("#password", password)
    page.click("button[type=submit]")


def _filters(page, name="filters"):
    """Open the panel with the less used filters."""
    page.locator(f"#{name}-toggle").click()
    expect(page.locator(f"#{name}-panel")).to_be_visible()


def _fold(page, key):
    """Open one of the closed sections and return it."""
    section = page.locator(f"details.{key}")
    section.locator("> summary").click()
    expect(section).to_have_attribute("open", "")
    return section


def _open_search(page, name):
    row = page.locator("details.search", has=page.locator("h2", has_text=name))
    row.locator("> summary").click()
    return row


def _switch_language(page):
    page.locator("#menu-btn").click()
    page.locator("#lang-toggle").click()


def test_wrong_password_shows_error(page):
    _sign_in(page, password="nope")
    expect(page.locator("[role=alert]")).to_contain_text("Invalid login credentials")


def test_matches_after_sign_in(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    assert page.locator("h1").inner_text() == "Matches"
    assert page.locator("article.match").count() == 7            # 8 matches, 1 dismissed
    assert "Dismissed (1)" in page.locator(".segmented[aria-label=Show]").inner_text()
    assert "Last synced from the laptop" in page.content()
    assert "null" not in page.locator("main").inner_text()


def _addresses(page):
    return page.locator("article.match h2 a, article.match a[href^='#/listing/']").evaluate_all(
        "els => els.map(e => e.textContent)")


def _address_keys(page):
    return [a.split(" · ", 1)[-1].lower() for a in _addresses(page)]


def _wait_for_order(page, descending):
    """Wait for the asynchronous render without relying on a timed sleep."""
    page.wait_for_function(
        "descending => {"
        " const keys = [...document.querySelectorAll('article.match h2 a, article.match a[href^=\"#/listing/\"]')]"
        ".map(e => e.textContent.split(' · ').at(-1).toLowerCase());"
        " return keys.length === 7 && keys.every((key, i) => i === 0 || "
        " (descending ? keys[i - 1] >= key : keys[i - 1] <= key));"
        "}",
        arg=descending,
    )
    return _address_keys(page)


def test_sort_by_key_and_direction_toggle(page):
    """Issue #45: more sort keys, a direction toggle, kept in the URL hash."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    options = page.locator("select[aria-label=Sort] option").all_inner_texts()
    for label in ("Cost/m²", "Price", "First seen", "m²", "Rooms", "Neighborhood", "Address", "Site"):
        assert label in options
    page.select_option("select[aria-label=Sort]", "address")
    page.wait_for_function("location.hash.includes('sort=address')")
    ascending = _wait_for_order(page, descending=False)
    page.locator("button.sort-dir").click()
    page.wait_for_function("location.hash.includes('dir=desc')")
    expect(page.locator("button.sort-dir")).to_have_attribute("data-dir", "desc")   # waits for the re-render
    assert _wait_for_order(page, descending=True) == ascending[::-1]
    # Choosing another key resets the direction to that key's default.
    page.select_option("select[aria-label=Sort]", "price")
    page.wait_for_function("!location.hash.includes('dir=')")


def test_hide_seen_toggle_counts_and_is_remembered(page):
    """Issue #46: one-click toggle with a count, kept in the hash and in localStorage."""
    import re
    _sign_in(page)
    page.wait_for_selector("article.match")
    _filters(page)
    btn = page.locator("#hide-seen")
    already = page.locator("article.match.seen").count()
    page.locator("article.match input[type=checkbox]:not(:checked)").first.check()
    expect(btn).to_contain_text(f"({already + 1})")     # the count follows the new seen row
    expect(btn).to_have_attribute("aria-pressed", "false")
    hidden = int(re.search(r"\((\d+)\)", btn.inner_text())[1])
    total = page.locator("article.match").count()
    assert hidden >= 1
    btn.click()
    expect(btn).to_have_attribute("aria-pressed", "true")
    expect(page.locator("article.match")).to_have_count(total - hidden)
    assert f"({hidden})" in btn.inner_text()          # the count is what a click removes, not 0
    assert "hide_seen=1" in page.evaluate("location.hash")
    # A hash without the param falls back to the remembered choice.
    page.evaluate("location.hash = '#/'")
    expect(page.locator("#hide-seen")).to_have_attribute("aria-pressed", "true")
    page.locator("#hide-seen").click()
    expect(page.locator("#hide-seen")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("article.match")).to_have_count(total)
    page.evaluate("location.hash = '#/'")
    expect(page.locator("#hide-seen")).to_have_attribute("aria-pressed", "false")


def test_mark_seen_persists_in_cloud(page, cloud):
    _sign_in(page)
    card = page.locator("article.match", has_text="Estomba al 2600")
    card.locator("input[type=checkbox]").check()
    page.wait_for_function("document.querySelector('article.match.seen') !== null")
    assert cloud.psql("select t.seen from triage t join listings l on l.id = t.listing_id "
                      "where l.address_block = 'Estomba al 2600'") == "t"


def test_dismiss_moves_listing_to_dismissed(page, cloud):
    _sign_in(page)
    page.locator("article.match", has_text="Olazábal al 4900").get_by_role("button", name="✕ Dismiss").click()
    page.wait_for_selector("text=Dismissed (2)")
    page.get_by_role("button", name="Dismissed (2)").click()
    expect(page.locator("article.match", has_text="Olazábal al 4900")).to_have_count(1)
    expect(page.locator("article.match")).to_have_count(2)


def test_one_flat_on_two_sites_is_one_card_and_triage_applies_to_both(page, cloud):
    """Issue #232: Hakim's and Elite's Triunvirato 4521 are one Property: one card, "Also at" the
    other agency, and dismissing the card dismisses both listings."""
    _sign_in(page)
    card = page.locator("article.match", has_text="Triunvirato 4521")
    expect(card).to_have_count(1)
    expect(card.locator(".also-at")).to_contain_text("Also at:")
    expect(card.locator(".also-at a")).to_have_attribute("target", "_blank")
    # "Open (N)" counts cards (flats), not listings: N is the number of cards shown.
    open_button = page.locator(".segmented button").first
    expect(open_button).to_have_text(f"Open ({page.locator('article.match').count()})")
    card.get_by_role("button", name="✕ Dismiss").click()
    page.wait_for_selector("text=Dismissed (2)")
    assert cloud.psql("select count(*) from triage t join listings l on l.id = t.listing_id "
                      "where l.publication_id in ('7001', 'e-93') and t.dismissed_at is not null") == "2"


def test_a_relisted_flat_says_so_and_counts_days_from_its_first_listing(page, cloud):
    """Issue #232: Elite took Estomba down and relisted it; the card and the listing page say so."""
    _sign_in(page)
    card = page.locator("article.match", has_text="Estomba al 2600")
    expect(card.locator(".badge", has_text="RELISTED")).to_be_visible()
    expect(card).to_contain_text("on the market since")
    assert cloud.psql("select market_since < first_seen - interval '50 days' from listings where publication_id='e-90'") == "t"
    card.locator(".match-title a").click()
    expect(page.locator(".stat-row")).to_contain_text("60 days")
    expect(page.locator(".stat-row")).to_contain_text("with earlier listings")


def test_the_estimate_and_where_the_asking_price_falls(page, cloud):
    """Issue #233: Elite's Olazábal flat asks less than the estimated range: the card says so and
    the listing page warns it may be an error; Hakim's Triunvirato is inside its range."""
    _sign_in(page)
    card = page.locator("article.match", has_text="Olazábal al 4900")
    expect(card.locator(".deal.below")).to_have_text("below estimate")
    expect(page.locator("article.match", has_text="Av. Triunvirato 4521").locator(".deal")).to_have_count(0)
    card.locator(".match-title a").click()
    stat = page.locator(".stat", has_text="Estimated price")
    expect(stat).to_contain_text("USD 67k–86k")
    expect(stat).to_contain_text("Unusually cheap")
    expect(stat).to_contain_text("not closing prices")


def test_the_market_page_shows_each_barrio_and_says_when_there_are_too_few(page, cloud):
    """Issue #234: the demo index has Villa Urquiza falling, Coghlan rising, Saavedra under 10 units."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/market")
    table = page.locator("#market-table")
    expect(table.locator("tbody tr")).to_have_count(3)
    vu = table.locator("tr", has_text="Villa Urquiza")
    expect(vu).to_contain_text("USD 2,620")
    expect(vu.locator(".badge-down")).to_contain_text("-3.3%")
    expect(table.locator("tr", has_text="Coghlan").locator(".badge-up")).to_contain_text("+3.1%")
    expect(table.locator("tr", has_text="Saavedra")).to_contain_text("—")
    expect(page.locator("main")).to_contain_text("fewer than 10 units")
    # Issue #384: the path of the weekly median, with words; a barrio without medians draws nothing.
    expect(vu.locator("svg.spark")).to_have_attribute("aria-label", "5 weeks, -3.3% overall")
    expect(vu.locator("svg.spark")).to_have_class(re.compile(r"\bdown\b"))
    expect(table.locator("tr", has_text="Coghlan").locator("svg.spark.up")).to_have_count(1)
    expect(table.locator("tr", has_text="Saavedra").locator("svg.spark")).to_have_count(0)


def test_the_admin_sites_page_shows_run_health_and_members_do_not(open_as, cloud):
    """Issue #225: the owner sees each site's last verdict and a trend of listings read; a member does not."""
    owner = open_as(*cloudstack.DEMO_VIEWER)
    owner.wait_for_selector("article.match")
    owner.goto(cloud.url + "/#/sites")
    owner.wait_for_selector("#sites-table tbody tr")
    head = owner.locator("#sites-table thead")
    expect(head).to_contain_text("Run health")
    hakim = owner.locator("#sites-table tbody tr", has_text="Hakim")
    expect(hakim.locator(".site-health .badge")).to_be_visible()
    expect(hakim.locator(".spark")).to_have_attribute("aria-label", re.compile(r"Listings read in the last \d+ runs"))
    assert len(hakim.locator(".spark").inner_text()) >= 2
    ana = open_as(*cloudstack.DEMO_MEMBER)
    ana.wait_for_selector("article.match")
    ana.goto(cloud.url + "/#/sites")
    ana.wait_for_selector("#sites-table tbody tr")
    assert ana.locator("#sites-table thead").inner_text().count("Run health") == 0
    assert ana.locator(".spark").count() == 0


@pytest.mark.parametrize("age,message", [
    # Anchored to the page's fixed clock and far from both edges (stale from 30 h, days from 48 h),
    # so how long the suite has been running cannot change the wording.
    ("39 hours", r"The laptop has not synced for 39 hours"),
    ("5 days", r"The laptop has not synced for 5 days"),
])
def test_every_page_with_data_warns_when_the_laptop_has_not_synced_for_over_a_day(page, cloud, age, message):
    _sign_in(page)
    page.wait_for_selector("article.match")
    assert page.locator("#stale-sync").count() == 0
    _clock_sql(cloud, "update sync_meta set value = to_char((now() - interval '" + age + "') at time zone 'utc', "
                          "'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"') where key = 'last_push_at'")
    page.goto(cloud.url + "/#/all")
    page.reload()
    expect(page.locator("#stale-sync")).to_contain_text(re.compile(message))
    page.goto(cloud.url + "/#/sites")
    expect(page.locator("#stale-sync")).to_be_visible()


@pytest.mark.parametrize("theme,background", [("dark", "rgb(30, 38, 48)"), ("light", "rgb(240, 242, 245)")])
def test_the_map_draws_the_located_listings_coloured_by_verdict_and_links_to_each(page, cloud, theme, background):
    """Issue #227: demo 7001 and 7002 have a point; 7002 asks above the model's range, 7001 inside it."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.evaluate("theme => { localStorage.setItem('pw-theme', theme); "
                  "document.documentElement.setAttribute('data-theme', theme); }", theme)
    page.goto(cloud.url + "/#/all")
    page.locator(".subnav").get_by_role("link", name="Map").click()
    expect(page.locator("h1")).to_have_text("Map")
    expect(page.locator("#map-count")).to_contain_text("2 listings with a known location")
    expect(page.locator("#map.leaflet-container")).to_be_visible()
    expect(page.locator("#map")).to_have_css("background-color", background)
    markers = page.locator("#map path.leaflet-interactive")
    expect(markers).to_have_count(2)
    expect(page.locator(".map-legend")).to_contain_text("Within expected (")
    markers.first.click(force=True)
    popup = page.locator(".leaflet-popup-content")
    expect(popup).to_contain_text("Open the listing")
    popup.get_by_role("link", name="Open the listing").click()
    expect(page.locator(".listing-facts")).to_be_visible()
    assert "#/listing/" in page.url


def test_the_map_can_keep_only_my_matches_and_says_when_nothing_is_located(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/map")
    expect(page.locator("#map path.leaflet-interactive")).to_have_count(2)
    cloud.psql("update listings set lat = null, lon = null")
    page.reload()
    expect(page.locator("#map-count")).to_contain_text("No listing has a location yet")
    assert page.locator("#map").count() == 0 or page.locator("#map path").count() == 0


def test_the_market_page_can_show_one_room_band(page, cloud):
    """Issue #234: the rooms selector swaps the segment, and the cut size shows next to the cut share."""
    cloud.psql("insert into market_index (week_end, barrio, kind, active, usd_m2_median, usd_m2_p25, usd_m2_p75, cut_share, "
               "cut_median_pct) select week_end, 'Villa Urquiza', 'rooms:2', 14, 2480, 2300, 2700, 0.5, -7.5 "
               "from market_index where barrio = 'Villa Urquiza' and kind = '' "
               "on conflict do nothing")
    cloud.psql("update market_index set cut_median_pct = -4.2 where barrio = 'Villa Urquiza' and kind = ''")
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/market")
    vu = page.locator("#market-table tr", has_text="Villa Urquiza")
    expect(vu).to_contain_text("(median cut -4.2%)")
    page.locator("#market-rooms").select_option("2")
    expect(page.locator("#market-table tbody tr")).to_have_count(1)           # only the band that has rows
    expect(page.locator("#market-table")).to_contain_text("USD 2,480")
    expect(page.locator("#market-table")).to_contain_text("(median cut -7.5%)")
    assert "rooms=2" in page.url


def test_the_listing_page_compares_with_similar_flats_once_there_are_enough(page, cloud):
    """Issue #234: demo 7001 (2 rooms, 42 m2) has two look-alikes: not enough; five more make a verdict."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/1")
    card = page.locator("details.comparables")
    expect(card.locator("h2")).to_have_text("Similar listings")
    expect(card).to_contain_text("Villa Urquiza, 2 rooms, 34 to 50 m².")
    expect(card).to_contain_text("Only 2 similar listings: too few to compare.")
    cloud.psql("insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, status, "
               "first_seen, rooms, m2, usd_price, cost_per_m2, operation_type) "
               "select 9300 + g, (select min(id) from sites), 'cmp' || g, 'Villa Urquiza', 'Departamento', 'Cmp ' || g, "
               "'active', now(), 2, 42, 100000, 2400 + g * 100, 'sale' from generate_series(1, 5) g")
    try:
        page.goto(cloud.url + "/#/listing/2")
        page.goto(cloud.url + "/#/listing/1")
        expect(card).to_contain_text("7 similar listings for sale; the median asks USD")
        expect(card).to_contain_text("This one is cheaper per m² than")
    finally:
        cloud.psql("delete from listings where id between 9301 and 9305")


def test_matches_can_show_only_the_units_below_expected(page, cloud):
    """#233: a toggle keeps only the cards under the valuation (range or flag), and remembers it in the URL."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    total = page.locator("article.match").count()
    _filters(page)
    toggle = page.locator("#below-only")
    expect(toggle).to_have_text("Below expected (1)")
    toggle.click()
    expect(page.locator("article.match")).to_have_count(1)
    expect(page.locator("article.match")).to_contain_text("Olazábal al 4900")
    assert "deal=below" in page.url
    page.locator("#below-only").click()
    expect(page.locator("article.match")).to_have_count(total)


def test_cards_show_their_price_trend_and_filter_to_drops_or_new(page, cloud):
    """Issue #373: demo 7002 went 84,000 -> 82,000 -> 78,500: a sparkline with words; chips narrow to drops / new."""
    was_new = cloud.psql("select coalesce(string_agg(id::text, ','), '') from listings where is_new")
    cloud.psql("update listings set is_new = (id = 2)")
    try:
        _sign_in(page)
        page.wait_for_selector("article.match")
        total = page.locator("article.match").count()
        card = page.locator("article.match", has=page.locator('a[href="#/listing/2"]'))
        spark = card.locator("svg.spark")
        expect(spark).to_have_attribute("aria-label", "3 asking prices, -6.5% overall")
        expect(spark).to_have_class(re.compile(r"\bdown\b"))
        _filters(page)
        drops = page.locator("#drops-only")
        expect(drops).to_have_text(re.compile(r"^Price dropped \(\d+\)$"))
        drops.click()
        expect(card).to_be_visible()
        assert "drops=1" in page.url and page.locator("article.match").count() <= total
        page.locator("#drops-only").click()
        expect(page.locator("article.match")).to_have_count(total)
        new = page.locator("#new-only")
        expect(new).to_have_text("New (1)")
        new.click()
        expect(page.locator("article.match")).to_have_count(1)
        expect(page.locator("article.match")).to_contain_text("78,500")
    finally:
        cloud.psql("update listings set is_new = false;"
                   + (f"update listings set is_new = true where id in ({was_new})" if was_new else ""))


def test_matches_filter_by_monthly_outlay_and_all_in_cost(page, cloud):
    """Issue #375: demo 7002 asks USD 78,500; at the demo MEP (1,225) its all-in high end is USD 85,714."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    total = page.locator("article.match").count()
    card = page.locator("article.match", has=page.locator('a[href="#/listing/2"]'))
    page.goto(cloud.url + "/#/?max_total=85715")
    expect(card).to_be_visible()
    page.goto(cloud.url + "/#/?max_total=85713")
    expect(card).to_have_count(0)
    assert page.locator("#max-total").input_value() == "85713"
    page.goto(cloud.url + "/#/?max_monthly=1000000000")
    expect(page.locator("article.match")).to_have_count(total)
    expect(card.locator(".monthly-outlay")).to_have_text(re.compile(r"^≈ ARS [\d,]+/month$"))
    page.fill("#max-monthly", "1")
    page.press("#max-monthly", "Enter")
    expect(page.locator("article.match")).to_have_count(0)
    assert "max_monthly=1" in page.url
    page.fill("#max-monthly", "")
    page.press("#max-monthly", "Enter")
    expect(page.locator("article.match")).to_have_count(total)


def test_cards_can_be_picked_and_compared_side_by_side(page, cloud):
    """Issue #376: pick two cards on Matches, open Compare: one column each, the best value marked in words."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.evaluate("localStorage.removeItem('pw-compare')")
    page.reload()
    page.wait_for_selector("article.match")
    cards = page.locator("article.match")
    expect(page.locator("#compare-bar")).to_be_hidden()
    first = cards.nth(0).locator(".compare-pick")
    first.click()
    expect(first).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#compare-bar")).to_contain_text("1 listing picked to compare")
    assert "#/listing/" not in page.url                                # the button does not open the card
    cards.nth(1).locator(".compare-pick").click()
    bar = page.locator("#compare-bar")
    expect(bar).to_contain_text("2 listings picked to compare.")
    bar.get_by_role("link", name="Compare").click()
    table = page.locator("table.compare-table")
    expect(table.locator("thead th")).to_have_count(3)                 # the facts column + two listings
    expect(table.locator("tbody th").first).to_have_text("Asking price")
    expect(table.locator("td.best").first).to_contain_text("(best)")
    expect(page.locator("table.compare-table tbody tr", has_text="All-in cost")).to_contain_text("USD")
    # Removing one leaves too few to compare; the choice persists in the browser.
    table.locator("thead").get_by_role("button", name="Remove").first.click()
    expect(page.locator("#compare-empty")).to_have_text("Pick at least two listings to compare.")
    assert page.evaluate("JSON.parse(localStorage.getItem('pw-compare')).length") == 1
    page.evaluate("localStorage.removeItem('pw-compare')")


def test_a_compare_link_is_shareable_and_marks_the_cheapest(page, cloud):
    """The ids in the URL win over the browser's own picks; the cheapest asking price is the best of its row."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    prices = dict(row.split("|") for row in cloud.psql(
        "select string_agg(id || '|' || usd_price, ',') from listings where id in (2, 3)").split(","))
    page.goto(cloud.url + "/#/compare?ids=2,3")
    row = page.locator("table.compare-table tbody tr", has_text="Asking price")
    cheapest = min(("2", "3"), key=lambda i: float(prices[i]))
    column = 1 if cheapest == "2" else 2
    expect(row.locator("td").nth(column - 1)).to_have_class(re.compile(r"\bbest\b"))
    expect(page.locator("table.compare-table thead th").nth(column).locator("a").first).to_have_attribute(
        "href", f"#/listing/{cheapest}")


def test_for_you_waits_for_enough_decisions_then_ranks_with_reasons(page, cloud):
    """Issue #238: with the demo's few decisions the page says how many are missing and keeps cost/m2; with 60
    decisions (balcony + cheap for the area kept, the rest dismissed) it ranks and says why."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    first = lambda: page.locator("article.match .match-title a").first.get_attribute("href")   # noqa: E731
    by_cost = first()
    page.goto(cloud.url + "/#/?sort=affinity")
    expect(page.locator("#affinity-note")).to_contain_text("more decisions")
    assert first() == by_cost                                           # not ready: the usual order
    owner = cloudstack.user_id_for(cloudstack.DEMO_VIEWER[0])
    cloud.psql(
        "insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, status, "
        "first_seen, rooms, m2, usd_price, cost_per_m2, operation_type, vs_area_pct, balcony) "
        "select 9400 + g, (select min(id) from sites), 'rk' || g, 'Villa Urquiza', 'Departamento', 'Rank ' || g, "
        "'active', now(), 2, 50, 80000, 1600, 'sale', case when g % 3 = 0 then 10 else -12 end, g % 2 = 0 "
        "from generate_series(1, 60) g;"
        f"insert into user_matches (user_id, listing_id) select '{owner}', 9400 + g from generate_series(1, 60) g;"
        "insert into triage (listing_id, user_id, seen, dismissed_at, updated_at) "
        f"select 9400 + g, '{owner}', g % 2 = 0 and g % 3 <> 0, "
        "case when g % 2 = 0 and g % 3 <> 0 then null else now() end, now() - (g || ' minutes')::interval "
        "from generate_series(1, 60) g")
    try:
        page.goto(cloud.url + "/#/")
        page.goto(cloud.url + "/#/?sort=affinity")
        note = page.locator("#affinity-note")
        expect(note).to_contain_text(re.compile(r"learned in this browser from \d+ of your decisions"))
        expect(page.locator("article.match .affinity-reasons").first).to_contain_text("For you:")
        expect(page.locator("article.match .affinity-reasons").first).to_contain_text("with a balcony")
    finally:
        cloud.psql("delete from listings where id between 9401 and 9460")
def test_the_listing_page_can_pick_for_comparison_and_compare_shows_each_history(page, cloud):
    """Issue #385: pick from two listing pages, open Compare from the second; demo 7002's column draws its history."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.evaluate("localStorage.removeItem('pw-compare')")
    page.goto(cloud.url + "/#/listing/2")
    pick = page.locator(".status-line .compare-pick")
    expect(pick).to_have_text("Compare")
    expect(page.locator("#compare-open")).to_be_hidden()
    pick.click()
    expect(pick).to_have_attribute("aria-pressed", "true")
    page.goto(cloud.url + "/#/listing/3")
    other = page.locator(".status-line .compare-pick")
    expect(other).to_have_attribute("aria-pressed", "false")           # listing 3's own button, not 2's still on screen
    other.click()
    link = page.locator("#compare-open")
    expect(link).to_have_text("Compare (2)")
    link.click()
    row = page.locator("table.compare-table tbody tr", has_text="Asking price")
    expect(row.locator("td").nth(0).locator("svg.spark")).to_have_attribute(
        "aria-label", "3 asking prices, -6.5% overall")
    page.evaluate("localStorage.removeItem('pw-compare')")
def test_on_a_phone_the_filter_chips_keep_their_labels_on_one_line(page, cloud):
    """Issue #383: at 390px the chips wrap onto rows instead of squeezing each label over two or three lines."""
    page.set_viewport_size({"width": 390, "height": 844})
    _sign_in(page)
    page.wait_for_selector("article.match")
    _filters(page)
    chips = page.locator(".segmented.chips button")
    assert chips.count() >= 3
    for i in range(chips.count()):
        box = chips.nth(i).bounding_box()
        assert 44 <= box["height"] <= 52, (chips.nth(i).inner_text(), box)      # one line, a full touch target
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth") <= 390         # no sideways page scroll


def test_flags_only_say_below_expected_and_never_a_price(page, cloud):
    """Option B (2026-10-14): a calibrated but imprecise model pushes only the floor, for listings under it."""
    cloud.psql("update listings set estimate_usd = null, estimate_high_usd = null where estimate_usd is not null;"
               "update listings set estimate_low_usd = null where address_block <> 'Olazábal al 4900';")
    _sign_in(page)
    card = page.locator("article.match", has_text="Olazábal al 4900")
    expect(card.locator(".deal.below")).to_have_text("below expected")
    expect(card).not_to_contain_text("below estimate")
    listing_id = cloud.psql("select id from listings where address_block = 'Olazábal al 4900'")
    page.goto(cloud.url + f"/#/listing/{listing_id}")
    stat = page.locator(".stat", has_text="Price vs. similar units")
    expect(stat).to_contain_text("Below expected")
    expect(stat).to_contain_text("not yet accurate enough to show an estimated price")
    expect(page.locator(".stat-row")).not_to_contain_text("Estimated price")
    expect(page.locator(".stat-row")).not_to_contain_text("k–")


def test_an_inferred_barrio_is_marked(page, cloud):
    """Issue #224: Mandia published no barrio for m-312; the one inferred from the block says so."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    listing_id = cloud.psql("select id from listings where publication_id = 'm-312'")
    page.goto(cloud.url + f"/#/listing/{listing_id}")
    expect(page.locator("p.sub")).to_contain_text("Villa Urquiza (inferred from the block)")


@pytest.mark.parametrize(("width", "view_box"), [(617, "0 0 360 220"), (618, "0 0 720 240")])
def test_listing_page_chart_and_note(page, cloud, width, view_box):
    page.set_viewport_size({"width": width, "height": 860})
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    _fold(page, "prices")
    expect(page.locator(".price-chart svg")).to_be_visible()
    assert page.locator(".price-chart svg").get_attribute("viewBox") == view_box
    assert page.locator(".price-chart svg circle.marker").count() == 3
    _fold(page, "notes")
    page.fill("#note", "Call Monday")
    page.get_by_role("button", name="Save note").click()
    page.wait_for_selector("text=Note saved.")
    assert cloud.psql("select note from triage where listing_id = 2") == "Call Monday"


def test_listing_page_walks_the_list_it_was_opened_from_and_dismiss_moves_on(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    count = page.locator("article.match").count()
    first = page.locator("article.match .match-title a").first
    first_title = first.inner_text()
    first.click()
    nav = page.locator(".listing-nav")
    expect(nav).to_contain_text(f"1 of {count}")
    expect(nav.get_by_role("link", name="← Previous")).to_have_count(0)   # first of the list: no previous
    nav.get_by_role("link", name="Next →").click()
    expect(page.locator(".listing-nav")).to_contain_text(f"2 of {count}")
    second_title = page.locator("h1").inner_text()
    assert second_title != first_title
    page.locator(".listing-nav").get_by_role("link", name="← Previous").click()
    expect(page.locator("h1")).to_have_text(first_title)
    # Dismissing from the page lands on the next listing, and Undo brings the dismissed one back.
    page.get_by_role("button", name="✕ Dismiss").click()
    expect(page.locator("h1")).to_have_text(second_title)
    page.locator(".toast-action").click()
    expect(page.locator("h1")).to_have_text(first_title)
    expect(page.get_by_role("button", name="✕ Dismiss")).to_be_visible()


def test_a_listing_opened_directly_has_no_list_navigation(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    page.wait_for_selector(".listing-facts")
    expect(page.locator(".listing-nav")).to_have_count(0)


def test_the_listing_page_states_the_negotiation_facts(page, cloud):
    """Issues #235/#244: demo 7002 went 84,000 -> 82,000 -> 78,500 over 12 days; facts, with the caveat."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    card = _fold(page, "prices")
    expect(card.locator("h2")).to_have_text("Price history")
    expect(card.locator(".fold-answer")).to_have_text("-6.5% · 2 price changes")
    expect(card).to_contain_text("Cut 2 times: -6.5% since the first price we saw.")
    expect(card).to_contain_text("The last cut was today.")
    expect(card).to_contain_text("not a prediction")
    expect(card).not_to_contain_text("Raised")


def test_the_negotiation_card_places_the_price_in_the_barrio_and_states_the_agencys_habits(page, cloud):
    """Issue #235: demo 7002 (Villa Urquiza) against the barrio's weekly index, and its agency's cut habits."""
    cloud.psql("insert into agency_behavior (agency, listings, cut_share, first_cut_days_median, total_move_pct_median) "
               "select source_agency, 24, 0.375, 21, -6.5 from listings where id = 2 "
               "on conflict (agency) do update set listings = 24")
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    card = _fold(page, "prices").locator(".negotiation")
    expect(card).to_contain_text("Cut 2 times")
    expect(card).to_contain_text(re.compile(r"Its asking USD/m\S* is in the cheapest quarter of Villa Urquiza listings this week \(46 units\)"))
    expect(card).to_contain_text("cut the price on 38% of its 24 listings.")
    expect(card).to_contain_text("the first cut usually comes after 21 days and the median total move is -6.5%")
    cloud.psql("delete from agency_behavior")


def test_the_listing_page_states_the_total_cost_and_the_assumptions_are_editable(page, cloud):
    """Issue #237: demo 7002 (USD 78,500) with the demo MEP quote; changing an assumption repaints and is kept."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    card = _fold(page, "cost")
    expect(card.locator("h2")).to_have_text("Total cost")
    expect(card).to_contain_text("Price plus buying costs: USD 83,")
    expect(card).to_contain_text("Stamp tax (buyer's half): USD 1,060.")
    expect(card).to_contain_text("A USD 58,875 loan (≈ 44,175 UVA; 75% of the price) over 20 years, 4.5% nominal rate.")
    expect(card).to_contain_text(re.compile(r"First instalment: USD 372 \(≈ ARS 456,279, 279\.47 UVA\); fixed in UVA"))
    expect(card).to_contain_text("MEP dollar of 1,225")
    expect(card).to_contain_text("UVA at ARS 1,632.65 on")
    card.locator(".cost-assumptions summary").click()
    page.fill("#cost-years", "30")
    expect(card).to_contain_text("over 30 years")
    page.fill("#cost-incomeArs", "1000000")
    expect(card.locator("li.warn")).to_contain_text("more than a bank usually accepts")
    page.reload()
    expect(page.locator("details.cost")).to_contain_text("over 30 years")          # kept in this browser
    page.evaluate("localStorage.removeItem('pw-cost')")


def test_the_listing_page_says_what_is_near_and_a_listing_without_a_location_has_no_card(page, cloud):
    """Issue #236: demo 7002 sits by Plaza Italia (line D); the card is straight-line facts with the licence."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    card = _fold(page, "places")
    expect(card.locator("h2")).to_have_text("Nearby")
    expect(card).to_contain_text("Subte Plaza Italia (D):")
    expect(card).to_contain_text("away")
    expect(card).to_contain_text("Straight-line distance")
    expect(card).to_contain_text("CC BY 2.5 AR")
    page.goto(cloud.url + "/#/listing/6")
    expect(page.locator("details.places")).to_have_count(0)           # retries until the page has re-rendered


def test_listing_facts_on_cards_and_detail_are_normalized_and_provenanced(page, cloud):
    from urllib.parse import urlsplit

    requests = []
    page.on("request", lambda request: requests.append(request.url))
    _sign_in(page)
    card = page.locator("article.match", has_text="Hakim Propiedades").filter(has_text="Monroe al 5100")
    expect(card).to_contain_text("Monthly expenses: ARS 125,000.5")
    expect(card).to_contain_text("No garage")
    expect(card).to_contain_text("Has a balcony")

    page.goto(cloud.url + "/#/listing/2")
    expect(page.locator("#listing-facts-title")).to_have_text("Listing facts")
    facts = page.locator(".listing-facts")
    expect(facts).to_contain_text("ARS 125,000.5")
    expect(facts).to_contain_text("12 years")
    expect(facts).to_contain_text("No garage")
    expect(facts).to_contain_text("Not a new build")
    expect(facts).not_to_contain_text("Terrace")
    expect(facts).to_contain_text("Rear-facing")
    expect(facts).to_contain_text("61.5 m²")
    expect(facts).to_contain_text("67 m²")
    expect(facts.locator("details summary")).to_have_text("How these facts were obtained")
    facts.locator("details summary").focus()
    expect(facts.locator("details summary")).to_be_focused()
    facts.locator("details summary").press("Enter")
    expect(facts.locator("details")).to_have_attribute("open", "")
    expect(facts.locator("details")).to_contain_text("Structured data from the site")
    expect(facts.locator("details")).to_contain_text("Listing text")
    assert page.locator(".listing-facts img").count() == 0
    assert "OPORTUNIDAD PH" not in page.locator("main").inner_text()
    assert all(urlsplit(url).netloc == urlsplit(cloud.url).netloc for url in requests), requests
    page.set_viewport_size({"width": 360, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_listings_without_facts_omit_unknown_values(page, cloud):
    _sign_in(page)
    card = page.locator("article.match", has_text="Av. Triunvirato 4521")
    assert card.locator(".match-facts").count() == 0
    page.goto(cloud.url + "/#/listing/1")
    expect(page.locator("main h1")).to_contain_text("Av. Triunvirato 4521")
    facts = page.locator(".listing-facts")
    expect(facts).to_contain_text("Covered area")
    expect(facts).to_contain_text("42 m²")
    expect(facts).not_to_contain_text("Garage")
    expect(facts).not_to_contain_text("Terrace")


def test_request_a_site(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/requests")
    page.fill("#req-url", "https://www.agencia-test.com.ar/")
    page.get_by_role("button", name="Request").click()
    page.wait_for_selector("text=agencia-test.com.ar")
    assert cloud.psql("select status from site_requests where url like '%agencia-test%'") == "pending"
    page.wait_for_selector("text=Requested by you")                 # the submitter recognises their own request


def test_a_site_already_requested_or_tracked_is_answered_before_asking(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/requests")
    before = cloud.psql("select count(*) from site_requests")
    page.fill("#req-url", "http://inmobiliaria-nueva.com.ar")       # pending in the demo data, written differently
    page.get_by_role("button", name="Request").click()
    page.wait_for_selector("text=Already requested")
    tracked = cloud.psql("select base_url from sites order by id limit 1")
    page.fill("#req-url", tracked)
    page.get_by_role("button", name="Request").click()
    page.wait_for_selector("text=Already tracked")
    assert cloud.psql("select count(*) from site_requests") == before


def test_an_address_the_crawler_would_not_use_is_refused_with_a_plain_message(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/requests")
    page.fill("#req-url", "https://agencia-puerto.com.ar:8080/")
    page.get_by_role("button", name="Request").click()
    page.wait_for_selector("text=Only plain web addresses are accepted")
    assert cloud.psql("select count(*) from site_requests where url like '%agencia-puerto%'") == "0"


def test_stranger_sees_nothing(page):
    _sign_in(page, "stranger@example.com", "pw")
    expect(page.locator("#welcome")).to_be_visible()
    assert page.locator("article.match").count() == 0


def test_a_second_member_signs_in_and_a_stranger_is_still_locked_out(open_as):
    ana = open_as(*cloudstack.DEMO_MEMBER)
    ana.wait_for_selector("article.match")
    # matches and triage are per person (#156, #160): Ana's one search (Coghlan) matches one listing, and
    # nothing the owner dismissed or searched for is hers
    assert ana.locator("article.match").count() == 1
    assert "Estomba al 2600" in ana.locator("article.match").inner_text()
    assert "Dismissed (0)" in ana.locator(".segmented[aria-label=Show]").inner_text()
    stranger = open_as(*cloudstack.DEMO_STRANGER)
    expect(stranger.locator("#welcome")).to_be_visible()
    assert stranger.locator("article.match").count() == 0


def test_back_to_zalonline_is_reachable_signed_out_and_signed_in_without_signing_out(page):
    link = page.get_by_role("link", name="Back to Zalonline")             # the sign-in screen (Issue #106)
    expect(link).to_be_visible()
    assert link.get_attribute("href") == "https://zalonline.vercel.app/"
    link.focus()
    assert page.evaluate("document.activeElement.textContent") == "Back to Zalonline"   # keyboard reachable
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.locator("#menu-btn").click()
    header_link = page.locator("header.topbar").get_by_role("menuitem", name="Back to Zalonline")
    expect(header_link).to_be_visible()
    assert header_link.get_attribute("href") == "https://zalonline.vercel.app/"
    assert header_link.get_attribute("target") is None                     # same tab
    assert page.locator("#sign-out").is_visible()                          # the link does not sign anyone out


def test_a_member_sees_decisions_as_read_only_and_the_owner_keeps_the_buttons(open_as, cloud):
    ana = open_as(*cloudstack.DEMO_MEMBER)
    ana.wait_for_selector("article.match")
    ana.goto(cloud.url + "/#/requests")
    ana.wait_for_selector("text=Waiting for the owner to review it.")
    assert ana.get_by_role("button", name="Approve").count() == 0
    owner = open_as(*cloudstack.DEMO_VIEWER)
    owner.wait_for_selector("article.match")
    owner.goto(cloud.url + "/#/sites")
    expect(owner.get_by_role("button", name="Apply and resume").first).to_be_visible()


def test_members_see_only_the_site_list_and_everyone_gets_links_to_the_agencies(open_as, cloud):
    ana = open_as(*cloudstack.DEMO_MEMBER)
    ana.wait_for_selector("article.match")
    ana.goto(cloud.url + "/#/sites")
    ana.wait_for_selector("#sites-table tbody tr")
    text = ana.locator("main").inner_text()
    assert "Last synced from the laptop" in text                       # the indicator of the last run stays
    for hidden in ("Run now", "Recent runs", "is paused", "Apply and resume", "replacement scraper"):
        assert hidden not in text, hidden
    assert ana.locator("main").get_by_role("button").count() == 0        # no Run now, no Cancel, no Apply
    bases = [r.split("|") for r in cloud.psql("select name || '|' || base_url from sites order by name").splitlines()]
    links = ana.locator("#sites-table tbody tr td:first-child a[href]")
    assert links.count() >= len(bases)
    hrefs = {links.nth(i).get_attribute("href").rstrip("/") for i in range(links.count())}
    assert {base.rstrip("/") for _name, base in bases} <= hrefs
    first = links.first
    assert first.get_attribute("target") == "_blank" and "noopener" in first.get_attribute("rel")
    owner = open_as(*cloudstack.DEMO_VIEWER)                              # the owner keeps everything, links included
    owner.wait_for_selector("article.match")
    owner.goto(cloud.url + "/#/sites")
    owner.wait_for_selector("#sites-table tbody tr")
    assert owner.get_by_role("heading", name="Recent runs").count() == 1
    assert owner.locator("section.run-now").count() == 1
    assert owner.locator("#sites-table tbody tr td:first-child a[href]").count() == links.count()


def test_the_footer_shows_the_viewer_and_laptop_versions_and_warns_when_they_differ(page, cloud):
    import json
    from pathlib import Path
    expected = (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
    _sign_in(page)
    page.wait_for_selector("article.match")
    footer = page.locator("#app-version")
    expect(footer).to_contain_text(f"Viewer v{expected}")
    # what the demo push recorded ("hosted runner" when this test itself runs under GitHub Actions)
    expect(footer).to_contain_text(re.compile(rf"(laptop|hosted runner) v{re.escape(expected)}"))
    assert "different versions" not in footer.inner_text()
    original = cloud.psql("select value from sync_meta where key = 'app_version'")
    old = {**json.loads(original), "version": "0.0.1", "commit": "1111111"}
    cloud.psql("update sync_meta set value = '" + json.dumps(old) + "' where key = 'app_version'")
    page.reload()
    page.wait_for_selector("article.match")
    expect(page.locator("#app-version")).to_contain_text("different versions")


def test_all_listings_is_paged_on_the_server_25_50_100_with_a_page_count(page, cloud):
    import json
    cloud.psql("insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, "
               "status, first_seen) select 1000 + g, (select min(id) from sites), 'bulk' || g, 'Palermo', "
               "'Departamento', 'Bulk ' || g, 'active', now() - (g || ' minutes')::interval "
               "from generate_series(1, 130) g;")
    calls = []
    page.on("request", lambda r: calls.append((r.method, r.url, r.post_data)))
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/all")
    page.wait_for_selector("#all-table tbody tr")
    rows = page.locator("#all-table tbody tr")   # expect(...).to_have_count waits for the re-render (#202)
    pager = page.locator("#all-pager")
    expect(rows).to_have_count(50)                                   # 50 by default
    expect(page.locator("#all-range")).to_have_text("Showing 1–50 of 141.")
    expect(pager).to_contain_text("Page 1 of 3")
    pager.get_by_role("button", name="Next ›").click()
    expect(pager).to_contain_text("Page 2 of 3")
    expect(rows).to_have_count(50)
    assert "page=2" in page.url
    pager.get_by_role("button", name="3", exact=True).click()
    expect(pager).to_contain_text("Page 3 of 3")
    expect(page.locator("#all-range")).to_have_text("Showing 101–141 of 141.")
    expect(rows).to_have_count(41)
    expect(pager.get_by_role("button", name="Next ›")).to_be_disabled()
    page.get_by_label("Per page").select_option("25")                # a new size goes back to page 1
    expect(pager).to_contain_text("Page 1 of 6")
    expect(rows).to_have_count(25)
    page.goto(cloud.url + "/#/all")                                  # remembered in this browser
    page.wait_for_selector("#all-table tbody tr")
    assert page.get_by_label("Per page").input_value() == "25"
    page.get_by_label("Per page").select_option("100")
    expect(pager).to_contain_text("Page 1 of 2")
    expect(rows).to_have_count(100)
    page.locator(".filter-bar select").nth(0).select_option("Palermo")       # filters keep working and recount the pages
    expect(page.locator("#all-range")).to_have_text("Showing 1–100 of 130.")
    expect(pager).to_contain_text("Page 1 of 2")
    page.locator(".filter-bar select").nth(0).select_option("__none__")
    expect(page.locator("#all-table tbody tr")).to_have_count(1)
    expect(page.locator("#all-pager")).to_contain_text("Page 1 of 1")
    # Only pages crossed the network: never the whole catalogue (the page used to download all of it).
    listing_calls = [c for c in calls if "/rest/v1/listings" in c[1]]
    assert listing_calls == [], listing_calls
    paged = [json.loads(c[2]) for c in calls if "/rpc/all_listings_page" in c[1]]
    assert paged and all(body["p_limit"] in (25, 50, 100) for body in paged)


def test_since_your_last_visit_is_per_person_and_a_price_drop_brings_a_dismissed_listing_back(page, cloud, open_as):
    owner = cloudstack.user_id_for(cloudstack.DEMO_VIEWER[0])
    ana = cloudstack.user_id_for(cloudstack.DEMO_MEMBER[0])
    _clock_sql(cloud,
        "insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, usd_price, "
        "m2, status, first_seen) select v.id, (select min(id) from sites), 'visit' || v.id, 'Villa Urquiza', "
        "'Departamento', v.address, 70000, 50, 'active', v.seen from (values "
        "(9001, 'Visit New 1', now() - interval '10 minutes'), (9002, 'Visit Dropped 2', now() - interval '10 days'), "
        "(9003, 'Visit Quiet 3', now() - interval '10 days')) as v(id, address, seen);"
        f"insert into user_matches (user_id, listing_id, searches) values ('{owner}', 9001, '{{vu}}'), "
        f"('{owner}', 9002, '{{vu}}'), ('{owner}', 9003, '{{vu}}');"
        "insert into price_points (listing_id, at, price, currency) values (9002, now() - interval '5 days', 100000, 'USD'), "
        "(9002, now() - interval '5 minutes', 90000, 'USD');"
        f"insert into triage (listing_id, user_id, dismissed_at) values (9002, '{owner}', now() - interval '2 hours'), "
        f"(9003, '{owner}', now() - interval '2 hours');"
        f"delete from user_state where user_id in ('{owner}', '{ana}');"
        # the demo's own price changes were recorded when the demo was built, i.e. minutes ago: push them a day back
        "update price_points set at = at - interval '1 day' where listing_id < 9000;")
    _sign_in(page)
    page.wait_for_selector("article.match")
    assert page.locator("#since-strip").count() == 0                       # the very first visit: nothing to compare with
    assert _clock_sql(cloud, f"select count(*) from user_state where user_id = '{owner}' and previous_visit_at is null") == "1"
    # "31 minutes ago" was the last visit: this load is a new visit and that moment is the baseline.
    _clock_sql(cloud, f"update user_state set last_visit_at = now() - interval '31 minutes' where user_id = '{owner}'")
    page.reload()
    page.wait_for_selector("#since-strip")
    strip = page.locator("#since-strip")
    expect(strip).to_contain_text("1 new")
    expect(strip).to_contain_text("1 price drop")
    page.get_by_role("link", name="show only these").click()
    expect(page.locator("article.match")).to_have_count(2)
    text = page.locator("main").inner_text()
    assert "Visit New 1" in text and "Visit Dropped 2" in text and "Visit Quiet 3" not in text
    assert "BACK: PRICE DROPPED" in text        # dismissed before its price fell: it is back among the open ones
    page.reload()                                # within 30 minutes it is the same visit: same baseline
    page.wait_for_selector("#since-strip")
    expect(page.locator("#since-strip")).to_contain_text("1 new")
    other = open_as(*cloudstack.DEMO_MEMBER)     # nothing of this is Ana's
    other.wait_for_selector("article.match")
    assert other.locator("#since-strip").count() == 0 and "Visit" not in other.locator("main").inner_text()


def test_the_run_now_card_says_who_asked_and_when_the_next_run_can_be_asked_for(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    # keep the demo's old run (finished 1 h ago; its requested_at is just the time the demo was built)
    recent = "delete from run_requests where coalesce(finished_at, requested_at) > now() - interval '30 minutes'"
    _clock_sql(cloud, recent)
    page.goto(cloud.url + "/#/sites")
    page.wait_for_selector("section.run-now")
    assert "limited to admins" in page.locator("section.run-now").inner_text()
    page.locator("#main").get_by_role("button", name="Run now").click()
    expect(page.locator("section.run-now")).to_contain_text("(asked by you)")
    _clock_sql(cloud, "update run_requests set status = 'done', finished_at = now(), result = 'ok' where status = 'pending'")
    page.reload()
    page.wait_for_selector("section.run-now")
    expect(page.locator("#next-run")).to_contain_text("The next run can be asked for at")
    assert page.locator("#main").get_by_role("button", name="Run now").is_disabled()


def test_the_run_now_card_names_the_poll_task_when_the_laptop_syncs_but_never_checks_in(page, cloud):
    """Issue #362: the owner's laptop pushed a minute ago but its poll task had been silent for 47 days."""
    poll = "select value from sync_meta where key = 'last_poll_at'"
    was = cloud.psql(poll)
    stamp = "to_char(now() at time zone 'utc' - interval '47 days', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')"
    cloud.psql(f"update sync_meta set value = {stamp} where key = 'last_poll_at';"
               f"update sync_meta set value = to_char(now() at time zone 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') "
               "where key = 'last_push_at'")
    try:
        _sign_in(page)
        page.wait_for_selector("article.match")
        page.goto(cloud.url + "/#/sites")
        card = page.locator("section.run-now")
        expect(card.locator(".banner.warn")).to_contain_text("“PropertyWatcher poll” scheduled task")
        expect(card).to_contain_text("the next scheduled run takes over the request")
    finally:
        cloud.psql(f"update sync_meta set value = '{was}' where key = 'last_poll_at'")


def test_the_account_page_saves_the_digest_choice_and_keeps_other_preferences(page, cloud):
    owner = cloudstack.user_id_for(cloudstack.DEMO_VIEWER[0])
    cloud.psql(f"delete from user_state where user_id = '{owner}'; "
               f"insert into user_state (user_id, last_visit_at, prefs) values ('{owner}', now(), '{{\"lang\": \"es\"}}');")
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/account")
    page.wait_for_selector("#pref-digest")
    assert not page.locator("#pref-digest").is_checked()               # off by default
    assert page.locator("#pref-drops").is_checked()                    # drops included by default
    page.locator("#pref-digest").check()
    page.locator("#pref-drops").uncheck()
    page.get_by_role("button", name="Save").click()
    expect(page.locator("#account-status")).to_contain_text("one e-mail per run")
    prefs = cloud.psql(f"select prefs::text from user_state where user_id = '{owner}'")
    assert '"digest": true' in prefs and '"digest_drops": false' in prefs and '"lang": "es"' in prefs
    page.reload()
    page.wait_for_selector("#pref-digest")
    assert page.locator("#pref-digest").is_checked() and not page.locator("#pref-drops").is_checked()
    assert "Signed in as" in page.locator("main").inner_text()


def test_the_matches_tab_shows_how_many_new_matches_there_are_since_the_previous_visit(page, cloud):
    owner = cloudstack.user_id_for(cloudstack.DEMO_VIEWER[0])
    _clock_sql(cloud,
        "insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, status, first_seen) "
        "values (9101, (select min(id) from sites), 'badge1', 'Villa Urquiza', 'Departamento', 'Badge Street 1', 'active', "
        "now() - interval '10 minutes');"
        f"insert into user_matches (user_id, listing_id, searches) values ('{owner}', 9101, '{{vu}}');"
        # the previous visit was an hour ago and the last one just now: the same visit, so the baseline stays
        f"delete from user_state where user_id = '{owner}'; "
        f"insert into user_state (user_id, last_visit_at, previous_visit_at) values ('{owner}', now(), now() - interval '1 hour');")
    _sign_in(page)
    page.wait_for_selector("article.match")
    badge = page.locator("#nav-new")
    expect(badge).to_have_text("1")
    assert "1 new since your last visit" in badge.get_attribute("title")
    page.goto(cloud.url + "/#/account")
    page.wait_for_selector("#pref-digest")
    expect(page.locator("#nav-new")).to_have_text("1")                      # on every page, not just Matches


def _fresh_spanish_page(new_context, cloud, email, password):
    """A browser that has never chosen a language: the viewer starts in Spanish."""
    ctx, pg = new_context()
    pg.goto(cloud.url + "/")
    _sign_in(pg, email, password)
    return ctx, pg


def test_the_viewer_is_translated_across_sections_in_spanish(new_context, cloud):
    ctx, pg = _fresh_spanish_page(new_context, cloud, *cloudstack.DEMO_VIEWER)
    pg.wait_for_selector("article.match")
    expect(pg.locator("header.topbar a[data-nav=matches]")).to_contain_text("Coincidencias")
    pg.locator("#menu-btn").click()
    expect(pg.locator("#menu-btn")).to_have_text("Menú")
    expect(pg.locator("header.topbar").get_by_role("menuitem", name="Volver a Zalonline")).to_have_count(1)
    expect(pg.get_by_role("menuitem", name="Cerrar sesión")).to_be_visible()
    pg.keyboard.press("Escape")
    expect(pg.locator("#lang-toggle")).to_have_text("English")
    expect(pg.locator("footer [data-i18n='footer.copy']")).to_contain_text("Visor privado")
    assert pg.locator("#app-version").count() == 1
    assert pg.locator("html").get_attribute("lang") == "es"
    assert "hace" in pg.locator("main").inner_text()
    for path, heading in (("/all", "Todas las publicaciones"), ("/searches", "Búsquedas"),
                          ("/sites", "Sitios"), ("/map", "Mapa"), ("/market", "Mercado"), ("/requests", "Proponer un sitio")):
        pg.goto(cloud.url + "/#" + path)
        expect(pg.locator("main h1")).to_have_text(heading)
    pg.goto(cloud.url + "/#/listing/2")
    expect(pg.locator("#listing-facts-title")).to_have_text("Datos de la publicación")
    expect(pg.locator(".listing-facts")).to_contain_text("Sin cochera")
    expect(pg.locator("main h2").filter(has_text="Historial de precios")).to_be_visible()
    _switch_language(pg)
    expect(pg.locator("#listing-facts-title")).to_have_text("Listing facts")
    expect(pg.locator(".listing-facts")).to_contain_text("No garage")
    expect(pg.locator("#lang-toggle")).to_have_text("Español")
    expect(pg.locator("main h2").filter(has_text="Price history")).to_be_visible()
    expect(pg.locator("details.cost .fold-answer")).to_have_text(re.compile(r"^USD [\d,]+ – USD [\d,]+$"))
    assert pg.locator("html").get_attribute("lang") == "en"


def test_a_newcomer_gets_the_welcome_in_spanish_then_creates_a_first_search_from_an_example(new_context, cloud):
    newcomer = cloudstack.user_id_for(cloudstack.DEMO_NEWCOMER[0])
    cloud.psql(f"delete from search_criteria where user_id = '{newcomer}'; delete from user_state where user_id = '{newcomer}'")
    ctx, pg = _fresh_spanish_page(new_context, cloud, *cloudstack.DEMO_NEWCOMER)
    expect(pg.locator("#welcome")).to_contain_text("Bienvenido a Property Watcher")     # Spanish by default
    assert "Coincidencias" in pg.locator("header.topbar").inner_text()                   # the whole viewer, not just the welcome
    _switch_language(pg)                                                  # ... and English on request
    expect(pg.locator("#welcome")).to_contain_text("Welcome to Property Watcher")
    _switch_language(pg)
    expect(pg.locator("#welcome")).to_contain_text("Bienvenido")
    pg.locator("#welcome-cta").click()
    pg.wait_for_selector("#first-search")
    pg.locator("[data-preset=nolocal]").click()                                         # one-click example
    assert pg.locator("#first-types").input_value() == "-Local, -Cochera, -Fondo de comercio"
    assert pg.locator("#first-name").input_value() == "Venta, sin locales ni cocheras"
    pg.locator("#first-price-max").fill("150.000")                                      # Argentine thousands
    pg.locator("#hood-filter").fill("villa")
    options = pg.locator(".hood-option:not([hidden])")
    assert options.count() >= 1
    options.first.locator("input").check()
    pg.locator("#first-save").click()
    pg.wait_for_selector("#first-done")
    expect(pg.locator("#first-done")).to_contain_text("Las coincidencias aparecen después de la próxima sincronización")
    row = cloud.psql(f"select enabled::text || '|' || price_max::int || '|' || cardinality(neighborhoods) || '|' || "
                     f"property_types::text || '|' || name from search_criteria where user_id = '{newcomer}'")
    assert row == "true|150000|1|{-Local,-Cochera,\"-Fondo de comercio\"}|Venta, sin locales ni cocheras"
    pg.get_by_role("link", name="Ver mis coincidencias").click()
    pg.wait_for_selector("h1")
    assert pg.locator("#welcome").count() == 0                                          # now they have a search


def test_the_first_search_form_explains_what_is_wrong_in_the_chosen_language(new_context, cloud):
    ctx, pg = _fresh_spanish_page(new_context, cloud, *cloudstack.DEMO_NEWCOMER)
    pg.goto(cloud.url + "/#/start")
    pg.wait_for_selector("#first-search")
    pg.locator("#first-price-min").fill("abc")
    pg.locator("#first-save").click()
    expect(pg.get_by_role("alert")).to_contain_text("Precio mínimo tiene que ser un número.")
    pg.locator("#first-price-min").fill("200000")
    pg.locator("#first-price-max").fill("100000")
    pg.locator("#first-save").click()
    expect(pg.get_by_role("alert")).to_contain_text("El precio máximo no puede ser menor que el mínimo.")
    assert cloud.psql(f"select count(*) from search_criteria where user_id = '{cloudstack.user_id_for(cloudstack.DEMO_NEWCOMER[0])}'") == "0"
    _switch_language(pg)                                                  # the form is drawn again, in English
    expect(pg.get_by_text("Minimum price", exact=True)).to_be_visible()                 # wait for async route redraw
    pg.locator("#first-price-min").fill("abc")
    pg.locator("#first-save").click()
    expect(pg.get_by_role("alert")).to_contain_text("Minimum price must be a number.")
    assert cloud.psql(f"select count(*) from search_criteria where user_id = '{cloudstack.user_id_for(cloudstack.DEMO_NEWCOMER[0])}'") == "0"


def test_empty_pages_point_a_person_with_no_searches_to_the_first_one_and_others_do_not_see_it(new_context, cloud, open_as):
    ctx, pg = _fresh_spanish_page(new_context, cloud, *cloudstack.DEMO_NEWCOMER)
    pg.goto(cloud.url + "/#/searches")
    expect(pg.locator("#welcome")).to_contain_text("Bienvenido")
    pg.goto(cloud.url + "/#/all")
    expect(pg.locator("#no-search-banner")).to_contain_text("Todavía no tenés búsquedas")
    pg.goto(cloud.url + "/#/welcome")                                                   # the same text as a help page
    expect(pg.locator("#welcome")).to_be_visible()
    ana = open_as(*cloudstack.DEMO_MEMBER)                                                  # has a search
    ana.wait_for_selector("article.match")
    ana.goto(cloud.url + "/#/all")
    ana.wait_for_selector("#all-table")
    assert ana.locator("#no-search-banner").count() == 0 and ana.locator("#welcome").count() == 0


def test_the_language_chosen_on_the_account_page_is_remembered_and_mirrored_in_the_preferences(new_context, cloud):
    newcomer = cloudstack.user_id_for(cloudstack.DEMO_NEWCOMER[0])
    cloud.psql(f"delete from user_state where user_id = '{newcomer}'")
    ctx, pg = _fresh_spanish_page(new_context, cloud, *cloudstack.DEMO_NEWCOMER)
    pg.goto(cloud.url + "/#/account")
    expect(pg.locator("h1")).to_have_text("Cuenta")
    pg.locator("#pref-lang").select_option("en")
    expect(pg.locator("h1")).to_have_text("Account")
    assert cloud.psql(f"select prefs->>'lang' from user_state where user_id = '{newcomer}'") == "en"
    pg.reload()
    expect(pg.locator("h1")).to_have_text("Account")                                    # kept in this browser


def test_sign_out(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.locator("#menu-btn").click()
    page.get_by_role("menuitem", name="Sign out").click()
    page.wait_for_selector("#email")


def test_security_headers_served(cloud):
    import urllib.request
    with urllib.request.urlopen(cloud.url + "/") as resp:
        csp = resp.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "img-src 'self' data: https://tile.openstreetmap.org;" in csp      # the map's tiles, and only those


def test_text_assets_are_gzipped_for_browsers_that_accept_it_like_vercel(cloud):
    # Issue #392: the Lighthouse budget must measure the compressed bytes production serves.
    import gzip
    import urllib.request

    raw = (cloudstack.WEB_DIR / "styles.css").read_bytes()
    req = urllib.request.Request(cloud.url + "/styles.css", headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req) as resp:
        assert resp.headers["Content-Encoding"] == "gzip" and resp.headers["Vary"] == "Accept-Encoding"
        assert resp.headers["Content-Security-Policy"]                       # still the production headers
        body = resp.read()
    assert gzip.decompress(body) == raw and len(body) < len(raw) / 2
    with urllib.request.urlopen(cloud.url + "/styles.css") as resp:          # no Accept-Encoding: as is
        assert resp.headers["Content-Encoding"] is None and resp.read() == raw


def test_no_csp_violations(new_context, cloud):
    ctx, pg = new_context()
    violations = []
    pg.on("console", lambda m: "Content Security Policy" in m.text and violations.append(m.text))
    pg.goto(cloud.url + "/")
    _sign_in(pg)
    pg.wait_for_selector("article.match")
    pg.goto(cloud.url + "/#/listing/2")
    pg.wait_for_selector(".listing-facts")
    _fold(pg, "prices")
    pg.wait_for_selector(".price-chart svg")
    assert not violations


def test_approve_a_site_that_needs_review(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/requests")
    row = page.locator("tr", has_text="propiedades-norte")
    row.get_by_role("button", name="✓ Approve").click()
    expect(row.locator(".request-decision")).to_contain_text("applied on the laptop's next run")
    assert cloud.psql("select decision from site_requests where url like '%propiedades-norte%'") == "approve"
    row.get_by_role("button", name="Undo").click()
    expect(row.get_by_role("button", name="✓ Approve")).to_be_visible()


def test_roster_candidate_is_reviewable_on_the_web(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/requests")
    row = page.locator("tr", has_text="inmobiliaria-ejemplo")
    expect(row).to_contain_text("Found by the laptop's agency sweep")
    expect(row).to_contain_text("only 3 listings enumerated")
    expect(row.get_by_role("button", name="✕ Reject")).to_be_visible()


def test_apply_a_repair_proposal_for_a_paused_site(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/sites")
    banner = page.locator("#paused-sites .paused-item", has_text="Elite")
    expect(banner).to_contain_text("finds 23 listings (23 with a price), including 22 of the 24 already stored")
    banner.get_by_role("button", name="Apply and resume").click()
    expect(banner).to_contain_text("carried out on the laptop's next run")
    assert cloud.psql("select decision from config_proposals") == "apply"
    banner.get_by_role("button", name="Undo").click()
    expect(banner.get_by_role("button", name="Apply and resume")).to_be_visible()


# -- the search criteria (Issue #110) ---------------------------------------------------------------

def test_searches_page_shows_the_laptops_searches(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.get_by_role("link", name="Searches").click()
    page.wait_for_selector("details.search")
    assert page.locator("h1").inner_text() == "Searches"
    assert page.locator("details.search").count() >= 3
    assert page.locator("details.search[open]").count() == 0          # one line per search; the form on request
    expect(page.locator("details.search", has_text="Villa Urquiza — venta").locator(".fold-answer")).to_have_text(
        "on Sale · USD 45,000–80,000 · from 35 m² · Villa Urquiza")
    card = _open_search(page, "2+ rooms up to USD 75k")
    assert card.locator("[name=price_max]").input_value() == "75000"
    assert card.locator("[name=neighborhoods]").input_value() == "Villa Urquiza, Coghlan"
    assert card.locator("[name=enabled]").is_checked()
    assert "null" not in page.locator("main").inner_text()


def test_edit_a_search_and_save_it_to_the_cloud(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/searches")
    card = _open_search(page, "Rentals in Belgrano")
    card.locator("[name=price_max]").fill("900000")
    card.locator("[name=rooms_min]").fill("2")
    card.locator("[name=neighborhoods]").fill("Belgrano, Núñez")
    card.get_by_role("button", name="Save").click()
    page.wait_for_selector("text=Saved.")
    row = cloud.psql("select price_max, rooms_min, neighborhoods from search_criteria "
                     "where name = 'Rentals in Belgrano'")
    assert row == "900000|2|{Belgrano,Núñez}"
    assert cloud.psql("select updated_at > now() - interval '1 minute' from search_criteria "
                      "where name = 'Rentals in Belgrano'") == "t"


def test_search_form_rejects_max_below_min_without_saving(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/searches")
    card = _open_search(page, "2+ rooms up to USD 75k")
    card.locator("[name=price_min]").fill("90000")
    card.get_by_role("button", name="Save").click()
    expect(card.locator("[role=alert]")).to_contain_text("The max must be at least the min for price")
    assert cloud.psql("select price_min is null from search_criteria "
                      "where name = '2+ rooms up to USD 75k'") == "t"


def test_add_a_search_creates_a_web_row_with_a_negative_id(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/searches")
    page.wait_for_selector("details.search")             # the rows render after the fetch
    before = page.locator("details.search").count()
    page.get_by_role("button", name="Add a search").click()
    expect(page.locator("details.search")).to_have_count(before + 1)
    expect(page.locator("details.search[open]")).to_contain_text("New search")     # ready to fill in
    assert cloud.psql("select count(*) from search_criteria where id < 0 and name = 'New search' "
                      "and not enabled") == "1"


def test_delete_a_search_is_a_soft_delete(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/searches")
    page.wait_for_selector("details.search")
    # Self-contained (#221): create the search it deletes instead of relying on an earlier test.
    page.get_by_role("button", name="Add a search").click()
    expect(page.locator("details.search[open]", has_text="New search")).to_have_count(1)
    page.once("dialog", lambda d: d.accept())
    page.locator("details.search[open]", has_text="New search").get_by_role("button", name="Delete").click()
    page.wait_for_selector("text=Deleted.")
    assert cloud.psql("select deleted from search_criteria where name = 'New search'") == "t"


# -- "Run now" (Issue #125) --------------------------------------------------------------------------

def test_all_listings_page_and_the_no_neighborhood_filter(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/all")
    page.wait_for_selector("#all-table tbody tr")
    assert page.locator("h1").inner_text() == "All listings"
    assert page.locator("#all-table tbody tr").count() == 11         # all demo listings, matching or not
    page.select_option("select >> nth=0", value="__none__")
    expect(page.locator("#all-table tbody tr")).to_have_count(1)
    expect(page.locator("#all-table tbody tr")).to_contain_text("Cabildo al 3200")
    expect(page.locator("#all-table tbody tr")).to_contain_text("none")
    assert "null" not in page.locator("main").inner_text()


def test_sites_page_shows_the_laptop_and_the_last_run(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/sites")
    card = page.locator("section.run-now")
    expect(card).to_contain_text("Laptop last checked in")
    expect(card).to_contain_text("Last run finished")
    expect(card).to_contain_text("Hakim: 40 listings checked, 2 new, 1 price change")
    expect(card.get_by_role("button", name="Run now")).to_be_enabled()


def test_run_now_leaves_a_request_the_laptop_can_finish(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/sites")
    page.locator("#main").get_by_role("button", name="Run now").click()
    card = page.locator("section.run-now")
    expect(card).to_contain_text("Waiting for the laptop to pick it up")
    expect(card.get_by_role("button", name="Run requested")).to_be_disabled()
    assert _clock_sql(cloud, "select count(*) from run_requests where status = 'pending'") == "1"
    # the laptop's poller picks it up and finishes
    _clock_sql(cloud, "update run_requests set status = 'running', started_at = now() where status = 'pending'")
    page.reload()
    expect(page.locator("section.run-now")).to_contain_text("Running on the laptop")
    expect(page.locator("section.run-now")).to_contain_text("The laptop is working on it.")
    _clock_sql(cloud, "update run_requests set status = 'done', finished_at = now(), "
               "result = 'Hakim: 42 listings checked, 2 new, 0 price changes' where status = 'running'")
    page.reload()
    expect(page.locator("section.run-now")).to_contain_text(re.compile(r"Last run finished .*\(asked by you\): Hakim: 42 listings checked"))
    expect(page.locator("#main").get_by_role("button", name="Run now")).to_be_disabled()      # runs cannot follow each other within 5 min
    _clock_sql(cloud, "update run_requests set requested_at = now() - interval '1 hour', finished_at = now() - interval '1 hour' "
               "where result like 'Hakim: 42 listings%'")
    page.reload()
    expect(page.locator("#main").get_by_role("button", name="Run now")).to_be_enabled()


def test_a_failed_run_is_shown_and_a_pending_one_can_be_cancelled(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    _clock_sql(cloud, "insert into run_requests (status, result, requested_at, finished_at) values "
               "('error', 'The laptop stopped before this run finished.', now() - interval '11 minutes', "
               "now() - interval '10 minutes')")
    page.goto(cloud.url + "/#/sites")
    page.reload()
    expect(page.locator("section.run-now")).to_contain_text("Last run failed")
    expect(page.locator("section.run-now")).to_contain_text("The laptop stopped")
    page.locator("#main").get_by_role("button", name="Run now").click()
    page.get_by_role("button", name="Cancel").click()
    # The click starts an async DELETE; wait for the completed render before querying the database.
    expect(page.locator("#next-run")).to_contain_text("The next run can be asked for at")
    assert _clock_sql(cloud, "select count(*) from run_requests where status = 'pending'") == "0"
    # A cancel doesn't reset the 5-minute gap (Issue #213).
    expect(page.locator("section.run-now").get_by_role("button", name="Run now")).to_be_disabled()


def test_the_run_now_button_comes_back_by_itself_when_the_gap_ends(page, cloud):
    """#213: cross the cooldown using virtual time, without a reload or real wait."""
    from datetime import timedelta

    page.clock.install(time=cloud.test_now)
    page.clock.pause_at(cloud.test_now + timedelta(seconds=1))
    anchor = cloud.test_now.isoformat()
    cloud.psql("insert into run_requests (status, result, requested_at, finished_at) values "
               f"('done', 'gap test', '{anchor}'::timestamptz - interval '6 minutes', "
               f"'{anchor}'::timestamptz - interval '4 minutes 57 seconds')")
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/sites")
    button = page.locator("section.run-now").get_by_role("button", name="Run now")
    expect(button).to_be_disabled()
    page.clock.fast_forward(5000)
    expect(button).to_be_enabled()


def test_the_new_matches_badge_is_never_carried_over_to_the_next_person(page, cloud):
    """Issue #210: sign out, and someone else signs in within the 30 s cache: they don't see the first count."""
    owner = cloudstack.user_id_for(cloudstack.DEMO_VIEWER[0])
    _clock_sql(cloud,
        "insert into listings (id, site_id, publication_id, neighborhood, property_type, address_block, status, first_seen) "
        "values (9102, (select min(id) from sites), 'badge2', 'Villa Urquiza', 'Departamento', 'Badge Street 2', 'active', "
        "now() - interval '10 minutes');"
        f"insert into user_matches (user_id, listing_id, searches) values ('{owner}', 9102, '{{vu}}');"
        f"delete from user_state where user_id = '{owner}'; "
        f"insert into user_state (user_id, last_visit_at, previous_visit_at) values ('{owner}', now(), now() - interval '1 hour');")
    _sign_in(page)
    page.wait_for_selector("article.match")
    expect(page.locator("#nav-new")).to_have_text("1")
    page.locator("#menu-btn").click()
    page.locator("#sign-out").click()
    page.wait_for_selector("#email")
    # Ana signs in within seconds (the old count is still cached) and lands on a page other than Matches,
    # which is the one that forces a fresh count.
    page.evaluate("history.replaceState(null, '', '#/account')")
    _sign_in(page, *cloudstack.DEMO_MEMBER)
    page.wait_for_selector("#pref-digest")
    expect(page.locator("[data-nav=matches]")).to_be_visible()
    expect(page.locator("#nav-new")).to_be_hidden()                  # not the owner's "1"


def test_a_member_deletes_her_data_from_the_account_page_and_the_owner_is_sent_to_the_laptop(open_as, cloud):
    """Issue #166: typed confirmation, then only her rows go; the owner's card explains where to delete."""
    ana = cloudstack.user_id_for(cloudstack.DEMO_MEMBER[0])
    tables = ("triage", "search_criteria", "user_state", "user_matches")
    owner_searches = cloud.psql(f"select count(*) from search_criteria where user_id <> '{ana}'")
    assert int(cloud.psql(f"select count(*) from search_criteria where user_id = '{ana}'")) >= 1
    page = open_as(*cloudstack.DEMO_MEMBER)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/account")
    card = page.locator("#delete-data")
    expect(card).to_contain_text("Delete my data")
    button = card.get_by_role("button", name="Delete my data")
    expect(button).to_be_disabled()
    page.get_by_label("Type DELETE to confirm").fill("delete")       # the exact word, nothing else
    expect(button).to_be_disabled()
    page.get_by_label("Type DELETE to confirm").fill("DELETE")
    button.click()
    expect(page.locator("#delete-status")).to_contain_text("Done: deleted")
    for t in tables:
        assert cloud.psql(f"select count(*) from {t} where user_id = '{ana}'") == "0", t
    assert cloud.psql(f"select count(*) from search_criteria where user_id <> '{ana}'") == owner_searches
    owner = open_as(cloudstack.DEMO_VIEWER[0], cloudstack.DEMO_VIEWER[1])
    owner.wait_for_selector("article.match")
    owner.goto(cloud.url + "/#/account")
    expect(owner.locator("#delete-data")).to_contain_text("delete them there, in the local app")
    assert owner.locator("#delete-data button").count() == 0


# -- #303: authenticated feedback, drafts and server-derived quota ---------------


def _menu_open(page, name):
    """Open the header menu (Feedback and Account live in it) and follow one of its items."""
    page.locator("#menu-btn").click()
    page.locator(f"#menu-list [data-nav={name}]").click()


def test_header_menu_keyboard_escape_returns_focus_and_marks_current_page(page, cloud):
    _sign_in(page)
    button, menu = page.locator("#menu-btn"), page.locator("#menu-list")
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(button).to_be_visible()
    expect(menu).to_be_hidden()
    expect(page.locator("header.topbar nav [data-nav=feedback]")).to_have_count(0)
    # "Run now" is revealed once the role is known; opening the menu before that focuses the item then first.
    expect(page.locator("#run-request")).not_to_have_attribute("hidden", "")
    button.focus()
    page.keyboard.press("ArrowDown")
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(menu.get_by_role("menuitem").first).to_be_focused()
    page.keyboard.press("End")
    expect(page.locator("#sign-out")).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()
    expect(button).to_have_attribute("aria-expanded", "false")
    button.click()
    page.locator("#menu-list [data-nav=account]").click()
    expect(menu).to_be_hidden()
    expect(page.locator("#menu-list [data-nav=account]")).to_have_attribute("aria-current", "page")
    expect(button).to_have_class(re.compile(r"\bactive\b"))
    button.click()
    page.locator("h1").first.click()  # a click elsewhere closes it too
    expect(menu).to_be_hidden()


def _feedback_open(page, cloud):
    cloud.psql("truncate public.feedback, pw_feedback.quota cascade;")
    _sign_in(page)
    _menu_open(page, "feedback")
    expect(page.locator("#feedback-form-title")).to_be_visible()
    expect(page.locator(".feedback-quota")).to_have_text("0 of 10 messages sent today")


def test_feedback_browser_send_safe_text_own_history_and_locale(page, cloud):
    _feedback_open(page, cloud)
    message = "<script>window.stolen=true</script> Please improve sorting."
    page.locator("#feedback-message").fill(message)
    page.get_by_role("button", name="Send feedback", exact=True).click()
    expect(page.locator(".feedback-status")).to_contain_text("Message received.")
    expect(page.locator(".feedback-quota")).to_have_text("1 of 10 messages sent today")
    expect(page.locator(".feedback-message")).to_have_text(message)
    expect(page.locator("#feedback-message")).to_have_value("")
    assert page.evaluate("window.stolen") is None
    _switch_language(page)
    expect(page.locator("#feedback-form-title")).to_have_text("Compartir una idea o un problema")
    expect(page.locator(".feedback-item-header .badge")).to_have_text("Nuevo")


def test_feedback_browser_lost_response_retry_same_key_and_preserved_draft(page, cloud):
    _feedback_open(page, cloud)
    bodies = []

    def lose_response(route):
        bodies.append(route.request.post_data_json)
        route.fetch()  # Server commits the message, but the browser loses the response.
        route.abort()

    page.route("**/rest/v1/rpc/submit_feedback", lose_response)
    page.locator("#feedback-message").fill("Keep this draft after an uncertain delivery")
    page.get_by_role("button", name="Send feedback", exact=True).click()
    expect(page.locator("[role=alert]")).to_contain_text("Your text is kept")
    expect(page.locator("#feedback-message")).to_have_value("Keep this draft after an uncertain delivery")
    page.unroute("**/rest/v1/rpc/submit_feedback", lose_response)

    def capture(route):
        bodies.append(route.request.post_data_json)
        route.continue_()

    page.route("**/rest/v1/rpc/submit_feedback", capture)
    page.get_by_role("button", name="Send feedback", exact=True).click()
    expect(page.locator(".feedback-status")).to_contain_text("Message received.")
    assert bodies[0]["p_submission_key"] == bodies[1]["p_submission_key"]
    expect(page.locator(".feedback-item")).to_have_count(1)
    expect(page.locator(".feedback-quota")).to_have_text("1 of 10 messages sent today")


def test_feedback_browser_quota_race_preserves_text_and_load_failure_retry(page, cloud):
    _feedback_open(page, cloud)
    uid = cloudstack._uuid_for(EMAIL)
    cloud.psql(
        f"insert into pw_feedback.quota values ('{uid}',"
        "(now() at time zone 'America/Argentina/Buenos_Aires')::date,10);"
    )
    page.locator("#feedback-message").fill("Send tomorrow")
    page.get_by_role("button", name="Send feedback", exact=True).click()
    expect(page.locator("[role=alert]")).to_contain_text("daily limit")
    expect(page.locator("#feedback-message")).to_have_value("Send tomorrow")
    expect(page.get_by_role("button", name="Send feedback", exact=True)).to_be_disabled()
    assert page.locator(".feedback-item").count() == 0
    page.route("**/rest/v1/rpc/feedback_quota", lambda route: route.abort())
    _menu_open(page, "account")
    _menu_open(page, "feedback")
    expect(page.locator("[role=alert]")).to_contain_text("could not load")
    expect(page.locator("#feedback-message")).to_have_value("Send tomorrow")
    page.unroute("**/rest/v1/rpc/feedback_quota")
    page.get_by_role("button", name="Retry", exact=True).click()
    expect(page.locator(".feedback-quota")).to_have_text("You have sent all 10 messages today")


def test_feedback_browser_member_cannot_see_owner_messages_or_draft(open_as, cloud):
    owner = open_as(EMAIL, PASSWORD)
    _menu_open(owner, "feedback")
    expect(owner.locator(".feedback-item")).to_have_count(6)
    owner.locator("#feedback-message").fill("Private unsent owner draft")
    member = open_as(*cloudstack.DEMO_MEMBER)
    _menu_open(member, "feedback")
    expect(member.locator(".feedback-item")).to_have_count(0)
    expect(member.locator("#feedback-message")).to_have_value("")
    expect(member.locator(".feedback-quota")).to_have_text("0 of 10 messages sent today")
    assert "Private unsent owner draft" not in member.locator("main").inner_text()


def test_feedback_session_expiry_returns_to_login_without_private_draft(page, cloud):
    _feedback_open(page, cloud)
    page.locator("#feedback-message").fill("Private draft before session expiry")
    page.route(
        "**/rest/v1/rpc/submit_feedback",
        lambda route: route.fulfill(status=401, content_type="application/json", body='{"message":"JWT expired"}'),
    )
    page.get_by_role("button", name="Send feedback", exact=True).click()
    expect(page.locator("#email")).to_be_visible()
    assert "Private draft before session expiry" not in page.locator("main").inner_text()
    page.unroute("**/rest/v1/rpc/submit_feedback")
    _sign_in(page)
    expect(page.locator("#feedback-message")).to_have_value("")


def test_feedback_allowance_resets_after_session_refresh(page, cloud):
    import json
    from datetime import timedelta

    page.clock.install(time=cloud.test_now)
    page.clock.pause_at(cloud.test_now + timedelta(seconds=1))
    uid = cloudstack._uuid_for(EMAIL)
    cloud.psql(f"update pw_feedback.quota set used=10 where user_id='{uid}';")
    calls = 0

    def quota_response(route):
        nonlocal calls
        calls += 1
        response = route.fetch(headers=route.request.all_headers())
        body = response.json()
        if calls == 1:
            # Bring tomorrow's server-advertised reset forward for this test;
            # the browser still reads all usage values from the real RPC.
            body["reset_at"] = (cloud.test_now + timedelta(seconds=10)).isoformat()
        route.fulfill(response=response, body=json.dumps(body))

    page.route("**/rest/v1/rpc/feedback_quota", quota_response)
    _sign_in(page)
    _menu_open(page, "feedback")
    expect(page.locator(".feedback-quota")).to_have_text("You have sent all 10 messages today")
    # Exercise a real auth refresh before the scheduled allowance reset.
    page.evaluate("""async () => {
      const originalNow = Date.now;
      Date.now = () => originalNow() + 3700000;
      try {
        const { rest } = await import('/api.js');
        await rest('/rpc/feedback_quota', { method: 'POST', body: {} });
      } finally { Date.now = originalNow; }
    }""")
    cloud.psql(f"update pw_feedback.quota set day=day-1 where user_id='{uid}';")
    page.clock.fast_forward(11000)
    expect(page.locator(".feedback-quota")).to_have_text("0 of 10 messages sent today")
    page.locator("#feedback-message").fill("A new day has a new allowance")
    expect(page.get_by_role("button", name="Send feedback", exact=True)).to_be_enabled()


def test_sign_out_does_not_queue_a_second_navigation(page):
    """#271: a pending logout hashchange must not replace the next person's login form."""
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.evaluate("""() => {
      window.logoutNavigations = [];
      addEventListener('hashchange', () => window.logoutNavigations.push(location.hash));
      document.querySelector('#sign-out').click();
    }""")
    page.wait_for_selector("#email")
    # A MessageChannel task drains the queued hashchange without an arbitrary sleep.
    page.evaluate("""() => new Promise(resolve => {
      const channel = new MessageChannel();
      channel.port1.onmessage = () => { channel.port1.close(); channel.port2.close(); resolve(); };
      channel.port2.postMessage(null);
    })""")
    assert page.evaluate("window.logoutNavigations") == []
    page.evaluate("history.replaceState(null, '', '#/account')")
    _sign_in(page, *cloudstack.DEMO_MEMBER)
    expect(page.locator("#pref-digest")).to_be_visible()


def test_old_unauthorized_response_cannot_sign_out_the_next_person(page, cloud):
    """#271: delay a request owned by the old session until the new account is rendered."""
    pending = []
    page.route("**/rest/v1/search_criteria?*", lambda route: pending.append(route))
    page.evaluate("history.replaceState(null, '', '#/searches')")
    with page.expect_request("**/rest/v1/search_criteria?*"):
        _sign_in(page)
    expect(page.locator(".topbar")).to_be_visible()
    page.locator("#menu-btn").click()
    page.locator("#sign-out").click()
    page.wait_for_selector("#email")
    page.evaluate("history.replaceState(null, '', '#/account')")
    _sign_in(page, *cloudstack.DEMO_MEMBER)
    expect(page.locator("#pref-digest")).to_be_visible()
    assert pending  # the original request remains held while the next person signs in
    for request in pending:
        request.fulfill(status=401, content_type="application/json", body='{"message":"old token expired"}')
    # A round trip to the server forces the stale response through the JS promise queue.
    page.evaluate("() => fetch('/config.js').then(r => r.text())")
    expect(page.locator("#pref-digest")).to_be_visible()
    page.reload()
    expect(page.locator("#pref-digest")).to_be_visible()


# ---- Undo toast, list scroll restoration, keyboard shortcuts, dialog and card a11y (DOM level) ----

def _dismissed_flag(cloud, address):
    return cloud.psql("select t.dismissed_at is not null from triage t join listings l on l.id = t.listing_id "
                      f"where l.address_block = '{address}'")


def test_dismiss_shows_an_undo_toast_and_undo_puts_the_listing_back(page, cloud):
    _sign_in(page)
    card = page.locator("article.match", has_text="Olazábal al 4900")
    card.get_by_role("button", name="✕ Dismiss").click()
    toast = page.locator(".toast")
    expect(toast).to_be_visible()
    expect(toast).to_contain_text("Dismissed")
    expect(page.locator("article.match", has_text="Olazábal al 4900")).to_have_count(0)
    assert _dismissed_flag(cloud, "Olazábal al 4900") == "t"
    toast.get_by_role("button", name="Undo").click()
    expect(toast).to_be_hidden()
    expect(page.locator("article.match", has_text="Olazábal al 4900")).to_have_count(1)
    expect(page.locator("article.match")).to_have_count(7)
    assert _dismissed_flag(cloud, "Olazábal al 4900") == "f"


def test_the_undo_toast_is_announced_and_closes_by_itself_after_eight_seconds(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.clock.install(time=cloud.test_now)
    page.locator("article.match", has_text="Olazábal al 4900").get_by_role("button", name="✕ Dismiss").click()
    toast = page.locator(".toast")
    expect(toast).to_be_visible()
    assert toast.get_attribute("role") == "status"
    page.clock.run_for(7500)              # an action toast outlives the plain 3 s one
    expect(toast).to_be_visible()
    page.clock.run_for(1000)
    assert toast.evaluate("n => n.hidden")
    assert _dismissed_flag(cloud, "Olazábal al 4900") == "t"       # letting it lapse keeps the dismissal


def test_a_toast_without_an_action_closes_after_three_seconds(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.clock.install()
    page.evaluate("async () => { (await import('/ui.js')).toast('hello'); }")
    toast = page.locator(".toast")
    expect(toast).to_be_visible()
    page.clock.run_for(2500)
    expect(toast).to_be_visible()
    page.clock.run_for(1000)
    assert toast.evaluate("n => n.hidden")        # checked at once: the fake clock also keeps ticking in real time


def test_the_listing_back_link_returns_to_the_same_list_and_scroll(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.set_viewport_size({"width": 800, "height": 700})
    page.select_option("select[aria-label=Sort]", "address")
    page.wait_for_function("location.hash.includes('sort=address')")
    page.wait_for_selector("article.match")
    assert page.evaluate("document.documentElement.scrollHeight - innerHeight") > 300
    page.evaluate("window.scrollTo(0, 300)")
    page.wait_for_function("window.scrollY === 300")
    visible = page.evaluate("""() => [...document.querySelectorAll('article.match .match-title a')]
        .findIndex(a => { const r = a.getBoundingClientRect(); return r.top > document.querySelector('.topbar').offsetHeight && r.bottom < innerHeight - 20; })""")
    assert visible >= 0
    page.locator("article.match .match-title a").nth(visible).click()    # in view: Playwright does not scroll
    page.wait_for_function("location.hash.startsWith('#/listing/')")
    page.wait_for_selector("a:has-text('← Matches')")
    assert page.evaluate("window.scrollY") == 0              # a new page starts at the top
    back = page.locator("a", has_text="← Matches").first
    assert "sort=address" in back.get_attribute("href")
    back.click()
    page.wait_for_selector("article.match")
    page.wait_for_function("window.scrollY === 300")
    assert "sort=address" in page.evaluate("location.hash")


def test_g_then_a_letter_jumps_and_question_mark_opens_the_dialog(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    for key, route in (("a", "#/all"), ("k", "#/market"), ("s", "#/searches"), ("c", "#/account"), ("m", "#/")):
        page.keyboard.press("g")
        page.keyboard.press(key)
        page.wait_for_function("(r) => (location.hash || '#/') === r", arg=route)
    page.keyboard.press("?")
    expect(page.locator("dialog.shortcuts-dialog[open]")).to_have_count(1)
    assert page.locator("dialog.shortcuts-dialog dt kbd").count() == 7          # "?" plus six jumps


def test_shortcuts_are_ignored_while_typing_or_with_a_modifier_or_after_the_g_timeout(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/searches")
    page.wait_for_selector("main h1")
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<input id=probe><textarea id=probe2></textarea>')")
    for sel in ("#probe", "#probe2"):
        page.focus(sel)
        page.keyboard.type("?ga")
    assert page.evaluate("location.hash") == "#/searches"
    expect(page.locator("dialog")).to_have_count(0)
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("Control+g")
    page.keyboard.press("a")
    assert page.evaluate("location.hash") == "#/searches"
    page.clock.install()
    page.keyboard.press("g")
    page.clock.run_for(2000)                    # "g" expires after 1.5 s
    page.keyboard.press("a")
    assert page.evaluate("location.hash") == "#/searches"


def test_shortcuts_do_nothing_when_signed_out(page):
    page.keyboard.press("?")
    page.keyboard.press("g")
    page.keyboard.press("a")
    expect(page.locator("dialog")).to_have_count(0)
    assert page.evaluate("location.hash || '#/'") == "#/"


def test_the_shortcuts_dialog_is_modal_labelled_traps_focus_closes_on_escape_and_returns_focus(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    opener = page.locator("article.match .match-title a").first
    opener.focus()
    page.keyboard.press("?")
    dialog = page.locator("dialog.shortcuts-dialog")
    expect(dialog).to_be_visible()
    info = dialog.evaluate("""d => ({
        modal: d.matches(':modal'),
        label: document.getElementById(d.getAttribute('aria-labelledby')).textContent,
        focusInside: d.contains(document.activeElement)})""")
    assert info == {"modal": True, "label": "Keyboard shortcuts", "focusInside": True}
    for _ in range(4):               # the page behind is inert: Tab stays in the dialog or leaves to the browser UI
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement === document.body || "
                             "document.querySelector('dialog').contains(document.activeElement)")
    page.keyboard.press("Escape")
    expect(page.locator("dialog")).to_have_count(0)
    assert page.evaluate("document.activeElement.getAttribute('href')") == opener.get_attribute("href")
    page.keyboard.press("?")                                      # and Close works the same way
    page.get_by_role("button", name="Close").click()
    expect(page.locator("dialog")).to_have_count(0)


def test_the_dialog_is_exposed_as_a_named_dialog_to_assistive_technology(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.keyboard.press("?")
    expect(page.get_by_role("dialog", name="Keyboard shortcuts")).to_be_visible()
    page.keyboard.press("Escape")


def test_the_listing_card_has_one_link_one_name_and_opens_from_the_keyboard_and_the_whole_card(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    card = page.locator("article.match", has_text="Estomba al 2600")
    expect(card.locator("a[href^='#/listing/']")).to_have_count(1)            # no second link to the same page
    assert card.get_attribute("role") is None and card.get_attribute("tabindex") is None
    assert card.locator("[role=button], a a, button a, a button").count() == 0   # no nested interactive pairs
    link = card.locator(".match-title a")
    assert "Estomba al 2600" in link.inner_text()
    link.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("location.hash.startsWith('#/listing/')")
    page.go_back()
    page.wait_for_selector("article.match")
    card.locator(".match-price").click()                                       # a click on plain card text opens it too
    page.wait_for_function("location.hash.startsWith('#/listing/')")


def test_clicking_a_card_control_does_not_also_open_the_listing(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.locator("article.match", has_text="Estomba al 2600").locator("input[type=checkbox]").check()
    page.wait_for_function("document.querySelector('article.match.seen') !== null")
    assert page.evaluate("location.hash || '#/'") == "#/"


def test_the_shortcuts_help_is_in_the_menu_and_opens_the_dialog_and_gets_focus_back(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.locator("#menu-btn").click()
    page.locator("#open-shortcuts").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("dialog", name="Keyboard shortcuts")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("dialog")).to_have_count(0)
    assert page.evaluate("document.activeElement.id") == "menu-btn"          # where the entry lives


def test_the_shortcuts_button_is_not_offered_signed_out(page):
    expect(page.locator("#email")).to_be_visible()
    expect(page.locator("#open-shortcuts")).to_be_hidden()


def test_each_card_button_names_its_listing_and_seen_cards_keep_full_contrast(page):
    _sign_in(page)
    page.wait_for_selector("article.match")
    card = page.locator("article.match", has_text="Estomba al 2600")
    name = card.locator("button.btn-small").first.get_attribute("aria-label")
    assert name.startswith("✕ Dismiss: ") and "Estomba al 2600" in name
    card.locator("input[type=checkbox]").check()
    page.wait_for_function("document.querySelector('article.match.seen') !== null")
    # opacity on a card dims its text below WCAG AA (Lighthouse color-contrast), so seen cards must not use it
    assert page.locator("article.match.seen").first.evaluate("c => getComputedStyle(c).opacity") == "1"


# -- Issue #426: fewer sections, the detail on request ------------------------------------------------

def test_the_header_has_three_tabs_that_fit_a_small_phone_and_every_page_lights_one_entry(page, cloud):
    page.set_viewport_size({"width": 360, "height": 800})
    _sign_in(page)
    page.wait_for_selector("article.match")
    tabs = page.locator("header.topbar nav a")
    expect(tabs).to_have_count(3)
    for i in range(3):
        box = tabs.nth(i).bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 360 and box["height"] >= 44
    for path, nav in (("/", "matches"), ("/listing/2", "matches"), ("/all", "all"), ("/map", "all"), ("/market", "all"),
                      ("/searches", "searches"), ("/sites", "sites"), ("/requests", "sites"), ("/account", "account")):
        page.goto(cloud.url + "/#" + path)
        expect(page.locator("header.topbar [aria-current=page]")).to_have_attribute("data-nav", nav)
        assert page.evaluate("document.documentElement.scrollWidth") <= 360, path
    for path, name in (("/all", "List"), ("/map", "Map"), ("/market", "Market"), ("/sites", "Sites"), ("/requests", "Add a site")):
        page.goto(cloud.url + "/#" + path)
        expect(page.locator(".subnav [aria-current=page]")).to_have_text(name)


def test_run_now_is_a_menu_entry_for_admins_only(open_as, cloud):
    _clock_sql(cloud, "delete from run_requests where coalesce(finished_at, requested_at) > now() - interval '30 minutes'")
    owner = open_as(*cloudstack.DEMO_VIEWER)
    owner.wait_for_selector("article.match")
    owner.locator("#menu-btn").click()
    owner.get_by_role("menuitem", name="Run now").click()
    expect(owner.locator(".toast")).to_be_visible()
    assert cloud.psql("select count(*) from run_requests where status = 'pending'") == "1"
    ana = open_as(*cloudstack.DEMO_MEMBER)
    ana.wait_for_selector("article.match")
    ana.goto(cloud.url + "/#/sites")
    ana.wait_for_selector("#sites-table")
    ana.locator("#menu-btn").click()
    expect(ana.get_by_role("menuitem", name="Run now")).to_have_count(0)


def test_filters_that_are_on_are_counted_and_never_hidden_on_arrival(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    toggle, panel = page.locator("#filters-toggle"), page.locator("#filters-panel")
    expect(toggle).to_have_text("Filters")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(panel).to_be_hidden()
    page.goto(cloud.url + "/#/?deal=below&max_total=900000")
    page.reload()                                                       # as a bookmark would open it
    expect(toggle).to_have_text("Filters (2)")
    expect(panel).to_be_visible()
    toggle.click()                                                      # closed by hand: it stays closed, and counted
    expect(panel).to_be_hidden()
    page.select_option("select[aria-label=Sort]", "price")
    page.wait_for_function("location.hash.includes('sort=price')")
    expect(panel).to_be_hidden()
    expect(toggle).to_have_text("Filters (2)")


def test_listing_sections_are_closed_with_their_answer_and_the_open_ones_are_remembered(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/2")
    expect(page.locator(".folds > details")).to_have_count(5)
    expect(page.locator(".folds > details[open]")).to_have_count(0)
    expect(page.locator("details.cost .fold-answer")).to_have_text(re.compile(r"^USD 83,\d+ – USD 85,714$"))
    expect(page.locator("details.places .fold-answer")).to_contain_text("Subte Plaza Italia (D)")
    page.locator("details.cost > summary").focus()
    page.keyboard.press("Enter")
    expect(page.locator("details.cost")).to_have_attribute("open", "")
    page.goto(cloud.url + "/#/listing/3")                               # the next listing opens the same way
    expect(page.locator("h1")).not_to_contain_text("Monroe al 5100")
    expect(page.locator("details.cost")).to_have_attribute("open", "")
    expect(page.locator("details.places[open], details.prices[open]")).to_have_count(0)
    page.evaluate("localStorage.removeItem('pw-open-folds')")


def test_a_listing_with_a_note_shows_it_open(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/listing/1")
    expect(page.locator("details.notes")).to_have_attribute("open", "")
    expect(page.locator("#note")).to_have_value(re.compile("Visit Saturday"))


def test_explore_header_sort_and_combined_filters(page, cloud):
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/all")
    page.wait_for_selector("#all-table tbody tr")
    headers = page.locator("#all-table th button")
    assert headers.count() == 10
    for key in ("property", "site", "match", "price", "cost_m2", "m2", "rooms", "neighborhood", "newest", "address"):
        header = page.locator(f'#all-table button[data-sort="{key}"]')
        header.click()
        direction = "descending" if key in ("newest", "match", "m2") else "ascending"
        expect(page.locator("#all-table th[aria-sort]")).to_have_attribute("aria-sort", direction)
        expect(page.locator("#all-table th[aria-sort] button")).to_have_attribute("data-sort", key)
    page.locator('#all-table button[data-sort="address"]').click()
    expect(page.locator("#all-table th[aria-sort]")).to_have_attribute("aria-sort", "descending")
    page.locator("#all-filters-toggle").click()
    panel = page.locator("#all-filters-panel")
    panel.locator("[name=address]").fill("cabildo al 3200")
    panel.locator("[name=price_min]").fill("100")
    panel.locator("[name=price_max]").fill("10")
    panel.locator("button[type=submit]").click()
    assert "price_min" not in page.url
    panel.locator("[name=price_min]").fill("")
    panel.locator("[name=price_max]").fill("")
    panel.locator("button[type=submit]").click()
    expect(page.locator("#all-table tbody tr")).to_have_count(1)
    expect(page.locator("#all-table tbody tr")).to_contain_text("Cabildo al 3200")
    page.reload()
    expect(panel.locator("[name=address]")).to_have_value("cabildo al 3200")
    panel.locator("[name=rooms_min]").fill("500")
    panel.locator("button[type=submit]").click()
    expect(page.locator("#all-table")).to_have_count(0)
    panel.get_by_role("button", name="Clear filters").click()
    expect(page.locator("#all-table tbody tr")).to_have_count(11)
    expect(page.locator("#all-table th[aria-sort]")).to_have_attribute("aria-sort", "descending")


def test_explore_mobile_column_ranges_and_sort(page, cloud):
    page.set_viewport_size({"width": 360, "height": 800})
    _sign_in(page)
    page.wait_for_selector("article.match")
    page.goto(cloud.url + "/#/all")
    page.locator("#all-filters-toggle").click()
    panel = page.locator("#all-filters-panel")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.locator("[name=property]").select_option("Departamento")
    panel.locator("[name=m2_min]").fill("1.5")
    panel.locator("[name=rooms_min]").fill("1")
    page.locator(".filter-bar select[name=sort]").select_option("site")
    page.wait_for_url("**/*m2_min=1.5*sort=site*")
    expect(page.locator("#all-table tbody tr").first).to_be_visible()
    expect(panel.locator("[name=property]")).to_have_value("Departamento")
    expect(panel.locator("[name=rooms_min]")).to_have_value("1")
    assert page.locator(".filter-bar select[name=sort] option").count() == 11
    page.set_viewport_size({"width": 1024, "height": 800})
    assert page.evaluate("document.querySelector('.table-wrap').scrollWidth <= document.querySelector('.table-wrap').clientWidth")
