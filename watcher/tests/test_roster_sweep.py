"""Issue #423: `cycle` works through the agency roster by itself and re-checks its own old verdicts.
No live network: the roster, the sites and the clock are all fakes."""
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from watcher.fetch.fetcher import RobotsDisallowed
from watcher.models import Platform, RosterCandidate, SearchCriteria, Site, SiteConfig, SiteHealth
from watcher.services import crawl_lock, roster_queue, roster_sweep, roster_triage
from watcher.services.roster_triage import TriageOutcome, triage_url

from .conftest import FakeResponse, fixture

R = RosterCandidate.Status
NO_ADAPTER = "platform 'other' — no adapter/preset available"
DNS = "fetch error / unreachable — ConnectError: [Errno 11001] getaddrinfo failed"
NOW = timezone.now()


@pytest.fixture(autouse=True)
def _sweep_on(settings):
    """conftest turns it off for every other test."""
    settings.WATCHER = {**settings.WATCHER, "ROSTER_SWEEP_PER_CYCLE": 5}


def _cand(url, reason=NO_ADAPTER, status=R.REJECTED, days=400, **kw):
    kw.setdefault("checks", 1)
    kw.setdefault("engine", roster_sweep.engine_revision())
    return RosterCandidate.objects.create(url=url, reason=reason, status=status,
                                          checked_at=NOW - timedelta(days=days), **kw)


def _outcome(url, bucket, **kw):
    return TriageOutcome(url=url, name=url.split("//")[1], base_url=url, bucket=bucket,
                         **{"platform": Platform.TOKKO, **kw})


class _Fetcher:
    """The run's shared fetcher; each request costs ``cost`` seconds of the fake clock."""
    user_agent, delay = "UA", 5.0

    def __init__(self, routes=None, cost=5):
        self.routes, self.cost, self.now, self.urls, self.closed = routes or {}, cost, 1000.0, [], False

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        self.urls.append(url)
        self.now += self.cost
        body = self.routes.get(url.rstrip("/"))
        return FakeResponse(body) if body is not None else FakeResponse("", status_code=404)

    def close(self):
        self.closed = True


@pytest.fixture
def world(db, monkeypatch):
    """`answers`: url -> outcome, or a function (url, fetcher) -> outcome."""
    w = SimpleNamespace(roster=set(), answers={}, seen=[], fetcher=_Fetcher(), built={})

    def triage(url, fetcher, cmd=None):
        w.seen.append(url)
        answer = w.answers.get(url) or _outcome(url, "rejected", reason=NO_ADAPTER)
        return answer(url, fetcher) if callable(answer) else answer

    def build(**kw):
        w.built.update(kw)
        return w.fetcher
    monkeypatch.setattr(roster_sweep, "fetch_public_list", lambda: set(w.roster))
    monkeypatch.setattr(roster_triage, "triage_url", triage)
    monkeypatch.setattr(roster_triage, "build_fetcher", build)
    monkeypatch.setattr(roster_triage, "_clock", lambda: w.fetcher.now)
    monkeypatch.setattr(roster_triage.subprocess, "run",
                        lambda *a, **k: pytest.fail("an unattended sweep must not post to GitHub"))
    return w


# --- which verdicts are worth another look -------------------------------------------------------

@pytest.mark.parametrize("reason, kind", [
    (roster_triage.UNFINISHED_REASON, "unfinished"),
    (roster_queue.QUEUED_REASON, "unfinished"),
    ("triage stopped at the 90s per-site time limit (slow...)", "unfinished"),     # the button's short cap
    ("triage stopped at the 600s per-site time limit (slow...)", "parsing"),       # ours
    ("robots.txt disallows automated access (apex and www)", "refused"),
    ("HTTP 403 — site blocks automated access", "refused"),
    ("crawl error — RobotsDisallowed: https://x.com/venta", "refused"),
    ("supported + enumerates but an auto-approve gate failed: (note: /venta page 3 -> HTTP 403)", "refused"),
    (DNS, "transient"),
    ("HTTP 503 — site blocks automated access", "transient"),
    ("crawl error — ReadTimeout: timed out", "transient"),
    (NO_ADAPTER, "parsing"),
    ("tokko confirmed but default catalog path 404s (page 1 returned HTTP 404)", "parsing"),
    (roster_sweep.OFF_TARGET + " (40 listings).", "off_target"),
    ("", "parsing"),
])
def test_verdict_kind(reason, kind):
    assert roster_sweep.verdict_kind(reason) == kind


