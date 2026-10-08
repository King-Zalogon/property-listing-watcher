"""Property identity across agencies (Issue #232): scoring, clustering, owner decisions."""
from decimal import Decimal

import pytest

from watcher.identity import model as fs
from watcher.identity.compare import compare, record_for
from watcher.identity.resolve import resolve
from watcher.models import (
    Currency,
    DuplicateFlag,
    Listing,
    ListingStatus,
    Observation,
    Operation,
    Platform,
    Property,
    Site,
)

Status = DuplicateFlag.Status


@pytest.fixture
def sites(db):
    return [Site.objects.create(name=n, base_url=f"https://{n.lower()}", platform=Platform.TOKKO)
            for n in ("Hakim", "Mandia", "Elite")]


def _listing(site, pid, addr, *, price, m2, rooms=3, kind="covered", agency="", ptype="Departamento"):
    li = Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"{site.base_url}/{pid}",
        operation_type=Operation.SALE, property_type=ptype, neighborhood="Villa Urquiza",
        address_block=addr, source_agency=agency or site.name)
    Observation.objects.create(listing=li, native_price=Decimal(price), native_currency=Currency.USD,
                               covered_m2=Decimal(m2) if kind == "covered" else None,
                               total_m2=Decimal(m2) if kind != "covered" else None,
                               surface_kind=kind, rooms=rooms)
    return li


def _refresh(*listings):
    return [Listing.objects.get(pk=li.pk) for li in listings]


def _flag(a, b):
    lo, hi = sorted((a.pk, b.pk))
    return DuplicateFlag.objects.get(listing_a_id=lo, listing_b_id=hi)


def _decide(a, b, status):
    flag = _flag(a, b)
    flag.status, flag.decided_by = status, DuplicateFlag.DecidedBy.HUMAN
    flag.save()


# --- scoring ---------------------------------------------------------------------

def test_explanation_adds_up_and_matches_the_probability(sites):
    a = _listing(sites[0], "1", "Monroe al 5100", price="78500", m2="61.5")
    b = _listing(sites[1], "2", "Monroe 5100", price="78500", m2="62")
    a, b = _refresh(a, b)
    s = fs.score(compare(record_for(a), record_for(b)))
    e = s.explanation
    assert e["weight"] == pytest.approx(e["prior_weight"] + sum(f["weight"] for f in e["features"]), abs=0.05)
    assert s.probability == pytest.approx(1 / (1 + 2 ** -s.weight))
    assert [f["feature"] for f in e["features"]] == ["door", "m2", "rooms", "price", "agency", "unit"]


def test_missing_values_are_no_evidence():
    vec = {"door": "block", "m2": None, "rooms": None, "price": None, "agency": None}
    s = fs.score(vec)
    assert s.weight == pytest.approx(s.explanation["prior_weight"] + s.explanation["features"][0]["weight"], abs=0.01)


def test_u_is_learned_from_the_candidate_population_not_from_rejections():
    """A pattern that is common among candidate pairs carries less weight; a handful of
    rejections (flagged because they looked alike) don't sink confirmed duplicates."""
    pattern = {"door": "block", "m2": "le3", "rooms": "eq", "price": "le12", "agency": "diff"}
    other = {"door": "block", "m2": "gt6", "rooms": "diff2", "price": "gt12", "agency": "diff"}
    assert fs.score(pattern, fs.learn([], [pattern] * 8)).probability == fs.score(pattern).probability
    common = fs.learn([], [pattern] * 40 + [other] * 40)
    assert fs.score(pattern, common).probability < fs.score(pattern).probability


