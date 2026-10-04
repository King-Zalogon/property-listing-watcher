"""Replacement-config proposals (services/config_repair) in the web viewer.

The laptop pushes its recent proposals; the viewer may record "apply" or
"dismiss" on a pending one; the next cycle's pull step acts on that decision
(before crawling, so an applied config is used in the same run) and writes
the new status back. The web never changes a config itself.
"""
from datetime import timedelta

from django.utils import timezone

from ..models import ConfigProposal
from ..services.config_repair import apply_proposal, dismiss_proposal

PUSH_WINDOW = timedelta(days=60)


def _base(p):
    return {"id": p.id, "site_id": p.site_id, "listings": p.listings, "with_price": p.with_price,
            "known": p.known, "found_again": p.found_again, "complete": p.complete,
            "status": p.status, "created_at": p.created_at.isoformat()}


def push_proposals(client):
    """Upsert recent proposals. Pending rows leave a web decision alone;
    decided rows clear it (the laptop has acted)."""
    recent = ConfigProposal.objects.filter(created_at__gte=timezone.now() - PUSH_WINDOW)
    pending = [_base(p) for p in recent if p.status == ConfigProposal.Status.PENDING]
    decided = [{**_base(p), "decision": None,
                "decided_at": p.decided_at.isoformat() if p.decided_at else None}
               for p in recent if p.status != ConfigProposal.Status.PENDING]
    return client.upsert("config_proposals", pending) + client.upsert("config_proposals", decided)


def pull_proposal_decisions(client):
    """Apply / dismiss what the user decided on the web; returns messages."""
    rows = client.select("config_proposals", {"status": "eq.pending", "decision": "not.is.null",
                                              "select": "id,decision"})
    done = []
    for row in rows:
        p = ConfigProposal.objects.filter(pk=row["id"]).select_related("site").first()
        if p is None:
            continue
        if p.status == ConfigProposal.Status.PENDING:
            msg = apply_proposal(p) if row["decision"] == "apply" else dismiss_proposal(p)
            done.append(f"{msg} (from the web)")
        client.update("config_proposals", {"id": f"eq.{p.id}"},
                      {"status": p.status, "decision": None,
                       "decided_at": p.decided_at.isoformat() if p.decided_at else None})
    return done
