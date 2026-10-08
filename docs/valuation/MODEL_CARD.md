# Model card: listing valuation (Issue #233)

**What it does.** Estimates the asking price of a live sale listing from its facts, with an 80%
interval, so the viewer can say "estimated USD 71k–84k; asking 69k → below the range". It values
**asking prices**, not closing prices: Buenos Aires deals close below asking, and the model has no
way to know by how much.

**Where it shows.** The web viewer's listing page has an "Estimated price" card with the range and
where the asking price falls; match cards say "below estimate" / "above estimate" only when the
price is outside the range. A price below the range is called *unusually cheap* and the owner is
asked to check it (a typo or a scam looks the same); nothing is decided automatically. Estimates
reach the cloud only when the latest run passed the gate (`cloud.sync.shown_valuations`).

**Code.** `watcher/valuation/` (`features.py`, `model.py`, `service.py`), run by
`python manage.py value_listings [--folds N] [--dry-run]`. Offline only: it never runs during a
scheduled crawl, and no LLM is involved.

## Data

- Our own crawled listings, **sales only** (rents are in pesos and drift with inflation: a separate model later).
- **One row per Property** (Issue #232): a unit published by three agencies is one sale, not three.
  The row is its first listing, at the USD asking price when first seen (ARS prices use the stored
  conversion), with the unit facts from the latest scrape.
- Excluded from training: no surface, or a price per m² outside USD 300–15,000 (parse errors).
  Those listings are still *estimated*, which is how a wrong price stands out.

## Features

m² (log), rooms, bathrooms, age, floor (PB = 0, basements negative), expensas per m² (log), amenity
count, listing month, a estrenar / garage / balcony / terrace / apto crédito, and the categories
barrio (canonical, Issue #224), property kind (departamento, PH, casa, …), surface basis and
disposition. Unknown facts stay unknown (NaN): the model handles them natively, nothing is imputed.
Not yet: coordinates (geocoding is blocked by the network policy, #224), so location is only the barrio.

## Method

- scikit-learn `HistGradientBoostingRegressor` on log(price), with native categorical splits.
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

`value_listings` prints the numbers for the real data and stores them on the `ValuationRun`.

### Backtest on the synthetic market (committed test artifact)

`watcher/valuation/synthetic.py` is a market with a known hedonic price (10 barrios, 3 kinds,
m², rooms, age, garage, floor, a 0.3%/month drift and 12% log noise, more for houses), with
facts missing as on real sites. `test_valuation.py` asserts the pooled numbers stay in the gate.

| fold | rows | MAPE | median APE | coverage (80%) | median width |
|---|---|---|---|---|---|
| all | 960 | 12.5% | 10.6% | 77.9% | 40.8% |
| 1 | train 240 / test 240 | 13.8% | 11.7% | 75.0% | 41.4% |
| 2 | train 480 / test 240 | 11.0% | 8.9% | 86.2% | 44.3% |
| 3 | train 720 / test 240 | 12.7% | 11.5% | 71.7% | 34.9% |
| 4 | train 960 / test 240 | 12.2% | 11.2% | 78.8% | 40.2% |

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
