"""Golden contracts per site (Issue #250): saved real pages and the output they must keep giving.

A contract is a folder under ``watcher/tests/contracts/<name>/``:

* ``contract.json``: how to build the adapter (platform, base URL, ``site_config``, the ``spec`` of a config-driven
  site) and ``expected``: whether the crawl is complete and, per listing, the fields the parser must produce;
* the pages themselves plus ``<name>.manifest.json`` (URL -> file), written by ``fetch.snapshots.to_fixtures``.

``verify`` replays the adapter over the stored pages (no network) and returns what differs, **naming the listing and
the field**: "listing 63641, field native_price: expected 142000, got None". ``record`` writes a contract from the
current output, which a person reviews before committing. A contract guards against two things: the adapter or its spec
changing behaviour, and (re-recorded from a fresh snapshot) a site's new layout being read the same way.
"""
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from .fetch import snapshots
from .platforms.registry import resolve_adapter

CONTRACT_DIR = Path(__file__).resolve().parent / "tests" / "contracts"
FIELDS = ("canonical_url", "operation_type", "property_type", "neighborhood", "address_block", "native_price",
          "native_currency", "covered_m2", "total_m2", "rooms", "source_agency", "availability")
MAX_LISTINGS = 60


@dataclass
class Mismatch:
    kind: str                 # count | complete | anomaly | missing | unexpected | field | no_adapter
    listing: str = ""
    field: str = ""
    expected: object = None
    actual: object = None

    def __str__(self):
        if self.kind == "field":
            return f"listing {self.listing}, field {self.field}: expected {self.expected!r}, got {self.actual!r}"
        if self.kind == "missing":
            return f"listing {self.listing} is no longer found"
        if self.kind == "unexpected":
            return f"listing {self.listing} is new (not in the contract)"
        return f"{self.kind}: expected {self.expected!r}, got {self.actual!r}"


def _plain(value):
    if isinstance(value, Decimal):
        return str(value)
    return value


def _row(pl):
    return {name: _plain(getattr(pl, name, None)) for name in FIELDS}


def _site(info):
    return SimpleNamespace(name=info["name"], base_url=info["base_url"], platform=info.get("platform", ""),
                           site_config=info.get("site_config") or {}, config=None)


def _crawl(info, spec, client):
    adapter = resolve_adapter(_site(info), client, spec=spec)
    if adapter is None:
        return None
    return adapter.crawl()


def record(name, info, spec, pages, directory=None):
    """Write the contract ``name`` from ``pages`` (snapshot page dicts) and what the adapter makes of them now.
    Returns the folder. ``info`` = {name, base_url, platform, site_config}; ``spec`` = a config-driven site's spec."""
    folder = Path(directory or CONTRACT_DIR) / name
    client = snapshots.SnapshotClient(pages)
    result = _crawl(info, spec, client)
    if result is None:
        raise ValueError("no adapter can be resolved for this site")
    snapshot = snapshots.Snapshot(kind="good", at=0, site=info["name"], pages=pages)
    snapshots.to_fixtures(snapshot, folder, name)
    rows = sorted((_row(pl) | {"publication_id": pl.publication_id} for pl in result.listings),
                  key=lambda r: r["publication_id"])
    document = {
        "site": {k: info.get(k) for k in ("name", "base_url", "platform", "site_config")},
        "spec": spec,
        "expected": {"complete": result.complete, "count": len(rows), "listings": rows[:MAX_LISTINGS]},
    }
    (folder / "contract.json").write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder


def verify(folder):
    """What differs between the contract in ``folder`` and the adapter's output on its pages ([] = holds)."""
    folder = Path(folder)
    document = json.loads((folder / "contract.json").read_text(encoding="utf-8"))
    expected = document["expected"]
    client = snapshots.client_from_manifest(folder / f"{folder.name}.manifest.json")
    result = _crawl(document["site"], document.get("spec"), client)
    if result is None:
        return [Mismatch("no_adapter")]
    problems = []
    if result.anomaly:
        problems.append(Mismatch("anomaly", expected=False, actual=True))
    if result.complete != expected["complete"]:
        problems.append(Mismatch("complete", expected=expected["complete"], actual=result.complete))
    if len(result.listings) != expected["count"]:
        problems.append(Mismatch("count", expected=expected["count"], actual=len(result.listings)))
    got = {pl.publication_id: _row(pl) for pl in result.listings}
    wanted = {row["publication_id"]: row for row in expected["listings"]}
    for pid, row in wanted.items():
        if pid not in got:
            problems.append(Mismatch("missing", listing=pid))
            continue
        for name in FIELDS:
            if _plain(got[pid][name]) != row[name]:
                problems.append(Mismatch("field", pid, name, row[name], _plain(got[pid][name])))
    if len(wanted) == expected["count"]:                      # the contract lists everyone: extras are news
        problems += [Mismatch("unexpected", listing=pid) for pid in sorted(set(got) - set(wanted))]
    return problems


def contract_folders(names=None, directory=None):
    root = Path(directory or CONTRACT_DIR)
    if not root.exists():
        return []
    folders = sorted(p for p in root.iterdir() if (p / "contract.json").exists())
    return [p for p in folders if not names or p.name in names]
