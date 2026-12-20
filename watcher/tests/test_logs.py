"""Structured JSON logs with the run and the site on every record (Issue #225)."""
import json
import logging
import logging.handlers
from io import StringIO

import httpx
import pytest
from django.core.management import call_command

from watcher import logs
from watcher.fetch.fetcher import Fetcher
from watcher.models import Platform, Site, SiteHealth
from watcher.services import run_log
from watcher.services.ingest import RunReport, ingest_site

from .conftest import BASE_URL, fixture


@pytest.fixture
def lines():
    """Capture what the ``watcher`` loggers write, formatted exactly as the file handler formats it."""
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logs.JsonFormatter())
    handler.addFilter(logs.ContextFilter())
    root = logging.getLogger("watcher")
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logs.set_run(None)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    root.removeHandler(handler)
    root.setLevel(previous)
    logs.set_run(None)


def test_an_event_is_one_json_line_with_its_fields_and_the_run_and_site(lines):
    logs.set_run(42)
    with logs.bind(site="Hakim"):
        logs.event("site_run", outcome="ok", seen=40, coverage={"price": 0.9})
    logs.event("run_finish", status="ok")
    first, second = lines()
    assert first["event"] == "site_run" and first["run_id"] == 42 and first["site"] == "Hakim"
    assert first["outcome"] == "ok" and first["seen"] == 40 and first["coverage"] == {"price": 0.9}
    assert first["level"] == "INFO" and first["logger"] == "watcher.events" and first["ts"].endswith("+00:00")
    assert second["event"] == "run_finish" and second["run_id"] == 42 and "site" not in second   # the block ended


def test_bind_nests_and_restores_and_a_plain_message_json_is_merged_in(lines):
    with logs.bind(site="A"):
        with logs.bind(site="B", run_id=7):
            logging.getLogger("watcher.fetch.fetcher").info('site_crawl_progress {"pages_fetched": 3, "retry_count": 1}')
        logging.getLogger("watcher.x").warning("plain words, not json")
    inner, outer = lines()
    assert (inner["event"], inner["pages_fetched"], inner["retry_count"], inner["site"], inner["run_id"]) == \
        ("site_crawl_progress", 3, 1, "B", 7)
    assert (outer["event"], outer["level"], outer["site"]) == ("plain words, not json", "WARNING", "A")
    assert "run_id" not in outer


def test_an_exception_is_kept_and_extra_fields_ride_along(lines):
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("watcher.x").exception("step failed", extra={"step": "geocode"})
    [record] = lines()
    assert record["step"] == "geocode" and "ValueError: boom" in record["exc"] and record["level"] == "ERROR"


def test_the_config_writes_a_rotating_json_file_and_can_be_turned_off(tmp_path):
    config = logs.log_config(tmp_path / "logs")
    handler = config["handlers"]["jsonl"]
    assert handler["filename"].endswith("watcher.jsonl") and handler["maxBytes"] == 5_000_000
    assert handler["backupCount"] == 5 and handler["delay"] is True
    assert (tmp_path / "logs").is_dir() and config["loggers"]["watcher"]["handlers"] == ["jsonl"]
    assert logs.log_config(tmp_path / "off", enabled=False) == {"version": 1, "disable_existing_loggers": False}
    assert not (tmp_path / "off").exists()
    import logging.config

    logging.config.dictConfig(config)
    try:
        logs.set_run(5)
        logs.event("hello", n=1)
        for h in logging.getLogger("watcher").handlers:
            h.flush()
        written = [json.loads(line) for line in (tmp_path / "logs" / "watcher.jsonl").read_text("utf-8").splitlines()]
        assert written[-1]["event"] == "hello" and written[-1]["run_id"] == 5 and written[-1]["n"] == 1
    finally:
        for h in list(logging.getLogger("watcher").handlers):
            h.close()
            logging.getLogger("watcher").removeHandler(h)
        logs.set_run(None)


def test_the_test_suite_does_not_write_logs_into_the_repo():
    from django.conf import settings

    assert settings.LOGGING == {"version": 1, "disable_existing_loggers": False}


@pytest.mark.django_db
def test_runs_and_sites_are_logged_as_events(lines):
    site = Site.objects.create(name="Hakim", base_url=BASE_URL, platform=Platform.TOKKO)
    run = run_log.start_run(trigger="cli")
    report = RunReport(site=site)
    report.seen, report.pages_fetched, report.requests_attempted, report.complete = 40, 3, 4, True
    report.quality_metrics = {"price_coverage": 0.9, "area_coverage": 0.8, "location_coverage": 1.0, "type_coverage": 1.0}
    run_log.record_site(run, report)
    run_log.finish_run(run)
    start, site_run, finish = [r for r in lines() if r["logger"] == "watcher.events"]
    assert (start["event"], start["run_id"], start["trigger"]) == ("run_start", run.id, "cli")
    assert site_run["event"] == "site_run" and site_run["site"] == "Hakim" and site_run["run_id"] == run.id
    assert (site_run["seen"], site_run["pages"], site_run["outcome"]) == (40, 3, "ok")
    assert site_run["coverage"] == {"price": 0.9, "area": 0.8, "location": 1.0, "type": 1.0}
    assert finish["event"] == "run_finish" and finish["status"] == "ok" and "site" not in finish


@pytest.mark.django_db
def test_the_crawl_progress_lines_of_a_real_ingest_carry_the_site(lines):
    site = Site.objects.create(name="Hakim", base_url=BASE_URL, platform=Platform.TOKKO)
    SiteHealth.objects.create(site=site)

    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404, text="")
        path = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
        body = {"/Venta": fixture("venta_page1.html"), "/Venta?p=2": fixture("venta_p2.html")}.get(path, fixture("venta_end.html"))
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    fetcher = Fetcher("t", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(respond))
    ingest_site(site, fx=None, fetcher=fetcher)
    fetcher.close()
    progress = [r for r in lines() if r["event"] == "site_crawl_progress"]
    assert progress and all(r["site"] == "Hakim" for r in progress)
    assert progress[-1]["pages_fetched"] >= 3 and progress[-1]["site_name"] == "Hakim"


@pytest.mark.django_db
def test_each_cycle_step_is_an_event_with_its_duration_and_result(lines):
    from watcher.management.commands.cycle import Command

    command = Command()
    command.stdout = StringIO()
    failures = []
    command._step("ok step", failures, lambda: "3 things done")
    command._step("bad step", failures, lambda: (_ for _ in ()).throw(RuntimeError("nope")))
    good, bad = [r for r in lines() if r["event"] == "cycle_step"]
    assert (good["step"], good["ok"], good["result"]) == ("ok step", True, "3 things done") and good["seconds"] >= 0
    assert (bad["step"], bad["ok"], bad["error"]) == ("bad step", False, "RuntimeError: nope")
    assert failures == ["bad step (RuntimeError: nope)"]       # the error rides in the final message (#371)


def test_rotation_is_a_standard_rotating_handler():
    assert issubclass(logging.handlers.RotatingFileHandler, logging.FileHandler)
    call_command("check", stdout=StringIO())
