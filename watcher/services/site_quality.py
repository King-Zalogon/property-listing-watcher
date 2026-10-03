"""Objective quality gates for a freshly parsed catalog (Issue #108).

Onboarding used to stop at a human ("unknown platform: never auto-enable") because a wrong
spec produces *silent* bad data. These checks catch the failure modes seen in practice, so a
site that passes can be enabled on probation without anyone looking at it:

  * too few listings to judge,
  * duplicate publication ids (an id regex that matches the wrong thing),
  * links that leave the site (a selector that grabbed an ad or a portal link),
  * prices that are missing or implausible (``USD 1`` "consultar" placeholders, ARS read as
    USD, ``US$ 695.000`` read as 695 pesos),
  * no usable location (neither neighborhood nor address), which makes matching impossible.

Pure functions over ``ParsedListing`` objects; no network, no database.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

MIN_LISTINGS = 3
PROBATION_RUNS = 3          # runs an auto-enabled config-driven site is re-checked for
MIN_UNIQUE = 1.0            # every publication id distinct
MIN_SAME_HOST = 0.95        # canonical URLs on the site's own host
MIN_PLAUSIBLE_PRICE = 0.60  # share of listings with a believable sale price
MAX_IMPLAUSIBLE = 0.10      # of the listings that do carry a price
MIN_LOCATED = 0.50          # share with a neighborhood or an address

# Sale prices outside these bands are not real asking prices. A USD "price" under
# PLACEHOLDER_USD is how sites write "consultar" (USD 1, USD 10...): treated as no price.
PLACEHOLDER_USD = Decimal("1000")
USD_BAND = (Decimal("5000"), Decimal("50000000"))
ARS_MIN = Decimal("1000000")  # no sale in Argentina costs under a million pesos


@dataclass
class QualityReport:
    failures: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.failures


def _host(url):
    return (urlsplit(url or "").netloc or "").lower().removeprefix("www.")


def price_state(listing):
    """'none' (no price or a "consultar" placeholder), 'plausible' or 'implausible'."""
    price = listing.native_price
    if price is None:
        return "none"
    currency = str(listing.native_currency or "")
    if currency == "USD":
        if price < PLACEHOLDER_USD:
            return "none"
        low, high = USD_BAND
        return "plausible" if low <= price <= high else "implausible"
    if currency == "ARS":
        return "plausible" if price >= ARS_MIN else "implausible"
    return "implausible"  # a price with no currency cannot be trusted


def assess(listings, base_url, min_listings=MIN_LISTINGS):
    """Grade ``listings`` (already filtered to ones with core fields). Returns a QualityReport."""
    rep = QualityReport()
    n = len(listings)
    rep.metrics["listings"] = n
    if n < min_listings:
        rep.failures.append(f"too few listings to judge ({n}, need {min_listings})")
        return rep

    unique = len({pl.publication_id for pl in listings}) / n
    rep.metrics["unique_ids"] = round(unique, 2)
    if unique < MIN_UNIQUE:
        rep.failures.append(f"publication ids are not unique ({unique:.0%}): the id selector is wrong")

    site_host = _host(base_url)
    if site_host:  # unit tests and ad-hoc calls may not know the site
        same_host = sum(1 for pl in listings if _host(pl.canonical_url) == site_host) / n
        rep.metrics["same_host_links"] = round(same_host, 2)
        if same_host < MIN_SAME_HOST:
            rep.failures.append(f"only {same_host:.0%} of links point at {site_host}: the link selector is wrong")

    states = [price_state(pl) for pl in listings]
    plausible = states.count("plausible") / n
    priced = n - states.count("none")
    implausible = (states.count("implausible") / priced) if priced else 0.0
    rep.metrics["plausible_prices"] = round(plausible, 2)
    rep.metrics["implausible_of_priced"] = round(implausible, 2)
    if plausible < MIN_PLAUSIBLE_PRICE:
        rep.failures.append(
            f"only {plausible:.0%} of listings have a believable price (need {MIN_PLAUSIBLE_PRICE:.0%})")
    if implausible > MAX_IMPLAUSIBLE:
        rep.failures.append(
            f"{implausible:.0%} of the prices found are implausible (currency or thousands separator misread?)")

    located = sum(1 for pl in listings if pl.neighborhood or pl.address_block) / n
    rep.metrics["located"] = round(located, 2)
    if located < MIN_LOCATED:
        rep.failures.append(f"only {located:.0%} of listings have a neighborhood or address: matching needs one")
    return rep
