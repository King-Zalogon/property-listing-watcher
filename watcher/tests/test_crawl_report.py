import json
from io import StringIO

import pytest
from django.core.management import call_command

from watcher.models import Site, SiteRun, WatchRun

pytestmark = pytest.mark.django_db


def report(*args):
    out = StringIO()
    call_command("crawl_report", *args, stdout=out)
    return json.loads(out.getvalue())


def test_coverage_and_redaction():
    assert report() == []
    site = Site.objects.create(name="secret", base_url="https://user:secret@private.test/path?q=secret")
    run = WatchRun.objects.create()
    SiteRun.objects.create(run=run, outcome="skipped", site_name="secret")
    SiteRun.objects.create(run=run, site=site, outcome="ok", duration_seconds=2, requests_attempted=3,
                           quality_metrics={"valid_count": 3, "duplicate_count": 1, "area_coverage": .5, "http_errors": 0})
    SiteRun.objects.create(run=WatchRun.objects.create(), site=site, outcome="failed", duration_seconds=8,
                           requests_attempted=2, retry_count=1, error="secret", last_progress="secret",
                           quality_metrics={"invalid_count": 1, "valid_count": 1, "parsed_coverage": {"price": .5}})
    assert report()[0]["host"] == "private.test"
    rows = report("--redact")
    assert "secret" not in str(rows) and "private" not in str(rows)
    first, unknown = rows
    assert first["last_success"] == run.started_at.isoformat()
    assert first["incomplete_share"] == .5 and first["attempts"] == 2
    assert (first["requests"], first["retries"], first["http_errors"], first["http_runs"]) == (5, 1, 0, 1)
    assert (first["p50_seconds"], first["p95_seconds"]) == (2, 8)
    assert first["fields"]["price"] == first["fields"]["area"] == {"missing": 1, "rows": 2, "runs": 1}
    assert first["fields"]["location"]["rows"] == 0
    assert unknown["host"] == "unknown" and unknown["skipped"] == 1
    assert unknown["incomplete_share"] is unknown["p95_seconds"] is unknown["http_errors"] is None


def test_causes_are_not_inferred_from_zero_seen():
    for note in ["robots.txt", "HTTP 403", "connect timeout", "catalog is empty", "no cards",
                 "rest of the catalog unseen", "item contract", "unspecified"]:
        SiteRun.objects.create(run=WatchRun.objects.create(), outcome="failed", note=note)
    causes = report()[0]["causes"]
    assert {c["reason"] for c in causes} == {"access_policy", "connectivity", "empty", "layout",
                                            "pagination", "data_defect", "unknown"}
    assert causes[0] == {"phase": "fetch", "reason": "access_policy", "runs": 2}