def test_the_reasons_triage_really_writes_are_recognised(monkeypatch):
    """The kinds are read from text, so tie them to the code that writes it."""
    def cmd(error=None, status=200):
        def home(fetcher, site, url):
            if error:
                raise error
            return FakeResponse("<html></html>", status), url, object()
        return SimpleNamespace(_get_homepage=home, _build_adapter=lambda *a: (None, None))
    monkeypatch.setattr(roster_triage, "_try_synthesize", lambda *a: None)

    def kind(c):
        return roster_sweep.verdict_kind(triage_url("https://x.com", None, c).reason)
    assert kind(cmd(RobotsDisallowed("https://x.com"))) == "refused"
    assert kind(cmd(status=403)) == "refused"
    assert kind(cmd(status=502)) == "transient"
    assert kind(cmd(OSError("getaddrinfo failed"))) == "transient"
    assert kind(cmd()) == "parsing"


@pytest.mark.parametrize("reason, kw, days", [
    (NO_ADAPTER, {}, 30),
    (NO_ADAPTER, {"checks": 3}, 120),
    (NO_ADAPTER, {"checks": 50}, 180),                       # capped
    (NO_ADAPTER, {"engine": "older"}, 7),                    # the parsing code changed since
    (NO_ADAPTER, {"engine": "older", "checks": 3}, 28),
    (DNS, {}, 7),
    (DNS, {"engine": "older", "checks": 2}, 14),             # a dead domain does not care about our parser
    (roster_triage.UNFINISHED_REASON, {"checks": 0}, 0),
    (roster_triage.UNFINISHED_REASON, {"checks": 2}, 2),     # a site that keeps killing the run backs off
])
def test_when_a_verdict_is_due_again(db, reason, kw, days):
    cand = _cand("https://x.com", reason, days=0, **kw)
    assert roster_sweep.due_at(cand) == cand.checked_at + timedelta(days=days)


def test_never_due(db):
    human = _cand("https://a.com", decided_at=NOW)
    assert roster_sweep.due_at(human) is None
    assert roster_sweep.due_at(_cand("https://b.com", "HTTP 403 — site blocks automated access")) is None
    assert roster_sweep.due_at(_cand("https://c.com", status=R.APPROVED)) is None


def test_a_row_from_before_the_sweep_counts_from_its_last_change(db):
    cand = RosterCandidate.objects.create(url="https://a.com", status=R.REJECTED, reason=NO_ADAPTER)
    assert roster_sweep.due_at(cand) == cand.updated_at + timedelta(days=7)


def test_the_queue_puts_new_urls_first_then_unfinished_then_the_oldest_verdict(db):
    Site.objects.create(name="off", base_url="https://www.off.com/", platform=Platform.TOKKO, enabled=False)
    _cand("https://off.com")                                  # disabled or taken down: never re-added
    _cand("https://newer.com", days=100)
    _cand("https://older.com", days=300)
    _cand("https://half.com", roster_triage.UNFINISHED_REASON, R.NEEDS_REVIEW, days=5)
    _cand("https://recent.com", days=3)
    _cand("https://human.com", decided_at=NOW)
    due = roster_sweep.queue({"https://off.com", "https://z.com", "https://b.com", "https://older.com"})
    assert due == [("https://b.com", "new"), ("https://z.com", "new"),
                   ("https://half.com", "re-check: unfinished"),
                   ("https://older.com", "re-check: parsing"), ("https://newer.com", "re-check: parsing")]


# --- the sweep -----------------------------------------------------------------------------------

def test_a_sweep_stores_each_outcome_and_makes_progress_every_time(world):
    world.roster = {"https://a.com", "https://b.com", "https://c.com"}
    world.answers = {"https://a.com": _outcome("https://a.com", "approved", listing_count=40, complete=True),
                     "https://b.com": _outcome("https://b.com", "needs_review", reason="gate failed")}
    report = roster_sweep.sweep(limit=2)
    assert (report.enabled, report.review, report.due) == (["https://a.com"], ["https://b.com"], 3)
    assert "2 of 3 due site(s) checked: 1 enabled, 1 need review" in report.line()
    a = RosterCandidate.objects.get(url="https://a.com")
    assert a.site.enabled and (a.status, a.checks, a.engine) == (R.APPROVED, 1, roster_sweep.engine_revision())
    assert world.fetcher.closed
    roster_sweep.sweep(limit=2)
    assert world.seen == ["https://a.com", "https://b.com", "https://c.com"]     # nothing is done twice
    assert roster_sweep.sweep(limit=2).due == 0


