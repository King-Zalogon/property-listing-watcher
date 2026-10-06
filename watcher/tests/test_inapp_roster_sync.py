"""Prompt #24: in-app roster sync — triage service, sync trigger, needs-review UI,
table-overflow fix. No live network / GitHub calls (all seams mocked)."""
import types

import pytest

from watcher.models import Platform, RosterCandidate, Site, SiteConfig
from watcher.services import manual_sync, roster_triage
from watcher.services.roster_triage import (
    TriageOutcome,
    reject_candidate,
    sync_roster,
    triage_url,
)


def _outcome(url, bucket, **kw):
    return TriageOutcome(url=url, name=url.split("//")[1], base_url=url, bucket=bucket, **kw)


# --- Part A: matches table overflow fix (CSS/layout) ------------------------

def test_matches_page_opts_into_wide_layout(admin_client, db):
    body = admin_client.get("/").content.decode()
    assert 'id="main-content"' in body and 'class="wide"' in body
    assert "main.wide { max-width:1520px; }" in body          # uses desktop width
    assert "main.wide th { white-space:normal; }" in body     # headers may wrap


def test_table_wrap_keeps_mobile_scroll(admin_client, db):
    # The mobile/narrow scroll behaviour must remain untouched.
    assert ".table-wrap { overflow-x:auto;" in admin_client.get("/").content.decode()


def test_sites_and_duplicates_not_widened(admin_client, db):
    # No regression: other table pages keep the 1120 reading width (no wide class).
    assert 'class="wide"' not in admin_client.get("/sites/").content.decode()
    assert 'class="wide"' not in admin_client.get("/duplicates/").content.decode()


# --- Part B: triage bucketing (triage_url with a fake cmd, no network) ------

class _FakeCmd:
    """Stands in for the add_site Command: feeds triage_url a homepage + adapter."""
    def __init__(self, *, resp, adapter=None, override=None, failures=None):
        self._resp, self._adapter, self._override = resp, adapter, override
        self._failures = failures or []

    def _get_homepage(self, fetcher, site, base_url):
        site.base_url = base_url
        return self._resp, base_url, object()

    def _build_adapter(self, site, client, platform, spec, html):
        return self._adapter, self._override

    def _gate_failures(self, platform, result, base_url=""):
        return self._failures


class _Resp:
    def __init__(self, text="", status_code=200):
        self.text, self.status_code = text, status_code


class _Result:
    def __init__(self, listings, complete=True, anomaly=False, note=""):
        self.listings, self.complete, self.anomaly, self.note = listings, complete, anomaly, note


class _Adapter:
    def __init__(self, result):
        self._r = result
    def crawl(self):
        return self._r


def _pl(nb="Belgrano"):
    return types.SimpleNamespace(neighborhood=nb)


@pytest.fixture
def patch_detect(monkeypatch):
    def _apply(platform, spec=None):
        monkeypatch.setattr(roster_triage, "detect_platform", lambda html: platform)
        origin = SiteConfig.Origin.PRESET if spec is not None else None
        monkeypatch.setattr(roster_triage, "resolve_onboarding_spec",
                            lambda site, detected, hint=None: (spec, origin))
    return _apply


def test_triage_approves_supported_site_with_listings(patch_detect):
    patch_detect(Platform.TOKKO)
    cmd = _FakeCmd(resp=_Resp("<html>ok</html>"),
                   adapter=_Adapter(_Result([_pl("Villa Urquiza")] * 5)))
    o = triage_url("https://good.com", fetcher=None, cmd=cmd)
    assert o.bucket == "approved" and o.listing_count == 5 and o.platform == Platform.TOKKO


@pytest.mark.django_db
def test_roster_triage_uses_and_persists_manual_spec_over_platform_fingerprint(monkeypatch):
    from watcher.management.commands.add_site import Command as AddSiteCommand
    from watcher.platforms.site_specs import spec_for_host

    host = "guimatpropiedades.com.ar"
    monkeypatch.setattr(roster_triage, "detect_platform", lambda html: Platform.TOKKO)
    cmd = _FakeCmd(resp=_Resp("<html>tokko fingerprint</html>"),
                   adapter=_Adapter(_Result([_pl("Villa Urquiza")] * 5)))

    outcome = triage_url(f"https://{host}", fetcher=None, cmd=cmd)

    assert outcome.bucket == "approved" and outcome.platform == Platform.OTHER
    assert outcome.spec_origin == SiteConfig.Origin.MANUAL
    assert outcome.spec == spec_for_host(host)
    site = roster_triage._onboard(outcome, AddSiteCommand())
    config = SiteConfig.objects.get(site=site)
    assert site.platform == Platform.OTHER
    assert config.selector_origin == SiteConfig.Origin.MANUAL
    assert config.spec == spec_for_host(host)


