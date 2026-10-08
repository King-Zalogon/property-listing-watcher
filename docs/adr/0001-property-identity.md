# ADR 0001: Property identity with a Fellegi–Sunter model

- Status: accepted (2026-10-07)
- Issue: #232, part of epic #242

## Context

The same apartment is often published by several agencies: Pixel's shared network makes
this routine, and a unit is often listed by more than one broker. Until now a rule (same
address block + covered m² within 2 + type + rooms) raised a `DuplicateFlag`, and *every*
flag waited for the owner. The viewer showed both listings as separate matches, even for
near-identical pairs such as the same door, the same m² and the same price on two sites.

The rule also carried hard-won knowledge from real false positives: degenerate address
keys (Prompt #21, #43, #65) and different exact door numbers in the same block (#44).

## Decision

1. Model the question as **record linkage** with the Fellegi–Sunter model, the standard
   formulation (Fellegi & Sunter, 1969) and the model behind
   [Splink](https://moj-analytical-services.github.io/splink/).
   - Each pair gets a comparison vector: door, m² on the same basis, rooms, price,
     publishing agency.
   - Each level has `m = P(level | same unit)` and `u = P(level | different units in the
     same block)`.
   - The match weight is `log2(λ/(1-λ)) + Σ log2(m/u)`; the probability is its logistic.
     A missing value is no evidence.
2. **Blocking and hard rules stay** (`identity/compare.py`). Pairs are only compared when
   they share the same type and a non-degenerate block key on different sites, and never
   when they have two different exact doors or both name a floor/unit that differs
   ("7433 5ºD" vs "7433 8ºD"; added 2026-10-08). The same rules act as **cannot-links** while
   clustering, so a chain A–B–C can't join A and C.
3. **Learn from data, and from the owner's confirmations.**
   - `m` (how a true duplicate looks) starts from the priors and is updated with every pair
     the owner confirmed (a Dirichlet posterior mean, with the prior worth K = 20
     observations).
   - `u` (how different units in one block look) comes from the population of candidate
     pairs, as Splink estimates it from random pairs. Each pair counts as a non-match with
     weight 1 − P(same), one EM step, so duplicates in the population don't count. Below 50
     candidate pairs the priors stand.
   - Rejected pairs are cannot-links, not a `u` sample.
   - Amended 2026-10-08. The first version learned `u` from the owner's rejections. Those
     pairs had been flagged *because* they looked alike, so the model learned that looking
     alike is normal between different units. On the owner's data (4 confirmed, 13
     rejected, 638 candidate pairs), every confirmed duplicate fell below the review
     threshold. `identity_eval --pairs` shows each labelled pair's levels and probability.
   - Lessons from the same data (2026-10-08), now built into the priors:
     - rooms that differ by exactly one are what "ambientes" on one site and "dormitorios"
       on the other look like, so they are weak evidence (`diff1`), unlike a bigger gap
       (`diff2`);
     - the same flat is often listed at prices more than 12% apart by different agencies,
       so price is weak evidence;
     - sites often report different surface bases (covered vs total) for the same flat;
     - floor and unit, read from the address ("PB B", "5ºD", "2° C") or the page's floor
       attribute, are decisive when both listings name them.
   - In one building, identical flats on different floors look the same: the door identifies
     the building, not the unit. The floor (#231) will make that case decidable.
4. **Thresholds** (`identity/model.py`):

   | Probability | What happens |
   |---|---|
   | ≥ 0.98, with same-basis m² within 3%, no rooms conflict, not a garage/storage unit | linked to one `Property` without review, shown under "Linked automatically" |
   | 0.35 – 0.98 | review queue, with the score and per-feature evidence |
   | < 0.35 | kept separate |

5. **The owner's decisions are constraints.** Confirmed is a must-link; rejected is a
   cannot-link the model never overrides. Rejecting an automatic link splits it at once.
   This amends the human-in-the-loop rule: near-certain pairs are linked by the model, but
   every such link is visible and reversible. Approved with epic #242 (2026-10-06).
6. **In-house, not Splink.** The data is a few thousand live listings. Splink would add
   pandas, DuckDB, Altair and sqlglot to a Django app for a model that fits in a few
   hundred lines, and its unsupervised EM is unstable at this size. What we need most is
   per-pair explanations on the review page and constraints from labels, and both are
   simpler in plain code. If the data grows by orders of magnitude, revisit.
7. Every live listing belongs to a `Property`. Ids stay stable: a cluster keeps the id most
   of its listings already had. Delisted listings keep theirs.
8. **Relists** (PR 3). Agencies take a unit down and publish it again under a new id, which
   resets its age. Listings delisted in the last 180 days stay in the model. Two listings of
   one site are compared only when one ended before the other began (a 2-day tolerance for
   the crawl interval); while both are live, one site means two units (a cannot-link). A
   linked relist continues the old Property, and `identity.market` gives every live listing
   its true market start (the Property's first appearance on any site) and a `relisted`
   flag. The viewer shows both on the card and on the listing page.

## Consequences

- `identity_eval` reports leave-one-out agreement with the owner's real decisions; run it
  after any change to the priors or the thresholds.
- Geocoding (#224) adds a distance feature, and attributes (#231) add floor, disposition
  and bathrooms. Each is a new entry in `compare.COMPARISONS` and `model.PRIORS`.
- The viewer can show one card per Property (#232 PR 2).