def test_a_recheck_never_makes_a_verdict_worse(world):
    _cand("https://a.com", "parse anomaly: 0 cards", R.NEEDS_REVIEW)
    world.answers = {"https://a.com": _outcome("https://a.com", "rejected", reason=DNS)}
    assert roster_sweep.sweep().unchanged == ["https://a.com"]
    a = RosterCandidate.objects.get()
    assert (a.status, a.reason, a.checks) == (R.NEEDS_REVIEW, "parse anomaly: 0 cards", 2)
    assert roster_sweep.queue(set()) == []                    # and it is not asked again tomorrow


def test_an_unfinished_row_has_no_verdict_to_protect(world):
    _cand("https://a.com", roster_triage.UNFINISHED_REASON, R.NEEDS_REVIEW)
    roster_sweep.sweep()
    assert RosterCandidate.objects.get().status == R.REJECTED


def test_a_site_outside_your_barrios_is_parked_until_the_searches_cover_it(world):
    search = SearchCriteria.objects.create(name="vu", neighborhoods=["Villa Urquiza"])
    SearchCriteria.objects.create(name="off", neighborhoods=["Palermo"], enabled=False)
    world.roster = {"https://a.com"}
    world.answers = {"https://a.com": lambda u, f: _outcome(
        u, "approved", listing_count=40, complete=True, neighborhoods=["Palermo", "Recoleta"])}
    assert roster_sweep.sweep().rejected == ["https://a.com"]
    assert not Site.objects.exists()
    assert RosterCandidate.objects.get().reason.startswith(roster_sweep.OFF_TARGET)
    assert roster_sweep.queue(set()) == []
    search.neighborhoods = ["Villa Urquiza", "palermo"]
    search.save()
    assert roster_sweep.sweep().enabled == ["https://a.com"]


@pytest.mark.parametrize("wanted, published, ok", [
    ([["villa urquiza"]], ["Palermo", "Villa Urquiza"], True),
    ([["Villa Urquiza"]], [], True),                 # no barrio published: ingest may infer it
    ([["Villa Urquiza"], []], ["Palermo"], True),    # one search takes any barrio
    ([], ["Palermo"], True),                         # no search yet
    ([["Villa Urquiza"]], ["Palermo"], False),
])
def test_on_target(db, wanted, published, ok):
    for i, names in enumerate(wanted):
        SearchCriteria.objects.create(name=str(i), neighborhoods=names)
    assert roster_sweep._on_target(published, roster_sweep.target_barrios()) is ok


def _slow(requests):
    """A triage that needs that many requests, swallowing errors as the adapters do."""
    def run(url, fetcher):
        try:
            for i in range(requests):
                fetcher.get(f"{url}/{i}")
        except roster_triage.TriageBudgetExceeded:
            pass
        return _outcome(url, "rejected", reason=NO_ADAPTER)
    return run


def test_the_time_budget_defers_a_cut_site_without_counting_it(world):
    world.fetcher.cost = 10
    world.answers = {"https://a.com": _slow(60), "https://b.com": _slow(50)}      # 600 s, then 300 of 500 s
    world.roster = {"https://a.com"}
    old = _cand("https://b.com")
    report = roster_sweep.sweep(budget_seconds=900)
    assert report.rejected == ["https://a.com"] and report.checked == 1
    b = RosterCandidate.objects.get(url="https://b.com")
    assert (b.checks, b.checked_at) == (1, old.checked_at)
    assert roster_sweep.queue(set())[0][0] == "https://b.com"
    assert roster_sweep.sweep(budget_seconds=900).unchanged == [] and world.seen[-1] == "https://b.com"


def test_a_site_that_uses_up_its_own_cap_goes_to_review_and_backs_off(world):
    world.fetcher.cost = 10
    world.roster = {"https://a.com"}
    world.answers = {"https://a.com": _slow(1000)}
    assert roster_sweep.sweep(budget_seconds=900).review == ["https://a.com"]
    assert len(world.fetcher.urls) == roster_sweep.SITE_SECONDS // 10
    assert roster_sweep.due_at(RosterCandidate.objects.get()) > NOW + timedelta(days=29)


def test_a_killed_sweep_has_already_counted_the_site(world):
    def die(url, fetcher):
        raise KeyboardInterrupt
    world.roster, world.answers = {"https://a.com"}, {"https://a.com": die}
    with pytest.raises(KeyboardInterrupt):
        roster_sweep.sweep()
    a = RosterCandidate.objects.get()
    assert (a.reason, a.checks) == (roster_triage.UNFINISHED_REASON, 1) and world.fetcher.closed