def test_triage_rejects_unknown_platform(patch_detect):
    patch_detect(Platform.OTHER)
    cmd = _FakeCmd(resp=_Resp("<html>no markers</html>"), adapter=None)
    o = triage_url("https://x.com", fetcher=None, cmd=cmd)
    assert o.bucket == "rejected" and "no adapter" in o.reason


def test_triage_reviews_jsonld_structured_path(patch_detect):
    patch_detect(Platform.OTHER)
    cmd = _FakeCmd(resp=_Resp('<script type="application/ld+json">{}</script>'), adapter=None)
    o = triage_url("https://x.com", fetcher=None, cmd=cmd)
    assert o.bucket == "needs_review" and "JSON-LD" in o.reason


def test_triage_reviews_anomaly_and_catalog_404(patch_detect):
    patch_detect(Platform.TOKKO)
    anom = _FakeCmd(resp=_Resp("<html/>"), adapter=_Adapter(_Result([], complete=False, anomaly=True, note="no cards")))
    assert triage_url("https://a.com", None, anom).bucket == "needs_review"
    p404 = _FakeCmd(resp=_Resp("<html/>"), adapter=_Adapter(_Result([], complete=False, note="page 1 returned HTTP 404")))
    o = triage_url("https://b.com", None, p404)
    assert o.bucket == "needs_review" and "404" in o.reason


def test_triage_rejects_http_error(patch_detect):
    patch_detect(Platform.TOKKO)
    cmd = _FakeCmd(resp=_Resp("", status_code=403))
    o = triage_url("https://x.com", None, cmd)
    assert o.bucket == "rejected" and "403" in o.reason


# --- Part B: sync_roster orchestration (triage mocked) ----------------------

@pytest.fixture
def no_net(monkeypatch):
    monkeypatch.setattr(roster_triage, "build_fetcher", lambda: types.SimpleNamespace(close=lambda: None))


def test_sync_roster_persists_each_bucket_and_enables_approved(db, no_net, monkeypatch):
    logged = []
    monkeypatch.setattr(roster_triage, "log_rejections_to_github",
                        lambda cands, **k: (logged.extend(cands), len(cands))[1])
    canned = {
        "https://a.com": _outcome("https://a.com", "approved", platform=Platform.TOKKO,
                                  listing_count=40, complete=True, sample_neighborhoods=["Belgrano"]),
        "https://b.com": _outcome("https://b.com", "rejected", platform=Platform.OTHER,
                                  reason="platform 'other' — no adapter/preset available"),
        "https://c.com": _outcome("https://c.com", "needs_review", platform=Platform.TOKKO,
                                  listing_count=0, reason="catalog path 404s"),
    }
    monkeypatch.setattr(roster_triage, "triage_url", lambda url, fetcher, cmd=None: canned[url])

    summary = sync_roster(urls=list(canned))

    assert summary["approved"] == 1 and summary["rejected"] == 1 and summary["needs_review"] == 1
    assert RosterCandidate.objects.count() == 3
    appr = RosterCandidate.objects.get(url="https://a.com")
    assert appr.status == "approved" and appr.site is not None
    site = Site.objects.get(base_url="https://a.com")
    assert site.enabled is True                              # auto-approved -> enabled Site
    assert [c.url for c in logged] == ["https://b.com"]      # only the rejected one logged


def test_sync_roster_skips_known_sites_and_candidates(db, no_net, monkeypatch):
    Site.objects.create(name="known", base_url="https://known.com", platform=Platform.TOKKO)
    RosterCandidate.objects.create(url="https://seen.com", status="rejected", reason="x")
    monkeypatch.setattr(roster_triage, "fetch_public_list",
                        lambda: {"https://known.com", "https://seen.com", "https://fresh.com"})
    monkeypatch.setattr(roster_triage, "log_rejections_to_github", lambda cands, **k: 0)
    seen = []
    monkeypatch.setattr(roster_triage, "triage_url",
                        lambda url, fetcher, cmd=None: seen.append(url) or _outcome(url, "rejected", reason="r"))
    sync_roster()
    assert seen == ["https://fresh.com"]                     # known site + known candidate skipped


