"""Offline coverage report. Only fixed codes and aggregates leave this module."""
import json
import math
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand

from watcher.models import SiteRun

Outcome = SiteRun.Outcome


def classify(row):
    text = f"{row.error} {row.note}".lower()
    if row.outcome == Outcome.SKIPPED:
        return "schedule", "paused"
    if row.outcome == Outcome.OK:
        return "complete", "ok"
    if re.search(r"robots|forbidden|access denied|http (401|403|429)\b", text):
        return "fetch", "access_policy"
    if row.outcome == Outcome.TIMED_OUT:
        return "crawl", "budget"
    if re.search(r"connect|dns|timeout|timed out|unreachable|name resolution|http 5\d\d", text):
        return "fetch", "connectivity"
    if "catalog is empty" in text:
        return "catalog", "empty"
    if re.search(r"no cards|structure changed|layout|selector|not json", text):
        return "parse", "layout"
    if re.search(r"pagination|page ([2-9]|[1-9]\d+)|catalog unseen|between non-empty|api reports", text):
        return "catalog", "pagination"
    metrics = row.quality_metrics
    if metrics.get("invalid_count") or metrics.get("duplicate_count") or "contract" in text:
        return "validate", "data_defect"
    return "unknown", "unknown"


def summarize(host, rows):
    attempts = [r for r in rows if r.outcome != Outcome.SKIPPED]
    ok = [r.run.started_at for r in attempts if r.outcome == Outcome.OK]
    durations = sorted(r.duration_seconds for r in attempts if r.duration_seconds > 0)
    errors = [r.quality_metrics["http_errors"] for r in attempts
              if isinstance(r.quality_metrics.get("http_errors"), int)]
    transfers = [r.quality_metrics["transferred_bytes"] for r in attempts
                 if isinstance(r.quality_metrics.get("transferred_bytes"), int)]
    causes = Counter(classify(r) for r in rows)
    fields = {}
    for key in ("price", "area", "location", "type"):
        missing = total = measured = 0
        for row in attempts:
            metrics = row.quality_metrics
            coverage = metrics.get("parsed_coverage", {}).get(key)
            count = metrics.get("valid_count", row.seen)
            if coverage is None:
                coverage = metrics.get(f"{key}_coverage")
                count -= metrics.get("duplicate_count", 0)
            else:
                count += metrics.get("invalid_count", 0)
            if isinstance(coverage, (int, float)) and 0 <= coverage <= 1 and count > 0:
                measured += 1
                total += count
                missing += round(count * (1 - coverage))
        fields[key] = {"missing": missing, "rows": total, "runs": measured}

    return {
        "host": host, "attempts": len(attempts), "skipped": len(rows) - len(attempts),
        "incomplete": len(attempts) - len(ok),
        "incomplete_share": (len(attempts) - len(ok)) / len(attempts) if attempts else None,
        "last_success": max(ok).isoformat() if ok else None,
        "requests": sum(r.requests_attempted for r in attempts),
        "retries": sum(r.retry_count for r in attempts),
        "http_errors": sum(errors) if errors else None, "http_runs": len(errors),
        "transferred_bytes": sum(transfers) if transfers else None, "transfer_runs": len(transfers),
        "validated_pages": sum(r.quality_metrics.get("validated_pages", 0) for r in attempts),
        "duration_runs": len(durations),
        **{f"p{p}_seconds": durations[math.ceil(p * len(durations) / 100) - 1] if durations else None
           for p in (50, 95)},
        "causes": [{"phase": phase, "reason": reason, "runs": n}
                   for (phase, reason), n in causes.most_common()],
        "fields": fields,
    }


class Command(BaseCommand):
    help = "Rank hosts by unsuccessful crawls and missing fields. Outputs JSON."

    def add_arguments(self, parser):
        parser.add_argument("--redact", action="store_true", help="Replace hosts with report-local labels.")

    def handle(self, *args, **options):
        groups = defaultdict(list)
        query = SiteRun.objects.select_related("site", "run").only(
            "site__base_url", "run__started_at", "outcome", "seen", "duration_seconds",
            "requests_attempted", "retry_count", "error", "note", "quality_metrics",
        )
        for row in query.order_by("id").iterator():
            try:
                host = urlsplit(row.site.base_url).hostname if row.site else None
            except ValueError:
                host = None
            groups[host or "unknown"].append(row)
        report = [summarize(host, rows) for host, rows in groups.items()]
        report.sort(key=lambda r: (-r["incomplete"], -sum(f["missing"] for f in r["fields"].values()), r["host"]))
        if options["redact"]:
            for i, item in enumerate(report, 1):
                if item["host"] != "unknown":
                    item["host"] = f"host-{i}"
        self.stdout.write(json.dumps(report, indent=2))
