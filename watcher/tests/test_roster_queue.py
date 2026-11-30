"""roster_queue / queue_candidates: offline, dedup, cap, never activates."""
import pytest
from django.core.management import call_command

from watcher.models import Platform, RosterCandidate, Site
from watcher.services import roster_queue


@pytest.fixture
def known(db):
    Site.objects.create(name="A", base_url="https://www.sitea.com.ar", platform=Platform.TOKKO, enabled=True)
    RosterCandidate.objects.create(url="https://rejected.com", status="rejected", reason="dns")


def test_queue_dedups_caps_and_never_creates_sites(known):
    urls = ["https://sitea.com.ar/", "http://www.rejected.com", "https://n1.com", "https://www.n1.com/",
            "https://n2.com", "https://n3.com", ""]
    res = roster_queue.queue_candidates(urls, limit=2)
    assert res == {"queued": ["https://n1.com", "https://n2.com"], "skipped_known": 2, "deferred": 1}
    row = RosterCandidate.objects.get(url="https://n1.com")
    assert row.status == "needs_review" and row.reason == roster_queue.QUEUED_REASON and row.site is None
    assert Site.objects.count() == 1  # no Site created
    # second run queues the deferred one only
    assert roster_queue.queue_candidates(urls, limit=2)["queued"] == ["https://n3.com"]


def test_extra_known_urls_are_skipped(db):
    res = roster_queue.queue_candidates(["https://req.com", "https://new.com"], known=["https://www.req.com"])
    assert res["queued"] == ["https://new.com"]


@pytest.mark.parametrize("limit", [0, -1, 51, True, "3"])
def test_limit_is_bounded(db, limit):
    with pytest.raises(ValueError):
        roster_queue.queue_candidates(["https://x.com"], limit=limit)


def test_command_reads_yaml_and_roster_file_and_dry_run(known, tmp_path, capsys):
    cfg = tmp_path / "c.yaml"
    cfg.write_text('- name: "N"\n  url: "https://n1.com"\n- name: "A"\n  url: "https://sitea.com.ar"\n',
                   encoding="utf-8")
    roster = tmp_path / "agencies.txt"
    roster.write_text("https://n2.com\nhttps://n1.com\n", encoding="utf-8")
    call_command("queue_candidates", "--config", str(cfg), "--roster-file", str(roster), "--dry-run")
    assert "WOULD QUEUE https://n1.com" in capsys.readouterr().out
    assert not RosterCandidate.objects.filter(url="https://n1.com").exists()
    call_command("queue_candidates", "--config", str(cfg), "--roster-file", str(roster))
    out = capsys.readouterr().out
    assert "SUMMARY queued=2 already_known=1 deferred=0" in out
    assert set(RosterCandidate.objects.filter(reason=roster_queue.QUEUED_REASON)
               .values_list("url", flat=True)) == {"https://n1.com", "https://n2.com"}
    assert Site.objects.count() == 1


def test_batch_candidates_yaml_in_repo_parses():
    from django.conf import settings
    urls = roster_queue.read_batch_urls(settings.BASE_DIR / "batch_candidates.yaml")
    assert urls and all(u.startswith("https://") for u in urls)