# --- Part D: GitHub logging from a reject (subprocess mocked) ----------------

def test_reject_candidate_logs_to_issue20(db, monkeypatch):
    calls = []
    monkeypatch.setattr(roster_triage.subprocess, "run",
                        lambda *a, **k: calls.append(a[0]) or types.SimpleNamespace(returncode=0, stdout="", stderr=""))
    c = RosterCandidate.objects.create(url="https://x.com", status="needs_review", reason="orig")
    ok, _ = reject_candidate(c, reason="user says no")
    c.refresh_from_db()
    assert ok and c.status == "rejected" and c.reason == "user says no" and c.logged_to_github is True
    assert calls and calls[0][:3] == ["gh", "issue", "comment"]


def test_github_logging_is_best_effort(db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("gh missing")
    monkeypatch.setattr(roster_triage.subprocess, "run", boom)
    c = RosterCandidate.objects.create(url="https://x.com", status="rejected", reason="r")
    # Must not raise; returns 0 and leaves logged_to_github False.
    assert roster_triage.log_rejections_to_github([c]) == 0
    c.refresh_from_db()
    assert c.logged_to_github is False


# --- Part B/C: views (sync trigger + needs-review list/actions) -------------

def test_sync_view_requires_login(client, db):
    r = client.post("/sites/sync/")
    assert r.status_code == 302 and "/admin/login/" in r["Location"]


def test_sync_view_triggers_and_redirects_to_candidates(admin_client, db, monkeypatch):
    monkeypatch.setattr(manual_sync, "sync_now",
                        lambda: manual_sync.SyncResult(ok=True, message="Checked 1 new candidate(s)"))
    r = admin_client.post("/sites/sync/")
    assert r.status_code == 302 and r["Location"].endswith("/candidates/")


def test_manual_sync_in_progress_guard():
    manual_sync._lock.acquire()
    try:
        res = manual_sync.sync_now()
        assert res.ok is False and "already in progress" in res.message
    finally:
        manual_sync._lock.release()


def test_candidates_requires_login(client, db):
    assert client.get("/candidates/").status_code == 302


def test_candidates_list_renders_pending(admin_client, db):
    RosterCandidate.objects.create(url="https://beit.com.ar", status="needs_review",
                                   platform="tokko", reason="2nd theme / JS",
                                   listing_count=0, sample_neighborhoods=["Belgrano"])
    body = admin_client.get("/candidates/").content.decode()
    assert "beit.com.ar" in body and "2nd theme" in body and "Approve" in body and "Reject" in body


def test_candidate_approve_action(admin_client, db, monkeypatch):
    from watcher import views
    c = RosterCandidate.objects.create(url="https://x.com", status="needs_review")
    monkeypatch.setattr(views.manual_sync, "approve_now", lambda pk: (True, "onboarded"))
    r = admin_client.post("/candidates/", {"candidate_id": c.pk, "action": "approve"})
    assert r.status_code == 302 and r["Location"].endswith("/candidates/")


def test_candidate_reject_action_passes_reason(admin_client, db, monkeypatch):
    from watcher import views
    c = RosterCandidate.objects.create(url="https://x.com", status="needs_review")
    captured = {}
    monkeypatch.setattr(views, "reject_candidate",
                        lambda cand, reason="": captured.update(reason=reason) or (True, "rejected"))
    r = admin_client.post("/candidates/", {"candidate_id": c.pk, "action": "reject", "reason": "nope"})
    assert r.status_code == 302 and captured["reason"] == "nope"


# --- Issue #47: time-boxed sync, every click makes progress ------------------

class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class _SlowInner:
    """Stands in for the shared Fetcher: each request costs `cost` fake seconds."""
    user_agent, delay = "UA", 5.0

    def __init__(self, clock, cost):
        self.clock, self.cost, self.urls = clock, cost, []

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        self.urls.append(url)
        self.clock.t += self.cost
        return _Resp("<html/>")

    def close(self):
        pass


def _fake_triage(pages):
    """Triage that crawls pages[url] requests, swallowing errors like adapters do."""
    def triage(url, fetcher, cmd=None):
        for i in range(pages[url]):
            try:
                fetcher.get(f"{url}/p{i}")
            except Exception:
                break
        return _outcome(url, "rejected", platform=Platform.OTHER, reason="no adapter")
    return triage


@pytest.fixture
def slow_net(monkeypatch):
    clock = _Clock()
    inner = _SlowInner(clock, cost=10)
    built = {}

    def build(**kw):
        built.update(kw)
        return inner
    monkeypatch.setattr(roster_triage, "_clock", clock)
    monkeypatch.setattr(roster_triage, "build_fetcher", build)
    monkeypatch.setattr(roster_triage, "log_rejections_to_github", lambda cands, **k: len(cands))
    return types.SimpleNamespace(clock=clock, inner=inner, built=built)


def test_slow_candidate_is_capped_and_cannot_stall_later_ones(db, slow_net, monkeypatch):
    # a.com needs 100 requests x 10s: before #47 it alone outlasted the 300s
    # subprocess timeout, was never saved, and every click retried it first.
    pages = {"https://a.com": 100, "https://b.com": 2, "https://c.com": 2}
    monkeypatch.setattr(roster_triage, "triage_url", _fake_triage(pages))

    summary = sync_roster(urls=list(pages), budget_seconds=180)

    a = RosterCandidate.objects.get(url="https://a.com")
    assert a.status == "needs_review" and "per-site time limit" in a.reason
    assert RosterCandidate.objects.get(url="https://b.com").status == "rejected"
    assert RosterCandidate.objects.get(url="https://c.com").status == "rejected"
    assert summary["processed"] == 3 and summary["stopped_early"] is False
    # a.com stopped at its 90s cap: 9 requests, the 10th refused before the network.
    assert len([u for u in slow_net.inner.urls if u.startswith("https://a.com")]) == 9


def test_run_budget_stops_between_candidates_and_defers_the_cut_one(db, slow_net, monkeypatch):
    monkeypatch.setattr(roster_triage, "fetch_public_list",
                        lambda: {"https://a.com", "https://b.com", "https://c.com"})
    pages = {"https://a.com": 7, "https://b.com": 7, "https://c.com": 1}   # 70s each
    monkeypatch.setattr(roster_triage, "triage_url", _fake_triage(pages))
    out = []

    summary = sync_roster(budget_seconds=120, stdout=types.SimpleNamespace(write=out.append))

    # a.com finished; b.com hit the run's 120s budget (not its own cap), so it
    # isn't saved and runs first on the next click.
    assert list(RosterCandidate.objects.values_list("url", flat=True)) == ["https://a.com"]
    assert summary["processed"] == 1 and summary["total_new"] == 3
    assert summary["stopped_early"] is True and summary["github_logged"] == 1
    assert out[-1].startswith("SUMMARY processed=1 total_new=3") and out[-1].endswith("stopped_early=1")

    seen = []
    monkeypatch.setattr(roster_triage, "triage_url",
                        lambda url, fetcher, cmd=None: seen.append(url) or _outcome(url, "rejected", reason="r"))
    sync_roster(budget_seconds=120)
    assert seen == ["https://b.com", "https://c.com"]         # the next click makes progress


def test_killed_run_leaves_an_unfinished_row_so_the_next_click_moves_on(db, no_net, monkeypatch):
    monkeypatch.setattr(roster_triage, "fetch_public_list", lambda: {"https://a.com", "https://b.com"})
    monkeypatch.setattr(roster_triage, "log_rejections_to_github", lambda cands, **k: 0)

    def killed(url, fetcher, cmd=None):
        raise KeyboardInterrupt  # the subprocess timeout kills the run mid-triage
    monkeypatch.setattr(roster_triage, "triage_url", killed)
    with pytest.raises(KeyboardInterrupt):
        sync_roster()
    a = RosterCandidate.objects.get(url="https://a.com")
    assert a.status == "needs_review" and a.reason == roster_triage.UNFINISHED_REASON

    seen = []
    monkeypatch.setattr(roster_triage, "triage_url",
                        lambda url, fetcher, cmd=None: seen.append(url) or _outcome(url, "rejected", reason="r"))
    sync_roster()
    assert seen == ["https://b.com"]


def test_retriage_of_existing_row_keeps_its_data_until_replaced(db, slow_net, monkeypatch):
    RosterCandidate.objects.create(url="https://b.com", status="needs_review", reason="2nd theme")
    monkeypatch.setattr(roster_triage, "triage_url",
                        _fake_triage({"https://a.com": 1, "https://b.com": 20}))
    # Budget smaller than one candidate's cap: b.com is cut by the run budget.
    sync_roster(urls=["https://a.com", "https://b.com"], budget_seconds=50)
    assert RosterCandidate.objects.get(url="https://b.com").reason == "2nd theme"


def test_first_candidate_of_a_run_is_never_deferred(db, slow_net, monkeypatch):
    monkeypatch.setattr(roster_triage, "triage_url", _fake_triage({"https://a.com": 20}))
    summary = sync_roster(urls=["https://a.com"], budget_seconds=50)
    assert summary["processed"] == 1
    assert "per-site time limit" in RosterCandidate.objects.get(url="https://a.com").reason


def test_budgeted_sync_keeps_politeness_guardrails(db, slow_net, monkeypatch, settings):
    monkeypatch.setattr(roster_triage, "triage_url", _fake_triage({"https://a.com": 1}))
    sync_roster(urls=["https://a.com"], budget_seconds=180)
    # Only per-request cost is tightened; delay + User-Agent come from settings.
    assert slow_net.built == {"timeout": roster_triage.BUDGETED_REQUEST_TIMEOUT,
                              "max_retries": roster_triage.BUDGETED_MAX_RETRIES}
    from watcher.fetch.fetcher import build_fetcher
    f = build_fetcher(timeout=15.0, max_retries=2)
    try:
        assert f.delay == settings.WATCHER["REQUEST_DELAY_SECONDS"] >= 5
        assert f.user_agent == settings.WATCHER["USER_AGENT"]
    finally:
        f.close()


def test_budget_fetcher_throttles_and_checks_robots_through_the_shared_fetcher(monkeypatch):
    import httpx

    from watcher.fetch import fetcher as fetch_mod
    from watcher.fetch.fetcher import Fetcher, RobotsDisallowed, SiteClient

    requested, sleeps = [], []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        return httpx.Response(200, text="ok")
    inner = Fetcher("UA", delay_seconds=5.0)
    inner._client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(fetch_mod.time, "sleep", sleeps.append)
    bf = roster_triage._BudgetFetcher(inner)
    bf.start(roster_triage._clock() + 60)

    client = SiteClient(bf, Site(name="x", base_url="https://x.com", platform=Platform.OTHER))
    client.get("https://x.com/")
    with pytest.raises(RobotsDisallowed):
        client.get("https://x.com/private")
    assert requested == ["https://x.com/robots.txt", "https://x.com/"]   # robots first
    assert sleeps and all(s > 4 for s in sleeps)              # the >=5s throttle still applies
    inner.close()


def test_manual_sync_passes_budget_and_banner_reports_the_stop(monkeypatch, settings):
    calls = []
    out = ("SUMMARY processed=4 total_new=30 approved=0 rejected=3 needs_review=1 "
           "github_logged=3 stopped_early=1")
    monkeypatch.setattr(manual_sync.subprocess, "run",
                        lambda cmd, **k: calls.append(cmd) or types.SimpleNamespace(returncode=0, stdout=out, stderr=""))
    res = manual_sync.sync_now()
    assert calls[0][-4:] == ["--limit", "12", "--budget", str(manual_sync.BUDGET_SECONDS)]
    assert manual_sync.BUDGET_SECONDS + 40 + 60 + 5 < manual_sync.TIMEOUT_SECONDS
    assert res.ok and "Checked 4 new candidate(s)" in res.message
    assert f"Stopped at the {manual_sync.BUDGET_SECONDS}s time limit" in res.message
    assert "26 more not yet processed" in res.message
    # Older output without the field still parses.
    assert "Stopped" not in manual_sync._summarize(out.replace(" stopped_early=1", ""))


# --- Issue #50: Approve is bounded and excluded from syncs -------------------

def _run_result(stdout="", returncode=0, stderr=""):
    return types.SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def test_approve_now_runs_a_bounded_subprocess_and_parses_result(monkeypatch):
    calls = []

    def run(cmd, **k):
        calls.append((cmd, k))
        return _run_result("noise\nRESULT ok=1 Onboarded X (tokko, 5 listings) — enabled.\n")
    monkeypatch.setattr(manual_sync.subprocess, "run", run)
    ok, msg = manual_sync.approve_now(7)
    assert ok and msg.startswith("Onboarded X")
    cmd, kw = calls[0]
    assert cmd[-4:] == ["approve_candidate", "7", "--budget", str(manual_sync.APPROVE_BUDGET_SECONDS)]
    assert kw["timeout"] == manual_sync.APPROVE_TIMEOUT_SECONDS
    assert manual_sync.APPROVE_BUDGET_SECONDS + 40 + 5 < manual_sync.APPROVE_TIMEOUT_SECONDS
    assert not manual_sync.is_running()        # lock released


def test_approve_now_failure_modes(monkeypatch):
    monkeypatch.setattr(manual_sync.subprocess, "run",
                        lambda cmd, **k: _run_result("RESULT ok=0 Not onboardable on re-check: x"))
    assert manual_sync.approve_now(1) == (False, "Not onboardable on re-check: x")

    monkeypatch.setattr(manual_sync.subprocess, "run",
                        lambda cmd, **k: _run_result("", returncode=1, stderr="boom"))
    ok, msg = manual_sync.approve_now(1)
    assert not ok and "exit 1" in msg and "boom" in msg

    def hang(cmd, **k):
        raise manual_sync.subprocess.TimeoutExpired(cmd, k["timeout"])
    monkeypatch.setattr(manual_sync.subprocess, "run", hang)
    ok, msg = manual_sync.approve_now(1)
    assert not ok and "timed out" in msg and "unchanged" in msg
    assert not manual_sync.is_running()


def test_approve_and_sync_exclude_each_other(monkeypatch):
    monkeypatch.setattr(manual_sync.subprocess, "run",
                        lambda *a, **k: pytest.fail("must not start a second crawl"))
    manual_sync._lock.acquire()     # a sync (or another approve) is in flight
    try:
        ok, msg = manual_sync.approve_now(1)
        assert not ok and "already in progress" in msg
        assert "already in progress" in manual_sync.sync_now().message
    finally:
        manual_sync._lock.release()

    seen = {}

    def during_approve(cmd, **k):
        seen["sync"] = manual_sync.sync_now()
        seen["approve"] = manual_sync.approve_now(2)
        return _run_result("RESULT ok=1 done")
    monkeypatch.setattr(manual_sync.subprocess, "run", during_approve)
    assert manual_sync.approve_now(1) == (True, "done")
    assert not seen["sync"].ok and "already in progress" in seen["sync"].message
    assert seen["approve"][0] is False and "already in progress" in seen["approve"][1]


def test_approve_view_uses_the_bounded_path(admin_client, db, monkeypatch):
    from watcher import views
    c = RosterCandidate.objects.create(url="https://x.com", status="needs_review")
    monkeypatch.setattr(roster_triage, "approve_candidate",
                        lambda *a, **k: pytest.fail("must not crawl in the request thread"))
    got = []
    monkeypatch.setattr(views.manual_sync, "approve_now", lambda pk: got.append(pk) or (False, "busy"))
    r = admin_client.post("/candidates/", {"candidate_id": c.pk, "action": "approve"})
    assert r.status_code == 302 and got == [c.pk]


def test_approve_budget_trip_leaves_candidate_untouched(db, slow_net, monkeypatch):
    cand = RosterCandidate.objects.create(url="https://slow.com", status="needs_review", reason="orig")
    monkeypatch.setattr(roster_triage, "triage_url", _fake_triage({"https://slow.com": 100}))
    onboarded = []
    monkeypatch.setattr(roster_triage, "_onboard", lambda *a: onboarded.append(a))

    ok, msg = roster_triage.approve_candidate(cand, budget_seconds=60)

    assert not ok and "took longer than 60s" in msg
    cand.refresh_from_db()
    assert cand.status == "needs_review" and cand.reason == "orig" and not onboarded
    assert len(slow_net.inner.urls) == 6            # 10s each, refused before the network after 60s
    assert slow_net.built == {"timeout": roster_triage.BUDGETED_REQUEST_TIMEOUT,
                              "max_retries": roster_triage.BUDGETED_MAX_RETRIES}


def test_approve_candidate_command_prints_result_line(db, monkeypatch):
    import io

    from django.core.management import call_command
    c = RosterCandidate.objects.create(url="https://x.com", status="needs_review")
    seen = {}
    monkeypatch.setattr("watcher.management.commands.approve_candidate.approve_candidate",
                        lambda cand, budget_seconds=None: seen.update(b=budget_seconds) or (True, "ok\nmulti line"))
    out = io.StringIO()
    call_command("approve_candidate", str(c.pk), "--budget", "99", stdout=out)
    assert out.getvalue().strip() == "RESULT ok=1 ok multi line" and seen["b"] == 99
