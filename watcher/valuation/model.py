"""Gradient boosting on log price + split-conformal intervals, with a temporal backtest (Issue #233).

* The regressor is scikit-learn's ``HistGradientBoostingRegressor`` on log(USD price): it handles
  missing facts (NaN) and categories natively, and on listing data it beats linear hedonic models.
* The interval is **split conformal** (Vovk et al.; Lei et al. 2018): the model is fitted on the
  older part of the training data, and the absolute log residuals on the newest part (the
  calibration set) give the quantile q. ``[estimate·e^-q, estimate·e^q]`` then covers a new price
  with probability >= 1 - alpha whatever the model's errors look like, as long as the new unit is
  exchangeable with the calibration units. Calibrating on the newest rows keeps that assumption
  as close to the future as the data allows.
* ``backtest`` fits on time-ordered chunks and tests on the next chunk (train on the past, test
  on the future), reporting MAPE and the interval's coverage. ``GATE`` is what the model must
  meet before any estimate is shown.
* ``out_of_fold`` gives every unit an estimate from a model that never saw that unit's price,
  so a listing's own price can't pull its estimate toward itself.
"""
import math
from collections import Counter
from dataclasses import dataclass, field

from .features import CATEGORICAL, FEATURES

ALPHA = 0.2                 # 80% intervals
CALIBRATION_SHARE = 0.25
GATE = {"min_rows": 300, "max_mape": 0.20, "coverage": (0.75, 0.85)}
# The weaker bar for showing only "below expected" flags, never a price (owner decision, 2026-10-14,
# option B): the interval must still be calibrated, but the point estimate may miss by more than
# GATE's MAPE. A price under a calibrated 80% interval's floor happens to ~10% of units by chance,
# so the flag says "cheaper than nearly all similar units", never "worth more".
FLAG_GATE = {"min_rows": 300, "coverage": (0.75, 0.85)}
MIN_CATEGORY = 10          # a category seen fewer times in training is treated as unknown
MIN_LOCATION = 15          # a unit is only estimated (and tested) where training has this many units
# Absolute error on log price = a median regression: a few listings priced far off (typos, a
# different unit) pull it less than squared error does (owner data, 2026-10-09; on the synthetic
# market with 5% such outliers it cut MAPE ~1.5 points and the interval width ~10%).
PARAMS = {"loss": "absolute_error", "max_iter": 300, "learning_rate": 0.06, "max_leaf_nodes": 15,
          "min_samples_leaf": 10, "l2_regularization": 1.0}


@dataclass
class Encoder:
    """Category name -> small integer, fitted on the training rows (unknown -> NaN)."""
    codes: dict = field(default_factory=dict)

    @classmethod
    def fit(cls, rows):
        codes = {}
        for name in CATEGORICAL:
            counts = Counter(r.features[name] for r in rows if r.features[name])
            values = sorted(v for v, n in counts.items() if n >= MIN_CATEGORY)
            codes[name] = {v: i for i, v in enumerate(values[:250])}
        return cls(codes)

    def matrix(self, rows):
        import numpy as np

        out = np.full((len(rows), len(FEATURES)), np.nan)
        for i, r in enumerate(rows):
            for j, name in enumerate(FEATURES):
                value = r.features[name]
                if name in self.codes:
                    out[i, j] = self.codes[name].get(value, np.nan)
                else:
                    out[i, j] = value
        return out


def conformal_quantile(scores, alpha):
    """The ceil((n+1)(1-alpha))-th smallest score; inf when there are too few to promise coverage."""
    n = len(scores)
    k = math.ceil((n + 1) * (1 - alpha))
    return math.inf if k > n else sorted(scores)[k - 1]


@dataclass
class Fitted:
    regressor: object
    encoder: Encoder
    q: float
    alpha: float
    n_train: int
    n_calibration: int

    def predict(self, rows):
        """[(estimate, low, high)] in USD."""
        import numpy as np

        if not rows:
            return []
        logs = self.regressor.predict(self.encoder.matrix(rows))
        return [(float(np.exp(v)), float(np.exp(v - self.q)), float(np.exp(v + self.q))) for v in logs]


def supported(training, targets):
    """The targets whose location has at least MIN_LOCATION training units: elsewhere the
    model would be guessing, so those units get no estimate."""
    counts = Counter(r.features["location"] for r in training)
    return [t for t in targets if counts[t.features["location"]] >= MIN_LOCATION]


def time_order(rows):
    return sorted(rows, key=lambda r: (r.when, r.key))


