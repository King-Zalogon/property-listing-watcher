"""One full laptop cycle -- the Task Scheduler target (scheduled_run.bat).

    python manage.py cycle                     # everything
    python manage.py cycle --no-crawl          # just sync + site requests
    python manage.py cycle --no-cloud          # just the crawl (= run_watch)

Steps, each isolated so one failure doesn't stop the rest:
  1. pull   web triage (seen / dismissed / notes) from the cloud copy
  2. sites  process "add a site" requests from the web viewer (live dry-runs)
  3. crawl  run_watch over every enabled site (records a WatchRun)
  4. push   results to the cloud copy the web viewer reads
  5. roster check a few agencies of the public roster (services/roster_sweep; not on Run now)
Cloud steps are skipped (not failed) when PW_SUPABASE_* aren't configured.
Exits non-zero if any step failed, so Task Scheduler shows the run as failed.
"""
import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from watcher import logs
from watcher.cloud import run_requests
from watcher.cloud.client import CloudClient, CloudError, is_configured
from watcher.cloud.site_requests import MAX_PER_CYCLE, MAX_REQUEST_LIMIT, process_site_requests
from watcher.cloud.state import StateLease, publish_snapshot, restore_snapshot
from watcher.cloud.sync import SyncReport, pull, push
from watcher.market import index as market
from watcher.models import WatchRun
from watcher.services import backup, crawl_lock, preflight, roster_sweep, uva
from watcher.services.currency import backfill, backfill_due, mark_backfilled
from watcher.services.run_log import summarize
from watcher.valuation.service import valuation_due