def test_one_failure_does_not_stop_the_others_and_leaves_no_half_onboarded_site(world, monkeypatch):
    world.roster = {"https://a.com", "https://b.com"}
    world.answers = {"https://a.com": _outcome("https://a.com", "approved", listing_count=9)}
    real = roster_triage._persist_candidate

    def persist(o, count=True):
        if o.url == "https://a.com":
            raise ValueError("boom")
        return real(o, count)
    monkeypatch.setattr(roster_triage, "_persist_candidate", persist)
    report = roster_sweep.sweep()
    assert report.errors == ["https://a.com ValueError"] and report.rejected == ["https://b.com"]
    assert not Site.objects.exists()


def test_an_unreachable_roster_still_rechecks_known_candidates(world, monkeypatch):
    monkeypatch.setattr(roster_sweep, "fetch_public_list", lambda: 1 / 0)
    _cand("https://a.com")
    report = roster_sweep.sweep()
    assert report.rejected == ["https://a.com"] and "public roster not read (ZeroDivisionError)" in report.line()


def test_the_sweep_only_tightens_the_shared_fetcher(world):
    world.roster = {"https://a.com"}
    roster_sweep.sweep()
    assert world.built == {"timeout": roster_triage.BUDGETED_REQUEST_TIMEOUT,
                           "max_retries": roster_triage.BUDGETED_MAX_RETRIES}    # never the delay or the UA


def test_a_button_check_is_counted_too(db):
    for n in (1, 2):
        roster_triage._persist_candidate(_outcome("https://a.com", "rejected", reason=NO_ADAPTER))
        a = RosterCandidate.objects.get()
        assert (a.checks, a.engine) == (n, roster_sweep.engine_revision()) and a.checked_at


# --- end to end: a real page, the real synthesizer, the real gates ---------------------------------

def test_a_site_rejected_before_the_synthesizer_existed_is_recovered(db, monkeypatch):
    """Oppel was rejected with this very reason on 2026-07-29 (#20) and rescued by hand months later."""
    host = "https://nueva.com.ar"
    fetcher = _Fetcher({host: fixture("oppel_venta.html")})
    monkeypatch.setattr(roster_sweep, "fetch_public_list", lambda: {host})
    monkeypatch.setattr(roster_triage, "build_fetcher", lambda **kw: fetcher)
    monkeypatch.setattr(roster_triage, "_clock", lambda: fetcher.now)
    _cand(host, engine="")
    report = roster_sweep.sweep()
    assert report.enabled == [host], RosterCandidate.objects.get().reason
    site = Site.objects.get()
    assert site.enabled and site.config.selector_origin == SiteConfig.Origin.INDUCED
    assert SiteHealth.objects.get(site=site).probation_runs_left == 3           # its first runs are re-checked


# --- wiring ----------------------------------------------------------------------------------------

@pytest.fixture
def cycle(db, settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "REQUEST_DELAY_SECONDS": 0}
    runs = []

    def fake():
        assert crawl_lock.is_held()
        runs.append(1)
        return roster_sweep.SweepReport(due=0)
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    monkeypatch.setattr(roster_sweep, "sweep", fake)

    def run(*args):
        out = StringIO()
        call_command("cycle", "--no-cloud", *args, stdout=out)
        return out.getvalue(), len(runs)
    return run


def test_cycle_sweeps_last(cycle):
    text, runs = cycle("--trigger", "scheduled")
    assert runs == 1 and text.index("== places") < text.index("== roster") < text.index("cycle complete")


def test_run_now_no_crawl_and_the_setting_skip_it(cycle, settings):
    assert cycle("--trigger", "manual")[1] == 0
    assert cycle("--no-crawl")[1] == 0
    settings.WATCHER = {**settings.WATCHER, "ROSTER_SWEEP_PER_CYCLE": 0}
    assert cycle("--trigger", "scheduled")[1] == 0


def test_the_command_lists_what_is_due_without_checking(world):
    world.roster = {"https://a.com"}
    out = StringIO()
    call_command("sync_roster", "--sweep", "--dry-run", stdout=out)
    assert "DUE https://a.com (new)" in out.getvalue() and "1 site(s) due" in out.getvalue()
    assert world.seen == [] and not RosterCandidate.objects.exists()
    call_command("sync_roster", "--sweep", stdout=out)
    assert world.seen == ["https://a.com"]
    with pytest.raises(CommandError):
        call_command("sync_roster", "--dry-run")
