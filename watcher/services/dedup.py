"""Cross-site duplicate detection: thin entry points over ``watcher.identity`` (Issue #232).

The rule-based matcher that lived here (same block key + m2 within 2 + type + rooms)
became the blocking and hard rules of a probabilistic model; see
``watcher/identity`` and docs/adr/0001-property-identity.md.
"""
from ..identity.resolve import resolve


def find_duplicate_candidates():
    """Resolve identities; return the (listing_a, listing_b) pairs newly queued for review."""
    return resolve().new_pending


def reject_stale_pending_flags():
    """Resolve identities; return the machine flags dropped as stale or unlikely."""
    return resolve().rejected