def _short_error(exc, limit=160):
    """'ReadError: [SSL: ...] bad record mac' on one line, cut to ``limit`` characters."""
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class Command(BaseCommand):
    help = "Pull web triage, process site requests, crawl, push results (one scheduled cycle)."

    def add_arguments(self, parser):
        parser.add_argument("--no-crawl", action="store_true", help="Skip run_watch.")
        parser.add_argument("--no-cloud", action="store_true", help="Skip every cloud step.")
        parser.add_argument("--no-requests", action="store_true", help="Skip site requests.")
        parser.add_argument(
            "--shared-state", action="store_true",
            help="Restore and checkpoint the private Supabase crawler database around this cycle.",
        )
        parser.add_argument(
            "--request-limit",
            type=int,
            default=MAX_PER_CYCLE,
            help=(f"Maximum pending site requests to check this cycle (1-{MAX_REQUEST_LIMIT}; "
                  f"default: {MAX_PER_CYCLE})."),
        )
        parser.add_argument("--trigger", choices=WatchRun.Trigger.values, default=WatchRun.Trigger.CLI)

    def handle(self, *args, **opts):
        request_limit = opts["request_limit"]
        if not 1 <= request_limit <= MAX_REQUEST_LIMIT:
            raise CommandError(f"--request-limit must be between 1 and {MAX_REQUEST_LIMIT}.")
        if opts["shared_state"]:
            if not settings.WATCHER.get("SHARED_STATE_ENABLED"):
                raise CommandError(
                    "--shared-state replaces this machine's database with the cloud checkpoint before running, "
                    "wiping anything done here since the last checkpoint. The laptop is the only runner now "
                    "(GitHub Actions is retired): run `cycle` without --shared-state. To use it anyway, set "
                    "PW_SHARED_STATE=1.")
            if opts["no_cloud"]:
                raise CommandError("--shared-state requires Supabase cloud sync; remove --no-cloud.")
            self._handle_shared_state(opts)
            return
        if opts["trigger"] == WatchRun.Trigger.SCHEDULED and preflight.pending():
            self._migrate()
        preflight.require_migrated()
        self._run_cycle(opts)

    def _migrate(self):
        """Only the scheduled run does it: nobody is there to type the command (Issue #427)."""
        try:
            with crawl_lock.hold("database migration", wait=crawl_lock.SCHEDULED_WAIT_SECONDS):
                line = preflight.migrate_unattended()
        except crawl_lock.CrawlBusy as exc:
            raise CommandError(f"{exc} Database migrations are pending: the next scheduled run applies them.") from exc
        if line:
            self.stdout.write(f"== migrate: {line}")
            logs.event("auto_migrate", result=line)

    def _run_cycle(self, opts):
        cloud = not opts["no_cloud"] and is_configured()
        if not opts["no_cloud"] and not cloud:
            self.stdout.write(self.style.WARNING(
                "Cloud not configured (PW_SUPABASE_URL / PW_SUPABASE_SERVICE_KEY): crawl only."))
        failures = []
        client = CloudClient() if cloud else None
        # Only a cycle that crawls can cover a pending run request (Issue #362).
        covers = cloud and not opts["no_crawl"] and opts["trigger"] != WatchRun.Trigger.MANUAL
        started, before = timezone.now(), run_requests.latest_run_id() if covers else None
        try:
            if not opts["no_crawl"] and backup.due():
                # Before anything writes: a run that goes wrong can be undone from this copy (Issue #372).
                self._step("backup", failures, self._backup)
            if cloud:
                self._step("pull", failures, lambda: pull(client, SyncReport()).line())
            self._crawl_steps(opts, cloud, client, failures)
            if not opts["no_crawl"] and valuation_due():
                # Offline (CPU only), before the push so the viewer gets this run's estimates or flags.
                self._step("valuation", failures, self._valuation)
            if not opts["no_crawl"]:
                self._step("places", failures, self._places)       # offline and cheap: nearest subte/parks
            if not opts["no_crawl"] and market.due():
                self._step("market index", failures, self._market_index)   # offline, before the push
            if cloud:
                pushed = self._step("push", failures, lambda: push(client).line())
                # The poller's own cycle (trigger manual) reports on the request it claimed; any other cycle that
                # crawled and pushed fulfils the requests left pending before it started (Issue #362).
                run = WatchRun.objects.filter(id__gt=before).order_by("-id").first() if covers else None
                if pushed is not None and run is not None:
                    self._step("run requests", failures, lambda: self._close_covered(client, started, run))
        finally:
            if client:
                client.close()
        self._roster_step(opts, failures)
        if failures:
            raise CommandError(f"cycle finished with failed step(s): {', '.join(failures)}")
        self.stdout.write(self.style.SUCCESS("cycle complete."))

    def _handle_shared_state(self, opts):
        """Run against the shared checkpoint without ever starting empty.

        Lock ordering is local crawl lock, then the Supabase lease. This keeps
        local commands from replacing the SQLite file while they are crawling,
        and the remote lease serializes laptop and Actions copies.
        """
        from django.conf import settings
        from django.core.management import call_command

        scheduled = opts["trigger"] == WatchRun.Trigger.SCHEDULED
        cycle_error = None
        try:
            with crawl_lock.hold(
                "shared-state cycle",
                wait=crawl_lock.SCHEDULED_WAIT_SECONDS if scheduled else 0,
            ):
                with CloudClient() as client, StateLease(client) as lease:
                    old_check = settings.WATCHER.get("STATE_LEASE_CHECK")
                    settings.WATCHER["STATE_LEASE_CHECK"] = lease.assert_owned
                    try:
                        manifest = restore_snapshot(client, lease)
                        # The runner's checkout database is empty. Restore the
                        # real state first, then apply migrations to that data.
                        call_command("migrate", interactive=False, verbosity=0)
                        preflight.require_migrated()
                        try:
                            self._run_cycle(opts)
                        except Exception as exc:
                            # Persist the run record and any safely completed
                            # request work even when a cycle step reports an
                            # error; then surface that error to Task Scheduler / Actions.
                            cycle_error = exc
                        lease.renew_now()
                        state = publish_snapshot(
                            client, lease, settings.DATABASES["default"]["NAME"],
                            expected_snapshot=manifest["id"],
                        )
                        self.stdout.write(self.style.SUCCESS(
                            f"shared crawler state checkpointed ({state['compressed_bytes']} compressed bytes)."
                        ))
                    finally:
                        if old_check is None:
                            settings.WATCHER.pop("STATE_LEASE_CHECK", None)
                        else:
                            settings.WATCHER["STATE_LEASE_CHECK"] = old_check
        except CloudError as exc:
            raise CommandError(str(exc)) from exc
        except crawl_lock.CrawlBusy as exc:
            raise CommandError(str(exc)) from exc
        if cycle_error:
            raise cycle_error

    def _crawl_steps(self, opts, cloud, client, failures):
        """Site requests + crawl make live requests, so they run under the
        cross-process crawl lock (Issue #58). If a manual crawl is still running
        after the wait, skip them (the next scheduled cycle catches up); pull
        and push touch only the cloud copy and always run."""
        wants_requests = cloud and not opts["no_requests"]
        if opts["no_crawl"] and not wants_requests:
            return
        try:
            scheduled = opts["trigger"] == WatchRun.Trigger.SCHEDULED
            with crawl_lock.hold("cycle", wait=crawl_lock.SCHEDULED_WAIT_SECONDS if scheduled else 0):
                if wants_requests:
                    report = self._step("sites", failures, lambda: process_site_requests(
                        client, limit=opts["request_limit"]))
                    if report and report.processed and not opts["no_crawl"]:
                        # Keep the >=5s politeness gap between the requests' last
                        # fetch and the crawl's first (they use separate fetchers).
                        time.sleep(settings.WATCHER["REQUEST_DELAY_SECONDS"])
                if not opts["no_crawl"]:
                    self._step("crawl", failures, lambda: call_command(
                        "run_watch", "--trigger", opts["trigger"],
                        stdout=self.stdout, stderr=self.stderr))
                    if settings.WATCHER.get("GEOCODE_PER_CYCLE", 0) > 0:
                        time.sleep(settings.WATCHER["REQUEST_DELAY_SECONDS"])   # the shared >=5s gap
                        self._step("geocode", failures, self._geocode)
            if not opts["no_crawl"] and backfill_due():
                self._step("fx history", failures, self._fx_history)
            if not opts["no_crawl"] and uva.due():
                self._step("uva", failures, self._uva)
        except crawl_lock.CrawlBusy as exc:
            self.stdout.write(self.style.WARNING(f"{exc} Skipping site requests and crawl this cycle."))

    def _roster_step(self, opts, failures):
        """Look for new sites (Issue #423) last, once this run's results are out: it must never delay
        them. A site it enables is crawled from the next cycle on."""
        if (opts["no_crawl"] or opts["trigger"] == WatchRun.Trigger.MANUAL
                or settings.WATCHER.get("ROSTER_SWEEP_PER_CYCLE", 0) <= 0):
            return
        try:
            with crawl_lock.hold("roster sweep"):
                time.sleep(settings.WATCHER["REQUEST_DELAY_SECONDS"])   # the shared >=5s gap
                self._step("roster", failures, roster_sweep.sweep)
        except crawl_lock.CrawlBusy as exc:
            self.stdout.write(self.style.WARNING(f"{exc} Skipping the roster sweep this cycle."))

    def _places(self):
        """Nearest subte/train/metrobús/park per located listing (Issue #236); only changed points are redone."""
        from watcher.geo.places import update_all

        return f"{update_all()} listing(s) updated"

    def _market_index(self):
        """The weekly market index per barrio (Issue #234), rebuilt daily for the viewer's Mercado page."""
        rows = market.rebuild()
        return f"{len(rows)} row(s) over {len({r.week_end for r in rows})} week(s)"

    def _valuation(self):
        """Retrain and re-estimate (Issue #233): new listings get an estimate or a "below expected"
        flag without the owner running value_listings. Once a day at most (VALUATION_EVERY_DAYS)."""
        from watcher.valuation.service import run_valuation

        run, estimates = run_valuation()
        shown = "estimates shown" if run.passed else "flags only" if run.flags_shown else "not shown"
        mape = run.metrics.get("mape")
        return f"{run.rows} units, MAPE {mape:.1%}: {shown}; {len(estimates)} listings estimated" if mape is not None \
            else f"{run.rows} units: {run.note or shown}"

    def _fx_history(self):
        """Fill the dated FX table (Issue #244): the first time, then weekly for the days the laptop
        was off. Three requests to a public API, never to an agency site."""
        added = sum(n for *_, n in backfill())
        mark_backfilled()
        return f"{added} day(s) of official/MEP/blue quotes added"

    def _close_covered(self, client, started, run):
        closed = run_requests.close_covered(client, started, summarize(run))
        return f"{closed} pending run request(s) covered by this run" if closed else "no pending run request"

    def _backup(self):
        made = backup.take()
        backup.mark_taken(made)
        return f"{made.path.name} ({backup.human_size(made.size)}); {len(backup.backups())} kept"

    def _uva(self):
        """The UVA index for the viewer's mortgage simulator (Issue #237): one request to the BCRA, once a day,
        after the crawl and never during it. The UVA is optional (the card falls back to USD and pesos), so an
        unreachable source is a warning, not a failed cycle; it is not marked, so the next cycle asks again."""
        try:
            days, added = uva.refresh()
        except Exception as exc:
            logs.event("uva_unavailable", error=f"{type(exc).__name__}: {exc}"[:300])
            return f"UVA not refreshed ({type(exc).__name__}: {str(exc)[:120]}); the stored value stays in use"
        uva.mark_refreshed()
        return f"{added} new UVA day(s) ({days} in the response)"

    def _geocode(self):
        """A few new addresses per cycle (Issue #224); the backfill is geocode_listings."""
        from watcher.geo.geocode import apply_geocodes
        from watcher.management.commands.geocode_listings import geocode_pending

        asked, counts = geocode_pending(settings.WATCHER["GEOCODE_PER_CYCLE"])
        changed = apply_geocodes()
        found = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
        return f"{asked} address(es) looked up{f' ({found})' if found else ''}; {changed} listing(s) located"

    def _step(self, name, failures, fn):
        self.stdout.write(f"== {name}")
        started = time.monotonic()
        try:
            result = fn()
        except Exception as exc:  # isolate steps
            # The error rides in the final message, so a Run now result or the task's log says why (Issue #371).
            failures.append(f"{name} ({_short_error(exc)})")
            self.stdout.write(self.style.ERROR(f"   {name} failed: {type(exc).__name__}: {exc}"))
            logs.event("cycle_step", step=name, ok=False, seconds=round(time.monotonic() - started, 2),
                       error=f"{type(exc).__name__}: {exc}"[:300])
            return None
        logs.event("cycle_step", step=name, ok=True, seconds=round(time.monotonic() - started, 2),
                   result=str(result.line() if hasattr(result, "line") else result or "")[:300])
        if result is not None:
            self.stdout.write(f"   {result.line() if hasattr(result, 'line') else result}")
        return result