def fit(rows, *, alpha=ALPHA, calibration_share=CALIBRATION_SHARE, seed=0):
    """Fit on the older rows, calibrate the interval on the newest ``calibration_share``."""
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingRegressor

    ordered = time_order(rows)
    n_cal = max(1, int(len(ordered) * calibration_share))
    train, cal = ordered[:-n_cal], ordered[-n_cal:]
    encoder = Encoder.fit(train)
    mask = [name in CATEGORICAL for name in FEATURES]
    regressor = HistGradientBoostingRegressor(categorical_features=mask, early_stopping=False,
                                              random_state=seed, **PARAMS)
    regressor.fit(encoder.matrix(train), np.log([r.price for r in train]))
    residuals = np.abs(np.log([r.price for r in cal]) - regressor.predict(encoder.matrix(cal)))
    return Fitted(regressor, encoder, conformal_quantile(list(residuals), alpha), alpha, len(train), len(cal))


@dataclass
class Metrics:
    n: int = 0
    mape: float = math.nan             # mean |estimate - price| / price
    median_ape: float = math.nan
    coverage: float = math.nan         # share of prices inside the interval
    median_width: float = math.nan     # (high - low) / estimate
    folds: list = field(default_factory=list)
    results: list = field(default_factory=list)    # (row, (estimate, low, high)) per tested unit

    def passes(self, gate=GATE, rows=None):
        lo, hi = gate["coverage"]
        return ((rows is None or rows >= gate["min_rows"]) and self.mape <= gate.get("max_mape", math.inf)
                and lo <= self.coverage <= hi)

    def passes_flags(self, rows=None):
        return self.passes(FLAG_GATE, rows=rows)


def score(rows, predictions):
    import numpy as np

    if not rows:
        return Metrics()
    price = np.array([r.price for r in rows])
    est, low, high = (np.array(x) for x in zip(*predictions, strict=True))
    ape = np.abs(est - price) / price
    return Metrics(n=len(rows), mape=float(ape.mean()), median_ape=float(np.median(ape)),
                   coverage=float(((price >= low) & (price <= high)).mean()),
                   median_width=float(np.median((high - low) / est)))


def breakdown(results, group, *, min_n=1):
    """Backtest error per group: [(name, n, mape, median_ape, coverage)], largest error first.
    ``group`` maps a Row to its group name (site, kind, zone, location, month...)."""
    import numpy as np

    by = {}
    for row, pred in results:
        by.setdefault(group(row), []).append((row, pred))
    out = []
    for name, items in by.items():
        if len(items) < min_n:
            continue
        m = score([r for r, _ in items], [p for _, p in items])
        out.append((name, m.n, m.mape, m.median_ape, m.coverage))
    out.sort(key=lambda g: (-g[2] if not np.isnan(g[2]) else 0, -g[1]))
    return out


DIAGNOSES = {
    "kind": lambda r: r.features["property_type"],
    "zone": lambda r: r.features["zone"] or "?",
    "site": lambda r: r.site or "?",
    "location": lambda r: r.features["location"],
    "listed": lambda r: r.when.strftime("%Y-%m"),
}


def backtest(rows, *, folds=4, alpha=ALPHA):
    """Expanding window: split the time-ordered rows into ``folds + 1`` chunks; fit on chunks
    0..i-1 and test on chunk i (only the units in locations the past covers, as in production).
    Returns the pooled Metrics, with one Metrics per fold and ``results``: (row, prediction)."""
    ordered = time_order(rows)
    size = len(ordered) // (folds + 1)
    if size < 10:
        return Metrics()
    tested, predictions, per_fold = [], [], []
    for i in range(1, folds + 1):
        past = ordered[: i * size]
        future = supported(past, ordered[i * size: (i + 1) * size if i < folds else len(ordered)])
        if not future:
            continue
        pred = fit(past, alpha=alpha).predict(future)
        per_fold.append({"train": len(past), "test": len(future),
                         "from": future[0].when.isoformat(), "to": future[-1].when.isoformat(),
                         **{k: v for k, v in vars(score(future, pred)).items() if k not in ("folds", "results")}})
        tested += future
        predictions += pred
    pooled = score(tested, predictions)
    pooled.folds = per_fold
    pooled.results = list(zip(tested, predictions, strict=True))
    return pooled


def out_of_fold(training, targets, *, k=5, alpha=ALPHA):
    """{target listing id: (estimate, low, high)}. Training rows are split into k folds by unit;
    a target is estimated by the model whose training left its unit out (any model will do for
    a unit that was never in training)."""
    targets = supported(training, targets)
    keys = sorted({r.key for r in training})
    fold_of = {key: i % k for i, key in enumerate(keys)}
    out = {}
    for i in range(k):
        model = fit([r for r in training if fold_of[r.key] != i], alpha=alpha)
        mine = [t for t in targets if fold_of.get(t.key, 0) == i]
        out.update({t.listing_id: p for t, p in zip(mine, model.predict(mine), strict=True)})
    return out
