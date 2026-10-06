"""Issue #164: the opt-in e-mail digest for the other people with access (counts only, one per run)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.cloud.client import CloudError
from watcher.cloud.digests import count_changes, digest_text, send_digests, summary
from watcher.cloud.sync import SyncReport
from watcher.models import Currency, Listing, Observation, Operation, Platform, Site

from .test_criteria_sync import FakeCloud

OWNER = "00000000-0000-0000-0000-0000000000a1"
ANA = "00000000-0000-0000-0000-0000000000b2"
BETO = "00000000-0000-0000-0000-0000000000c3"


class DigestCloud(FakeCloud):
    """FakeCloud plus user_state (select / update) and the e-mail lookup."""

    def __init__(self, states):
        super().__init__()
        self.states = {s["user_id"]: dict(s) for s in states}
        self.emails = {ANA: "ana@example.com", BETO: "beto@example.com"}
        self.updates = []
        self.dismissed = {}                     # user_id -> listing ids dismissed on the web

    def select(self, table, params=None):
        if table == "user_state":
            return [dict(s) for s in self.states.values()]
        if table == "triage":
            user = params["user_id"][3:]
            return [{"listing_id": lid} for lid in self.dismissed.get(user, ())]
        return super().select(table, params)

    def update(self, table, filters, values, returning=False):
        assert table == "user_state"
        user = filters["user_id"][3:]
        self.states[user].update(values)
        self.updates.append((user, values))

    def rpc(self, function, params=None):
        if function == "email_for_user_id":
            return self.emails.get(params["p_user"])
        return super().rpc(function, params)


class Mailbox:
    def __init__(self, fail=False, configured=True):
        self.sent, self.fail, self.configured = [], fail, configured

    def __call__(self, to, subject, body):
        if self.fail:
            raise OSError("smtp down")
        if not self.configured:
            return False
        self.sent.append((to, subject, body))
        return True


@pytest.fixture
def world(db):
    site = Site.objects.create(name="Hakim", base_url="https://hakim.example", platform=Platform.OTHER)
    now = timezone.now()

    def listing(pub, first_seen_ago, prices=()):
        li = Listing.objects.create(site=site, publication_id=pub, canonical_url=f"https://hakim.example/{pub}",
                                    operation_type=Operation.SALE, property_type="Departamento",
                                    neighborhood="Villa Urquiza", address_block=f"Secret Street {pub}",
                                    first_seen=now - first_seen_ago)
        for ago, price in prices:
            Observation.objects.create(listing=li, native_price=Decimal(price), native_currency=Currency.USD,
                                       total_m2=Decimal("50"), surface_kind="total", scraped_at=now - ago)
        return li

    return {
        "old": listing("old", timedelta(days=30), [(timedelta(days=30), "100000")]),
        "new": listing("new", timedelta(hours=2), [(timedelta(hours=2), "90000")]),
        "dropped": listing("dropped", timedelta(days=30), [(timedelta(days=30), "100000"), (timedelta(hours=1), "85000")]),
        "rose": listing("rose", timedelta(days=30), [(timedelta(days=30), "100000"), (timedelta(hours=1), "120000")]),
        "now": now,
    }


def _sets(world, who=ANA, keys=("old", "new", "dropped", "rose")):
    return {who: {world[k].id: ["a search"] for k in keys}}


def _state(user, digest=True, sent_ago=None, now=None, **prefs):
    return {"user_id": user, "prefs": {"digest": digest, **prefs},
            "digest_sent_at": (now - sent_ago).isoformat() if sent_ago is not None else None}


def test_counts_new_listings_and_price_drops_after_the_moment(world):
    ids = [world[k].id for k in ("old", "new", "dropped", "rose")]
    assert count_changes(ids, world["now"] - timedelta(hours=3)) == (1, 1)         # the rise is not a drop
    assert count_changes(ids, world["now"] - timedelta(minutes=30)) == (0, 0)      # nothing after that
    assert count_changes(ids, world["now"] - timedelta(hours=3), with_drops=False) == (1, 0)


def test_one_email_with_counts_only_and_the_moment_moves_on(world):
    cloud, mail = DigestCloud([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"])]), Mailbox()
    sent = send_digests(cloud, SyncReport(), _sets(world), OWNER, now=world["now"], sender=mail)
    assert sent == 1 and len(mail.sent) == 1
    to, subject, body = mail.sent[0]
    assert to == "ana@example.com" and subject == "Property Watcher: 1 new match, 1 price drop"
    for private in ("Secret Street", "90000", "85000", "hakim.example", "Villa Urquiza"):
        assert private not in body and private not in subject, private             # counts only, never listings
    assert "Account" in body                                                       # how to switch it off
    assert cloud.states[ANA]["digest_sent_at"] == world["now"].isoformat()
    again = send_digests(cloud, SyncReport(), _sets(world), OWNER, now=world["now"] + timedelta(hours=1), sender=mail)
    assert again == 0 and len(mail.sent) == 1                                      # nothing new since: nothing sent


def test_the_web_address_is_in_the_email_when_configured(settings):
    settings.WATCHER = {**settings.WATCHER, "WEB_URL": "https://watch.example.app"}
    assert "https://watch.example.app" in digest_text(2, 0)
    assert summary(2, 0) == "2 new matches" and summary(0, 1) == "1 price drop"
    assert summary(1, 2) == "1 new match, 2 price drops"


def test_a_person_who_just_opted_in_gets_nothing_until_something_new_appears(world):
    cloud, mail = DigestCloud([_state(ANA)]), Mailbox()                            # digest_sent_at is empty
    assert send_digests(cloud, SyncReport(), _sets(world), OWNER, now=world["now"], sender=mail) == 0
    assert mail.sent == [] and cloud.states[ANA]["digest_sent_at"] == world["now"].isoformat()


def test_the_owner_and_people_who_did_not_opt_in_are_left_out(world):
    cloud = DigestCloud([_state(OWNER, sent_ago=timedelta(days=1), now=world["now"]),
                         _state(BETO, digest=False, sent_ago=timedelta(days=1), now=world["now"])])
    mail = Mailbox()
    sets = {OWNER: _sets(world, OWNER)[OWNER], BETO: _sets(world, BETO)[BETO]}
    assert send_digests(cloud, SyncReport(), sets, OWNER, now=world["now"], sender=mail) == 0
    assert mail.sent == []


def test_each_person_gets_their_own_count(world):
    cloud = DigestCloud([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"]),
                         _state(BETO, sent_ago=timedelta(hours=3), now=world["now"])])
    sets = {ANA: _sets(world, ANA)[ANA], BETO: _sets(world, BETO, keys=("old", "dropped"))[BETO]}
    mail = Mailbox()
    assert send_digests(cloud, SyncReport(), sets, OWNER, now=world["now"], sender=mail) == 2
    subjects = {to: subject for to, subject, _ in mail.sent}
    assert subjects["ana@example.com"] == "Property Watcher: 1 new match, 1 price drop"
    assert subjects["beto@example.com"] == "Property Watcher: 1 price drop"


def test_the_price_drops_can_be_left_out(world):
    cloud = DigestCloud([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"], digest_drops=False)])
    mail = Mailbox()
    send_digests(cloud, SyncReport(), _sets(world), OWNER, now=world["now"], sender=mail)
    assert mail.sent[0][1] == "Property Watcher: 1 new match"


def test_no_smtp_or_a_failing_smtp_never_breaks_the_sync_and_is_retried(world):
    for mail, expect in ((Mailbox(configured=False), "SMTP is not configured"), (Mailbox(fail=True), "not sent")):
        cloud = DigestCloud([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"])])
        report = SyncReport()
        assert send_digests(cloud, report, _sets(world), OWNER, now=world["now"], sender=mail) == 0
        assert any(expect in w for w in report.warnings)
        assert cloud.states[ANA]["digest_sent_at"] != world["now"].isoformat()     # the same changes count next time


def test_an_account_without_an_email_is_skipped_with_a_warning(world):
    cloud = DigestCloud([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"])])
    cloud.emails = {}
    report = SyncReport()
    assert send_digests(cloud, report, _sets(world), OWNER, now=world["now"], sender=Mailbox()) == 0
    assert any("no e-mail address" in w for w in report.warnings)


def test_a_cloud_without_the_table_only_warns(world):
    class NoTable(DigestCloud):
        def select(self, table, params=None):
            raise CloudError("GET /user_state: HTTP 400 column does not exist")

    report = SyncReport()
    assert send_digests(NoTable([]), report, {}, OWNER, now=world["now"], sender=Mailbox()) == 0
    assert any("digests skipped" in w for w in report.warnings)


# -- Issue #209 ----------------------------------------------------------------------------------------------

def test_switching_the_digest_off_and_on_again_starts_from_that_moment(world):
    cloud, mail = DigestCloud([_state(ANA, digest=False, sent_ago=timedelta(days=60), now=world["now"])]), Mailbox()
    send_digests(cloud, SyncReport(), _sets(world), OWNER, now=world["now"], sender=mail)
    assert cloud.states[ANA]["digest_sent_at"] is None                          # opted out: baseline forgotten
    cloud.states[ANA]["prefs"]["digest"] = True                                 # back on, weeks later
    later = world["now"] + timedelta(minutes=5)
    assert send_digests(cloud, SyncReport(), _sets(world), OWNER, now=later, sender=mail) == 0
    assert mail.sent == [] and cloud.states[ANA]["digest_sent_at"] == later.isoformat()   # no flood


def test_a_cloud_error_saving_the_baseline_only_warns(world):
    class FailingUpdate(DigestCloud):
        def update(self, table, filters, values, returning=False):
            raise CloudError("PATCH /user_state: HTTP 503")

    cloud, mail, report = FailingUpdate([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"])]), Mailbox(), SyncReport()
    assert send_digests(cloud, report, _sets(world), OWNER, now=world["now"], sender=mail) == 1   # no exception
    assert len(mail.sent) == 1 and any("baseline" in w and "not saved" in w for w in report.warnings)


def test_a_dismissed_new_match_is_not_counted_but_its_price_drop_is(world):
    cloud = DigestCloud([_state(ANA, sent_ago=timedelta(hours=3), now=world["now"])])
    cloud.dismissed = {ANA: [world["new"].id, world["dropped"].id]}
    mail = Mailbox()
    send_digests(cloud, SyncReport(), _sets(world), OWNER, now=world["now"], sender=mail)
    assert mail.sent[0][1] == "Property Watcher: 1 price drop"                  # the dismissed new one is gone
