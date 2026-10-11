"""Check the laptop's cloud setup and say exactly what to fix.

    python manage.py cloud_check

Verifies PW_SUPABASE_URL / PW_SUPABASE_SERVICE_KEY / PW_VIEWER_EMAILS, that
the key really is a service_role key, that Supabase answers, that every
table from supabase/migrations exists, and when the last push happened.
"""
import base64
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, CloudError

TABLES = (
    "feedback", "feedback_events", "feedback_issues",
    "viewers", "sites", "listings", "price_points", "triage", "runs", "site_requests",
    "sync_meta", "config_proposals", "search_criteria", "run_requests",
    "crawler_state_meta", "crawler_state_snapshots", "crawler_state_chunks",
)


def _jwt_role(key):
    try:
        payload = key.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("role")
    except (IndexError, ValueError):
        return None


# Supabase free tier: 500 MB of database (Issue #166). Warn well before it, so there is time to prune.
FREE_TIER_DB_BYTES = 500 * 1024 * 1024
USAGE_WARN_FRACTION = 0.8


def _mb(n):
    return f"{n / (1024 * 1024):.0f} MB"


class Command(BaseCommand):
    help = "Diagnose the cloud (Supabase) configuration used by cloud_sync / cycle."

    def handle(self, *args, **opts):
        cfg = settings.WATCHER
        problems = []

        def ok(msg):
            self.stdout.write(self.style.SUCCESS(f"  ok   {msg}"))

        def bad(msg, fix):
            problems.append(msg)
            self.stdout.write(self.style.ERROR(f"  FAIL {msg}\n       -> {fix}"))

        from watcher.version import label
        ok(f"app version {label()}")
        url, key = cfg.get("SUPABASE_URL"), cfg.get("SUPABASE_SERVICE_KEY")
        if not url:
            bad("PW_SUPABASE_URL is not set", "Supabase -> Project Settings -> API -> Project URL, into .env")
        else:
            ok(f"PW_SUPABASE_URL = {url}")
        role = _jwt_role(key) if key else None
        if not key:
            bad("PW_SUPABASE_SERVICE_KEY is not set",
                "Supabase -> Project Settings -> API Keys -> secret (or legacy service_role) key, into .env")
        elif key.startswith("sb_publishable_"):
            bad("PW_SUPABASE_SERVICE_KEY is a publishable key",
                "use the secret key (sb_secret_...), not the publishable one")
        elif key.startswith("sb_secret_"):
            ok("PW_SUPABASE_SERVICE_KEY is a secret key")
        elif role != "service_role":
            bad(f"PW_SUPABASE_SERVICE_KEY has role '{role}', not service_role",
                "use the service_role (secret) key, not the anon key")
        else:
            ok("PW_SUPABASE_SERVICE_KEY is a service_role key")
        if cfg.get("VIEWER_EMAILS"):
            ok(f"PW_VIEWER_EMAILS = {', '.join(cfg['VIEWER_EMAILS'])}")
        else:
            bad("PW_VIEWER_EMAILS is empty (nobody could read the web viewer)",
                "add the e-mail you sign in with, e.g. PW_VIEWER_EMAILS=you@gmail.com")

        if settings.SECRET_KEY == settings.DEV_SECRET_KEY:
            self.stdout.write(self.style.WARNING(
                "  warn PW_SECRET_KEY is not set: Django uses the public development key (fine while only you "
                "use this laptop).\n       -> before inviting anyone: put PW_SECRET_KEY=<random text> in .env "
                "(python -c \"import secrets; print(secrets.token_urlsafe(50))\")"))
        else:
            ok("PW_SECRET_KEY is set")

        if url and key:
            try:
                with CloudClient() as client:
                    for table in TABLES:
                        client.select(table, {"select": "*", "limit": "1"})
                    ok("Supabase reachable; all tables present")
                    meta = client.select("sync_meta", {"key": "eq.last_push_at"})
                    if meta:
                        ok(f"last push: {meta[0]['value']}")
                    else:
                        self.stdout.write(
                            "  --   never pushed yet: seed the checkpoint, then run "
                            "`python manage.py cycle --shared-state`"
                        )
                    polled = client.select("sync_meta", {"key": "eq.last_poll_at"})
                    if polled:
                        ok(f"'Run now' poller last checked in: {polled[0]['value']}")
                    else:
                        self.stdout.write("  --   the web 'Run now' button needs the poller: schedule "
                                          "scheduled_poll.bat (see docs/SETUP_CLOUD.md)")
                    state = client.select("crawler_state_meta", {
                        "select": "current_snapshot", "id": "eq.1",
                    })
                    if state and state[0]["current_snapshot"]:
                        ok("private crawler-state checkpoint is initialized")
                    else:
                        self.stdout.write(
                            "  --   private checkpoint not seeded: run `python manage.py cloud_state seed` "
                            "before shared-state cycles"
                        )
                    self._usage(client, ok)
            except CloudError as exc:
                hint = ("apply the SQL in supabase/migrations (GitHub Action 'Supabase migrations' "
                        "or the Supabase SQL editor)") if "404" in str(exc) or "PGRST205" in str(exc) \
                    else "check the URL/key and your network"
                bad(f"Supabase request failed: {exc}", hint)
            except Exception as exc:
                bad(f"Supabase unreachable: {type(exc).__name__}: {exc}", "check PW_SUPABASE_URL and your network")

        if problems:
            raise CommandError(f"{len(problems)} problem(s); see above. Setup guide: docs/SETUP_CLOUD.md")
        self.stdout.write(self.style.SUCCESS("Cloud setup looks good."))

    def _usage(self, client, ok):
        """Database size against the free tier (``cloud_usage()``, service-only; Issue #166)."""
        try:
            usage = client.rpc("cloud_usage") or {}
        except CloudError:
            self.stdout.write("  --   database size unknown: apply the latest supabase/migrations to see it here")
            return
        size = int(usage.get("database_bytes") or 0)
        biggest = ", ".join(f"{t['table']} {_mb(int(t['bytes']))}" for t in (usage.get("tables") or [])[:3])
        line = f"database {_mb(size)} of {_mb(FREE_TIER_DB_BYTES)} (free tier)"
        if biggest:
            line += f"; largest: {biggest}"
        if size >= USAGE_WARN_FRACTION * FREE_TIER_DB_BYTES:
            self.stdout.write(self.style.WARNING(
                f"  warn {line}\n       -> over {USAGE_WARN_FRACTION:.0%} of the free tier: look at the largest tables "
                "above and plan pruning or an upgrade (docs/MULTI_USER.md)"))
        else:
            ok(line)