def test_owner_rejections_do_not_lower_confirmed_duplicates(sites):
    # The owner's real data (2026-10-08): rejected look-alikes taught the old model that looking
    # alike is normal, and every confirmed duplicate fell below the review threshold.
    for i in range(12):
        a = _listing(sites[0], f"r{i}a", f"Gascon {chr(97 + i) * 3} 1500", price="80000", m2="50")
        b = _listing(sites[1], f"r{i}b", f"Gascon {chr(97 + i) * 3} 1500", price="80000", m2="50.5")
        resolve()
        _decide(a, b, Status.REJECTED)
    c = _listing(sites[0], "c1", "Monroe al 5100", price="78500", m2="61.5")
    d = _listing(sites[1], "c2", "Monroe 5100", price="78500", m2="62")
    resolve()
    assert _flag(c, d).status == Status.PENDING


def test_learning_from_confirmations_raises_similar_pairs():
    pattern = {"door": "block", "m2": "le3", "rooms": "eq", "price": "le12", "agency": "diff"}
    assert fs.score(pattern, fs.learn([pattern] * 8, [])).probability > fs.score(pattern).probability


# --- resolution ------------------------------------------------------------------

def test_near_identical_pair_is_linked_automatically_into_one_property(sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74.5")
    result = resolve()
    a, b = _refresh(a, b)
    assert len(result.linked) == 1
    assert _flag(a, b).status == Status.AUTO
    assert a.property_id == b.property_id is not None
    assert Property.objects.count() == 1


def test_plausible_pair_is_queued_for_review_and_stays_two_properties(sites):
    a = _listing(sites[0], "1", "Monroe al 5100", price="78500", m2="61.5")
    b = _listing(sites[1], "2", "Monroe 5100", price="82000", m2="62")
    result = resolve()
    a, b = _refresh(a, b)
    flag = _flag(a, b)
    assert flag.status == Status.PENDING and fs.REVIEW <= flag.score < fs.AUTO_LINK
    assert result.new_pending == [(a, b)]
    assert a.property_id != b.property_id
    assert "same unit" in flag.match_reason


def test_owner_confirmation_links_and_rejection_unlinks_for_good(sites):
    a = _listing(sites[0], "1", "Monroe al 5100", price="78500", m2="61.5")
    b = _listing(sites[1], "2", "Monroe 5100", price="82000", m2="62")
    resolve()
    _decide(a, b, Status.CONFIRMED)
    resolve()
    a, b = _refresh(a, b)
    assert a.property_id == b.property_id

    c = _listing(sites[0], "3", "Bauness 2345", price="79000", m2="74")
    d = _listing(sites[1], "4", "Bauness 2345", price="79000", m2="74")
    resolve()
    _decide(c, d, Status.REJECTED)             # the owner reverses an automatic link
    for _ in range(2):
        resolve()
    c, d = _refresh(c, d)
    assert c.property_id != d.property_id
    assert _flag(c, d).status == Status.REJECTED


def test_a_cannot_link_blocks_transitive_merges(sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    c = _listing(sites[2], "3", "Bauness 2345", price="79000", m2="74.2")
    resolve()
    a, b, c = _refresh(a, b, c)
    assert a.property_id == b.property_id == c.property_id
    _decide(a, c, Status.REJECTED)
    resolve()
    a, b, c = _refresh(a, b, c)
    assert a.property_id != c.property_id
    # The rejection is also a lesson: identical-looking units can be different flats in one
    # building (the door is the building's, not the unit's), so b now goes to the owner
    # with each of them rather than being linked by the model.
    assert {_flag(a, b).status, _flag(b, c).status} <= {Status.AUTO, Status.PENDING}


def test_property_ids_are_stable_across_runs_and_growth(sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    resolve()
    first = _refresh(a)[0].property_id
    resolve()
    assert _refresh(a)[0].property_id == first
    c = _listing(sites[2], "3", "Bauness 2345", price="79000", m2="74.3")
    resolve()
    assert {li.property_id for li in _refresh(a, b, c)} == {first}


def test_delisted_listings_keep_their_property(sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    resolve()
    pid = _refresh(a)[0].property_id
    Listing.objects.filter(pk=a.pk).update(status=ListingStatus.DELISTED)
    resolve()
    a, b = _refresh(a, b)
    assert a.property_id == pid and b.property_id == pid
    assert Property.objects.filter(pk=pid).exists()


def test_dry_run_writes_nothing(sites):
    _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    result = resolve(dry_run=True)
    assert len(result.linked) == 1
    assert DuplicateFlag.objects.count() == 0 and Property.objects.count() == 0


# --- evaluation on labelled cases ------------------------------------------------
# Each case: (address a, address b, a fields, b fields, truth). Truths come from the cases
# the owner and earlier prompts settled by hand (Issues #43, #44, #65, Prompt #21) plus
# clear same-unit pairs as Pixel's shared network publishes them.

SAME, DIFFERENT = True, False
CASES = [
    ("Bauness 2345", "Bauness 2345", dict(price="79000", m2="74"), dict(price="79000", m2="74.5"), SAME),
    ("Monroe al 5100", "Monroe 5100", dict(price="78500", m2="61.5"), dict(price="78500", m2="62"), SAME),
    ("Av. San Martin 4978", "San Martín 4978", dict(price="80000", m2="47"), dict(price="85000", m2="48"), SAME),
    ("Olazabal 4950", "Olazábal 4950", dict(price="60000", m2="44", agency="Red"),
     dict(price="61000", m2="44", agency="Red"), SAME),
    ("Victorica al 3136", "Victorica 3140", dict(price="99000", m2="50"), dict(price="99000", m2="50"), DIFFERENT),
    ("Monroe 5120", "Monroe 5180", dict(price="78500", m2="62"), dict(price="78500", m2="62"), DIFFERENT),
    ("Triunvirato 4500", "Triunvirato 4500", dict(price="69000", m2="42", rooms=2),
     dict(price="69000", m2="42", rooms=3), DIFFERENT),
    ("Congreso al 4700", "Congreso 4700", dict(price="65000", m2="48"), dict(price="120000", m2="75"), DIFFERENT),
    ("Estomba 2600", "Estomba 2600", dict(price="71000", m2="50"), dict(price="71000", m2="58"), DIFFERENT),
    ("25 de Mayo al 700", "11 de Septiembre 2800", dict(price="69500", m2="43", rooms=2),
     dict(price="69500", m2="43", rooms=2), DIFFERENT),
]


def test_labelled_cases_no_false_link_and_every_true_pair_found(sites):
    outcome = {}
    for i, (addr_a, addr_b, fa, fb, truth) in enumerate(CASES):
        a = _listing(sites[0], f"a{i}", addr_a, **fa)
        b = _listing(sites[1], f"b{i}", addr_b, **fb)
        outcome[i] = (a, b, truth)
    resolve()
    false_links, missed = [], []
    for i, (a, b, truth) in outcome.items():
        a, b = _refresh(a, b)
        linked = a.property_id == b.property_id
        flagged = DuplicateFlag.objects.filter(listing_a__in=(a, b), listing_b__in=(a, b),
                                               status__in=(Status.AUTO, Status.PENDING)).exists()
        if linked and not truth:
            false_links.append(CASES[i][:2])
        if truth and not (linked or flagged):
            missed.append(CASES[i][:2])
    assert false_links == []                    # precision 1.0 on the auto links
    assert missed == []                         # every true pair is linked or reviewed



# --- review page and commands ----------------------------------------------------

def test_review_page_shows_score_and_evidence_and_rejecting_an_auto_link_splits_it(admin_client, sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    resolve()
    flag = _flag(a, b)
    page = admin_client.get("/duplicates/").content.decode()
    assert "Linked automatically (1)" in page and "To review (0)" in page
    assert "% same unit" in page and "m² within 1%" in page and "same door number" in page
    admin_client.post("/duplicates/", {"flag_id": flag.pk, "decision": "reject"})
    flag.refresh_from_db()
    assert flag.status == Status.REJECTED and flag.decided_by == DuplicateFlag.DecidedBy.HUMAN
    a, b = _refresh(a, b)
    assert a.property_id != b.property_id      # split right away, not at the next crawl


def test_resolve_identities_command_and_explain(sites, capsys):
    from django.core.management import call_command
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    call_command("resolve_identities", "--dry-run")
    out = capsys.readouterr().out
    assert "1 pair(s) scored; would link 1 automatically" in out
    assert Property.objects.count() == 0
    call_command("resolve_identities", "--explain", str(a.pk))
    out = capsys.readouterr().out
    assert "door exact" in out and "m2 le1" in out and out.rstrip().endswith("AUTO")


def test_identity_eval_is_leave_one_out(sites, capsys):
    from django.core.management import call_command
    pairs = [("Bauness 2345", "79000", "74", "74.2", Status.CONFIRMED),
             ("Monroe 5120", "78500", "62", "62.3", Status.CONFIRMED),
             ("Estomba 2610", "71000", "50", "75", Status.REJECTED)]
    for i, (addr, price, m2a, m2b, status) in enumerate(pairs):
        a = _listing(sites[0], f"a{i}", addr, price=price, m2=m2a)
        b = _listing(sites[1], f"b{i}", addr, price=price, m2=m2b,
                     rooms=5 if status == Status.REJECTED else 3)   # the rejected flat: bigger, 5 rooms
        lo, hi = sorted((a, b), key=lambda li: li.pk)
        DuplicateFlag.objects.create(listing_a=lo, listing_b=hi, status=status,
                                     decided_by=DuplicateFlag.DecidedBy.HUMAN)
    call_command("identity_eval")
    out = capsys.readouterr().out
    assert "confirmed (same unit)    auto    2  review    0  separate    0" in out
    assert "rejected (different)     auto    0  review    0  separate    1" in out
    assert "auto-link precision: 100.0%" in out
    call_command("identity_eval", "--pairs")
    out = capsys.readouterr().out
    assert "SAME -> auto" in out and "DIFF -> separate" in out
    assert "Estomba 2610" in out and "m2=gt6" in out


# --- relists and true time on market (part 3) -------------------------------------

def _age(listing, *, first_days, last_days=0, status=ListingStatus.ACTIVE):
    from datetime import timedelta

    from django.utils import timezone
    now = timezone.now()
    Listing.objects.filter(pk=listing.pk).update(
        first_seen=now - timedelta(days=first_days), last_seen=now - timedelta(days=last_days), status=status)


def test_a_relist_on_the_same_site_continues_the_property_and_its_days_on_market(sites):
    from watcher.identity.market import market_facts
    old = _listing(sites[2], "e-80", "Estomba 2615", price="71000", m2="50")
    _age(old, first_days=60, last_days=5, status=ListingStatus.DELISTED)
    new = _listing(sites[2], "e-90", "Estomba 2615", price="71000", m2="50")
    _age(new, first_days=2)
    result = resolve()
    old, new = _refresh(old, new)
    assert [(p.relist, p.auto) for p in result.pairs] == [(True, True)]
    assert old.property_id == new.property_id is not None
    assert _flag(old, new).explanation["relist"] is True
    since, relisted = market_facts()[new.pk]
    assert relisted is True and since == old.first_seen


def test_two_live_listings_of_one_site_are_never_compared(sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[0], "2", "Bauness 2345", price="79000", m2="74")
    assert resolve().pairs == []
    a, b = _refresh(a, b)
    assert a.property_id != b.property_id


def test_a_relist_after_the_window_is_a_new_property(sites):
    old = _listing(sites[2], "e-80", "Estomba 2615", price="71000", m2="50")
    _age(old, first_days=400, last_days=200, status=ListingStatus.DELISTED)
    _listing(sites[2], "e-90", "Estomba 2615", price="71000", m2="50")
    assert resolve().pairs == []


def test_another_agency_listing_it_first_sets_the_market_start_but_is_no_relist(sites):
    from watcher.identity.market import market_facts
    first = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    _age(first, first_days=40)
    later = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    _age(later, first_days=3)
    resolve()
    first, later = _refresh(first, later)
    assert market_facts()[later.pk] == (first.first_seen, False)


def test_a_property_whose_listings_are_all_gone_is_not_split(sites):
    a = _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    b = _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    resolve()
    pid = _refresh(a)[0].property_id
    for li in (a, b):
        _age(li, first_days=30, last_days=1, status=ListingStatus.DELISTED)
    resolve()
    a, b = _refresh(a, b)
    assert a.property_id == b.property_id == pid
    assert _flag(a, b).status == Status.AUTO


# --- domain lessons from the owner's data (2026-10-08) ----------------------------

@pytest.mark.parametrize("address, expected", [
    ("Av. San Martin 7433 5ºD", ("5", "D")),
    ("Victorica  al 3136 PB B", ("PB", "B")),
    ("Cramer  2716 -  2° C", ("2", "C")),
    ("Mosconi 2660 1°3", ("1", "3")),
    ("VEGA, NICETO, CNEL. al 5800 1º", ("1", "")),
    ("Cabildo 1234 3 piso A", ("3", "A")),
    ("San Martin al 7400", ("", "")),
    ("Monroe al 5100", ("", "")),
])
def test_floor_and_unit_are_read_from_the_address(address, expected):
    from watcher.identity.compare import unit_of
    assert unit_of(address) == expected


def test_ambientes_vs_dormitorios_off_by_one_still_goes_to_review(sites):
    # Cramer 2716 2°C (tovado.com.ar / vivirpropiedades.com.ar): one site counts ambientes, the
    # other dormitorios, one gives covered m2 and the other total; the owner confirmed them.
    a = _listing(sites[0], "1", "Cramer 2700", price="98000", m2="52", kind="total", rooms=3)
    b = _listing(sites[1], "2", "Cramer  2716 -  2° C", price="98000", m2="47", kind="covered", rooms=2)
    resolve()
    assert _flag(a, b).status == Status.PENDING
    assert {f["feature"]: f["level"] for f in _flag(a, b).explanation["features"]}["rooms"] == "diff1"


def test_different_flats_in_one_building_are_never_linked(sites):
    a = _listing(sites[0], "1", "Av. San Martin 7433 5ºD", price="99000", m2="60")
    b = _listing(sites[1], "2", "San Martin 7433 8ºD", price="99000", m2="60")
    resolve()
    a, b = _refresh(a, b)
    assert a.property_id != b.property_id
    assert not DuplicateFlag.objects.filter(status__in=(Status.AUTO, Status.PENDING)).exists()


def test_resolve_identities_lists_the_pairs_it_would_link(sites, capsys):
    from django.core.management import call_command
    _listing(sites[0], "1", "Bauness 2345", price="79000", m2="74")
    _listing(sites[1], "2", "Bauness 2345", price="79000", m2="74")
    call_command("resolve_identities", "--dry-run", "--list", "auto")
    out = capsys.readouterr().out
    assert "would link 1 automatically" in out and "Hakim: Departamento · Bauness 2345" in out


def test_identical_garages_are_reviewed_never_linked_by_the_model(sites):
    # A building has many identical cocheras at one price (Riobamba al 1000, owner data 2026-10-08).
    a = _listing(sites[0], "1", "Riobamba 1050", price="25000", m2="12", rooms=None, ptype="Cochera")
    b = _listing(sites[1], "2", "Riobamba 1050", price="25000", m2="12", rooms=None, ptype="Cochera")
    result = resolve()
    a, b = _refresh(a, b)
    assert result.linked == [] and a.property_id != b.property_id
    assert _flag(a, b).status == Status.PENDING
