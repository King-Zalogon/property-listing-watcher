"""Fellegi-Sunter scoring of a comparison vector (Issue #232).

For each feature level, ``m`` is P(level | same unit) and ``u`` is P(level |
different units *in the same block*: the population blocking leaves us). A pair's
match weight is the prior log-odds plus the sum of log2(m/u) over the features
with evidence; the probability is the logistic of that weight. This is the model
Splink implements (https://moj-analytical-services.github.io/splink/); here it is a
few dozen lines because the data is small and every weight must be explainable on
the review page (see docs/adr/0001-property-identity.md).

The priors below are domain estimates for Buenos Aires agency listings. They are
updated with the owner's own decisions: confirmed duplicates are labelled matches
(they inform ``m``), rejected ones are labelled non-matches in the same block (they
inform ``u``), each blended with the prior as ``K`` pseudo-observations.
"""
import math
from dataclasses import dataclass, field

# Prior probability that two same-type listings on the same block, on different
# sites, are the same unit.
PRIOR_MATCH = 0.2

# Linked to the same Property without review at or above AUTO_LINK; queued for review
# at or above REVIEW; separate below.
AUTO_LINK = 0.98
REVIEW = 0.35

# How many pseudo-observations the prior is worth against labelled decisions.
K = 20
# Below this many candidate pairs the data says too little about u: the priors stand.
MIN_POPULATION = 50

# feature -> level -> (m, u). Within a feature both columns sum to 1.
PRIORS = {
    # "exact": same precise door number; "block": at least one side gives only the block.
    "door": {"exact": (0.55, 0.15), "block": (0.45, 0.85)},
    # Relative gap of the surfaces on the same basis; basis_ok/basis_bad: covered vs total
    # figures that are consistent (covered a bit below total) or contradict each other. Sites
    # often report different bases for the same flat (3 of the owner's 4 confirmed pairs).
    "m2": {"le1": (0.48, 0.04), "le3": (0.26, 0.06), "le6": (0.06, 0.10), "gt6": (0.04, 0.68),
           "basis_ok": (0.13, 0.05), "basis_bad": (0.03, 0.07)},
    # diff1: off by one, as "ambientes" vs "dormitorios" reads (see compare.rooms_level).
    "rooms": {"eq": (0.80, 0.45), "diff1": (0.17, 0.30), "diff2": (0.03, 0.25)},
    # The same unit is often listed at quite different prices by different agencies (2 of the
    # owner's 4 confirmed pairs differ by more than 12%), so price is weak evidence either way.
    "price": {"le1": (0.35, 0.05), "le5": (0.25, 0.12), "le12": (0.15, 0.18), "gt12": (0.25, 0.65)},
    # The same publishing agency on two sites (Pixel's shared network) is strong evidence.
    "agency": {"same": (0.30, 0.08), "diff": (0.70, 0.92)},
    # Floor + unit named by both ("5ºD" vs "5ºD"): decisive either way when present.
    "unit": {"same": (0.90, 0.05), "diff": (0.10, 0.95)},
}


@dataclass
class Params:
    prior: float = PRIOR_MATCH
    levels: dict = field(default_factory=lambda: {f: dict(lv) for f, lv in PRIORS.items()})
    labelled_matches: int = 0
    labelled_non_matches: int = 0


def _blend(prior_probs, counts, total):
    """Posterior mean of a Dirichlet with the prior worth K observations."""
    return {lv: (K * p + counts.get(lv, 0)) / (K + total) for lv, p in prior_probs.items()}


def learn(matches, population):
    """Params updated from data (lists of {feature: level} vectors).

    ``m`` comes from the owner's confirmed pairs. ``u`` comes from the *population* of
    candidate pairs (every same-type, same-block pair on different sites), most of which are
    different units: the estimate Splink makes from random pairs. Each population pair counts
    as a non-match with weight 1 - P(same) under the m-updated model, one EM step, so the true
    duplicates among them don't teach the model that looking alike is common.

    The owner's rejected pairs are deliberately not used for ``u``: they were flagged *because*
    they looked alike, and learning from them pushed confirmed duplicates below the review
    threshold (seen on the owner's data, 2026-10-08). They stay cannot-links.
    """
    base = Params(labelled_matches=len(matches))
    for feature, levels in PRIORS.items():
        counts = {}
        for vec in matches:
            if vec.get(feature) is not None:
                counts[vec[feature]] = counts.get(vec[feature], 0) + 1
        m = _blend({lv: mu[0] for lv, mu in levels.items()}, counts, sum(counts.values()))
        base.levels[feature] = {lv: (m[lv], levels[lv][1]) for lv in levels}

    if len(population) < MIN_POPULATION:
        population = []
    weights = [1 - score(vec, base).probability for vec in population]
    params = Params(labelled_matches=len(matches), labelled_non_matches=len(population))
    for feature, levels in base.levels.items():
        counts = {}
        for vec, w in zip(population, weights, strict=True):
            if vec.get(feature) is not None:
                counts[vec[feature]] = counts.get(vec[feature], 0) + w
        u = _blend({lv: mu[1] for lv, mu in levels.items()}, counts, sum(counts.values()))
        params.levels[feature] = {lv: (levels[lv][0], u[lv]) for lv in levels}
    return params


@dataclass(frozen=True)
class Score:
    probability: float
    weight: float
    explanation: dict  # JSON-ready: prior and per-feature level/weight


def score(vector, params=None):
    params = params or Params()
    prior_weight = math.log2(params.prior / (1 - params.prior))
    total = prior_weight
    features = []
    for feature, level in vector.items():
        if level is None:
            features.append({"feature": feature, "level": None, "weight": 0.0})
            continue
        m, u = params.levels[feature][level]
        w = math.log2(m / u)
        total += w
        features.append({"feature": feature, "level": level, "weight": round(w, 2)})
    probability = 1 / (1 + 2 ** -total)
    return Score(probability=probability, weight=total, explanation={
        "prior_weight": round(prior_weight, 2), "weight": round(total, 2),
        "probability": round(probability, 4), "features": features,
    })


def auto_eligible(vector):
    """Strong evidence the model alone may act on: a same-basis surface within 3%, no rooms
    conflict and no different floor/unit. Anything else, however likely, goes to a human."""
    return (vector.get("m2") in ("le1", "le3") and vector.get("rooms") not in ("diff1", "diff2")
            and vector.get("unit") != "diff")
