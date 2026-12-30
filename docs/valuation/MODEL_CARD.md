# Model card: listing valuation (Issue #233)

**What it does.** Estimates the asking price of a live sale listing from its facts, with an 80%
interval, so the viewer can say "estimated USD 71k–84k; asking 69k → below the range". It values
**asking prices**, not closing prices: Buenos Aires deals close below asking, and the model has no
way to know by how much.

**Where it shows.** The web viewer's listing page has an "Estimated price" card with the range and
where the asking price falls; match cards say "below estimate" / "above estimate" only when the
price is outside the range. A price below the range is called *unusually cheap* and the owner is
asked to check it (a typo or a scam looks the same); nothing is decided automatically. Estimates
reach the cloud only when the latest run passed the gate (`cloud.sync.shown_valuations`); a run
that passed only the flags gate sends a "below expected" flag and no price (see below).

**Code.** `watcher/valuation/` (`features.py`, `model.py`, `service.py`), run by
`python manage.py value_listings [--folds N] [--dry-run]`. Offline: it fetches nothing and calls
no LLM. The scheduled `cycle` also retrains at most once an hour, after the crawl and before the push
(`VALUATION_EVERY_DAYS`, `PW_VALUATION_EVERY_DAYS`, default 1; 0 = only by hand). New listings get
their estimate or flag the same day.

## Data

- Our own crawled listings, **sales only** (rents are in pesos and drift with inflation: a separate model later).
- **One row per Property** (Issue #232): a unit published by three agencies is one sale, not three.
  The row is its first listing, at the USD asking price when first seen (ARS prices use the stored
  conversion), with the unit facts from the latest scrape.
- **Homes with a location only** (departamento, PH, casa). Shops, offices, garages and land price
  on other terms; a unit with no location can't be valued from its size. Also left out: no
  surface, or a price per m² outside USD 300–15,000 (parse errors), which are still *estimated*
  so a wrong price stands out. `value_listings` prints how many units each reason left out.
- A unit is only estimated (and only tested in the backtest) where training has at least 15
  units in its location; elsewhere the model would be guessing.

## Features

m² (log), rooms, bathrooms, age, floor (PB = 0, basements negative), expensas per m² (log), amenity
count, listing month, a estrenar / garage / balcony / terrace / apto crédito, and the categories
barrio (canonical, Issue #224), property kind (departamento, PH, casa, …), surface basis and
disposition. Unknown facts stay unknown (NaN): the model handles them natively, nothing is imputed.
**Location** is the official CABA barrio, or the place's own name outside CABA ("~olivos"), with a
coarse **zone** (CABA / outside) for rare places; a category seen fewer than 10 times counts as unknown.
The agency is never a feature: the estimate is the market's, not the agency's (it is used only
to diagnose the error).
**Coordinates** (lat/lon from Georef, #224) when the address was geocoded unambiguously and in the
published barrio's comuna; until `geocode_listings` has run they are unknown (NaN) and location is
the barrio alone.

## Method

- scikit-learn `HistGradientBoostingRegressor` on log(price) with **absolute error** (a median
  regression: listings priced far off pull it less), with native categorical splits.
  Gradient boosting beats linear hedonic models on listing data, Buenos Aires included.
- **Split-conformal interval** (Lei et al., 2018): fit on the older 75% of the training rows, take
  the 80% quantile (finite-sample corrected) of the absolute log residuals on the newest 25%, and
  report `estimate × e^±q`. The interval is multiplicative, so it is wider in USD for dearer units.
- **Out of fold**: every live listing is estimated by a model trained without its unit
  (5 folds by Property), so a listing's own price never pulls its estimate toward itself.

## Validation and the gate

A temporal, expanding-window backtest: sort the units by first listing date, cut them into
`folds + 1` chunks, train on the past chunks and test on the next one. Estimates are shown only
when the pooled backtest meets the gate (`model.GATE`):

| gate | value |
|---|---|
| units with a plausible price | ≥ 300 |
| MAPE | ≤ 20% |
| 80% interval coverage | 75%–85% |

**Flags only** (`model.FLAG_GATE`; owner decision 2026-10-14, "option B"). When the interval is
calibrated (≥ 300 units, coverage 75%–85%) but the MAPE misses the full gate, the run is
`flags_shown`. In that case:

- No estimate or range reaches the cloud. The laptop pushes only the interval's floor, and only for
  listings asking less than it (`cloud.sync._valuation_for`).
- The viewer shows "Por debajo de lo esperado": cheaper than nearly all similar units, with a
  caveat that the model is not yet accurate enough to quote a price.
- A push alert says the same, without a number.

By construction about 10% of units fall under a calibrated 80% interval's floor by chance. So the
flag means "worth checking", not "underpriced". It was made for the 2026-10 numbers: MAPE 23%,
coverage ~80%.

`value_listings` prints the numbers for the real data and stores them on the `ValuationRun`;
`--diagnose` adds the error by property kind, zone, site, location and listing month.

### Real data, first run (2026-10-08)

5,171 units, all sales: MAPE 34.5%, coverage 65.4%, interval width 92%; the newest fold
(units listed Oct 4–8) was worst (MAPE 49%, coverage 40%). The gate held it back. That led to
the scope above (homes with a location, places outside CABA kept apart) and `--diagnose`.

Second run (2026-10-09), with that scope: 3,799 units, MAPE 24.3% (median 20.1%), coverage 77.8%,
width 79%. The interval is honest now; the estimate is not yet precise enough. The error is
spread evenly over sites and barrios (20–33%), the ceiling of a barrio-level location. Next:
the median-regression loss, recovering the 1,074 units read as "otro" and the 686 without a
plausible USD/m² (`--diagnose` lists them), and coordinates (#224).

### Backtest on the synthetic market (committed test artifact)

`watcher/valuation/synthetic.py` is a market with a known hedonic price (10 barrios, 3 kinds,
m², rooms, age, garage, floor, a 0.3%/month drift and 12% log noise, more for houses), with
facts missing as on real sites. `test_valuation.py` asserts the pooled numbers stay in the gate.

| fold | rows | MAPE | median APE | coverage (80%) | median width |
|---|---|---|---|---|---|
| all | 913 | 11.8% | 10.1% | 82.8% | 41.7% |
| 1 | train 240 / test 193 | 13.8% | 11.8% | 89.6% | 54.8% |
| 2 | train 480 / test 240 | 11.1% | 9.1% | 84.6% | 41.7% |
| 3 | train 720 / test 240 | 12.5% | 10.9% | 71.2% | 32.4% |
| 4 | train 960 / test 240 | 10.1% | 8.9% | 87.1% | 42.3% |

The irreducible error of that market is about 10% (its noise), so the model is close to the best
possible. Per-fold coverage swings ±7 points with 240 test units: that is sampling noise, which is
why the gate is on the pooled number.

## Limitations

- Asking prices, not sale prices; no coordinates yet; one barrio is a coarse location.
- Coverage is *marginal*: 80% across all units, not 80% for every barrio or kind. Rare kinds
  (houses, PHs) get the same relative width as flats although their prices are noisier.
- The conformal promise assumes tomorrow's units look like the newest calibration units. A sharp
  market move breaks it until the next run, and the backtest is what catches it.
- Few units → no estimates at all (the gate), rather than confident wrong ones.
