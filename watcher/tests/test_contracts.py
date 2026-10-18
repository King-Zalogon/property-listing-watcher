"""Golden contracts (Issue #250): saved real pages and the parse they must keep giving, offline."""
import json
import shutil
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from watcher import contracts
from watcher.fetch import snapshots
from watcher.models import Platform, Site
from watcher.platforms.presets import preset_for

FOLDERS = contracts.contract_folders()


def test_the_repo_ships_a_contract_for_each_kind_of_adapter():
    assert {f.name for f in FOLDERS} >= {"tokko_hakim_venta", "pixel_mandia_venta", "realhomes_elite_venta"}


@pytest.mark.parametrize("folder", FOLDERS, ids=[f.name for f in FOLDERS])
def test_every_contract_still_holds(folder):
    problems = contracts.verify(folder)
    assert not problems, "\n".join(str(p) for p in problems)


@pytest.fixture
def copy(tmp_path):
    """A scratch copy of one contract, so a test can damage it."""
    src = next(f for f in FOLDERS if f.name == "pixel_mandia_venta")
    dest = tmp_path / "pixel_mandia_venta"
    shutil.copytree(src, dest)
    return dest


def _change(folder, edit):
    path = folder / "contract.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_changed_field_is_named_with_its_listing_and_both_values(copy):
    _change(copy, lambda d: d["expected"]["listings"][0].update(native_price="1"))
    pid = json.loads((copy / "contract.json").read_text(encoding="utf-8"))["expected"]["listings"][0]["publication_id"]
    [problem] = contracts.verify(copy)
    assert problem.kind == "field" and problem.field == "native_price" and problem.listing == pid
    assert str(problem).startswith(f"listing {pid}, field native_price: expected '1', got ")


def test_a_lost_listing_a_new_one_and_an_incomplete_crawl_are_each_reported(copy):
    def edit(d):
        d["expected"]["listings"][0]["publication_id"] = "gone-1"
        d["expected"]["complete"] = False
    _change(copy, edit)
    kinds = sorted(p.kind for p in contracts.verify(copy))
    assert kinds == ["complete", "missing", "unexpected"]


def test_a_page_that_changed_shape_is_an_anomaly_and_a_count_drop(copy):
    first = json.loads((copy / "pixel_mandia_venta.manifest.json").read_text(encoding="utf-8"))["pages"][0]["file"]
    (copy / first).write_text("<html><body><p>" + "Nada que ver. " * 400 + "</p></body></html>", encoding="utf-8")
    problems = contracts.verify(copy)
    kinds = {p.kind for p in problems}
    assert {"count", "missing"} <= kinds                          # nine cards gone, each one named


def test_record_writes_pages_manifest_and_contract_that_verify_clean(tmp_path):
    base = "https://mandiapropiedades.com/listing?user_id=600&purpose=sale"
    src = next(f for f in FOLDERS if f.name == "pixel_mandia_venta")
    pages = [{**p, "body": (src / p["file"]).read_text(encoding="utf-8")}
             for p in json.loads((src / "pixel_mandia_venta.manifest.json").read_text(encoding="utf-8"))["pages"]]
    assert pages[0]["url"] == base
    info = {"name": "Mandia", "base_url": "https://mandiapropiedades.com", "platform": "pixel",
            "site_config": {"user_id": "600"}}
    folder = contracts.record("again", info, None, pages, directory=tmp_path)
    assert sorted(p.name for p in folder.iterdir()) == [
        "again.manifest.json", "again_p1.html", "again_p2.html", "contract.json"]
    assert contracts.verify(folder) == []
    with pytest.raises(ValueError):
        contracts.record("nope", {"name": "X", "base_url": "https://x.test", "platform": "", "site_config": {}},
                         None, pages, directory=tmp_path)


@pytest.mark.django_db
def test_record_contract_command_writes_from_the_sites_snapshot(tmp_path, settings, monkeypatch):
    src = next(f for f in FOLDERS if f.name == "realhomes_elite_venta")
    pages = [{**p, "body": (src / p["file"]).read_text(encoding="utf-8")}
             for p in json.loads((src / "realhomes_elite_venta.manifest.json").read_text(encoding="utf-8"))["pages"]]
    settings.WATCHER = {**settings.WATCHER, "SNAPSHOT_DIR": str(tmp_path / "snaps")}
    site = Site.objects.create(name="Elite", base_url="https://elitepropiedades.com.ar", platform=Platform.REALHOMES)
    from watcher.services.site_config import store_site_config

    store_site_config(site, preset_for(Platform.REALHOMES), "preset")
    with pytest.raises(CommandError, match="no good snapshot"):
        call_command("record_contract", "Elite", name="elite", stdout=StringIO())
    snapshots.save(site, "good", pages)
    monkeypatch.setattr(contracts, "CONTRACT_DIR", tmp_path / "contracts")
    out = StringIO()
    call_command("record_contract", "Elite", name="elite", stdout=out)
    assert "Contract written" in out.getvalue()
    assert contracts.verify(tmp_path / "contracts" / "elite") == []
    with pytest.raises(CommandError, match="No site"):
        call_command("record_contract", "Nope", name="x", stdout=StringIO())


def test_check_contracts_reports_ok_and_fails_with_a_named_difference(copy, tmp_path, monkeypatch):
    monkeypatch.setattr(contracts, "CONTRACT_DIR", copy.parent)
    out = StringIO()
    call_command("check_contracts", stdout=out)
    assert "OK   pixel_mandia_venta" in out.getvalue()
    _change(copy, lambda d: d["expected"]["listings"][0].update(rooms=99))
    out = StringIO()
    with pytest.raises(CommandError, match="1 contract"):
        call_command("check_contracts", stdout=out)
    assert "FAIL pixel_mandia_venta" in out.getvalue() and "field rooms" in out.getvalue()
    with pytest.raises(CommandError, match="No contracts"):
        call_command("check_contracts", "missing", stdout=StringIO())
