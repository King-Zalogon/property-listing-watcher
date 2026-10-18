"""Raw snapshots of a crawl, to reproduce a breakage from the real bytes (Issue #223).

Per site the crawler keeps two compressed files: the pages of the **last good** crawl and of the **last failed**
one. ``replay_snapshot`` runs the site's adapter over them offline; ``to_fixtures`` turns them into test fixtures.

What is kept (the project's minimal-data rule still holds):

* **Scrubbed before anything is written**: links to mail/phone/WhatsApp, e-mail addresses, numbers that follow a
  "tel / cel / whatsapp" label, contact-like JSON keys, and every free-text block longer than ``MAX_TEXT_RUN``
  characters (descriptions) are cut. Titles, prices, addresses, ids and the page structure survive: that is what a
  parser reads.
* **Local only**: the folder is git-ignored and nothing here is ever pushed to the cloud.
* **Size-capped**: at most ``MAX_PAGES`` pages, ``MAX_PAGE_BYTES`` each and ``MAX_TOTAL_BYTES`` per snapshot; two
  snapshots per site (a new one replaces the previous of its kind).
"""
import gzip
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

MAX_PAGES = 12
MAX_PAGE_BYTES = 600_000
MAX_TOTAL_BYTES = 3_000_000
MAX_TEXT_RUN = 160
KINDS = ("good", "failed")

_SCRIPT = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.S | re.I)
_CONTACT_HREF = re.compile(
    r"""(href\s*=\s*)(["'])\s*(?:mailto:|tel:|sms:|whatsapp:"""
    r"""|https?://(?:wa\.me|api\.whatsapp\.com|wa\.link|web\.whatsapp\.com))[^"']*\2""", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LABELLED_PHONE = re.compile(
    r"(?i)\b(tel(?:[eé]fono)?|cel(?:ular)?|whats\s?app|wsp|m[oó]vil|fax)\b([^<>\d]{0,20})([\d\s().+-]{7,})")
_TEXT_NODE = re.compile(r">([^<>]+)<")
_CONTACT_KEY = re.compile(r"(?i)(phone|tel|mail|whatsapp|wsp|celular|contact|fax)")


def _scrub_string(value):
    value = _EMAIL.sub("redacted@example.invalid", value)
    return _LABELLED_PHONE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", value)


def _scrub_json(value, key=""):
    if isinstance(value, dict):
        return {k: ("" if isinstance(v, (str, int)) and _CONTACT_KEY.search(k) else _scrub_json(v, k))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_json(v, key) for v in value]
    if isinstance(value, str):
        value = _scrub_string(value)
        return value if len(value) <= MAX_TEXT_RUN else value[:MAX_TEXT_RUN] + "…"
    return value


def _scrub_script(match):
    open_tag, body, close_tag = match.groups()
    try:
        return open_tag + json.dumps(_scrub_json(json.loads(body)), ensure_ascii=False) + close_tag
    except ValueError:
        return open_tag + _scrub_string(body) + close_tag


def _cut(match):
    text = match.group(1)
    text = _scrub_string(text)
    return ">" + (text if len(text) <= MAX_TEXT_RUN else text[:MAX_TEXT_RUN].rstrip() + "…") + "<"


def scrub(text, content_type=""):
    """The page with personal data and free text removed (see the module docstring)."""
    stripped = text.lstrip()
    if "json" in (content_type or "").lower() or stripped.startswith(("{", "[")):
        try:
            return json.dumps(_scrub_json(json.loads(text)), ensure_ascii=False)
        except ValueError:
            pass
    parts, last = [], 0
    for m in _SCRIPT.finditer(text):
        parts.append(_TEXT_NODE.sub(_cut, _CONTACT_HREF.sub(r"\1\2#redacted\2", text[last:m.start()])))
        parts.append(_scrub_script(m))
        last = m.end()
    parts.append(_TEXT_NODE.sub(_cut, _CONTACT_HREF.sub(r"\1\2#redacted\2", text[last:])))
    return "".join(parts)


def payload_key(payload):
    """A short stable id for a POSTed JSON body, so a replay finds the page its own query got."""
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:12]


def record(telemetry, method, url, resp, payload=None):
    """Keep one answer of the running crawl (capped); the Fetcher calls this for every request."""
    if telemetry is None or len(telemetry.pages) >= MAX_PAGES or str(url).endswith("/robots.txt"):
        return
    try:
        text = resp.text
    except Exception:  # noqa: BLE001 - an undecodable body is simply not kept
        return
    content_type = resp.headers.get("content-type", "") if getattr(resp, "headers", None) else ""
    telemetry.pages.append({
        "method": method, "url": str(url), "status": resp.status_code, "content_type": content_type,
        "payload": payload_key(payload) if payload is not None else "",
        "body": scrub(text[: MAX_PAGE_BYTES * 2], content_type)[:MAX_PAGE_BYTES]})


def _root(root=None):
    if root:
        return Path(root)
    from django.conf import settings

    return Path(settings.WATCHER.get("SNAPSHOT_DIR") or settings.BASE_DIR / "snapshots")


def _path(site, kind, root=None):
    return _root(root) / f"site-{site.pk}" / f"{kind}.json.gz"


@dataclass
class Snapshot:
    kind: str
    at: float
    site: str
    pages: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)


def save(site, kind, pages, meta=None, root=None):
    """Replace the site's ``kind`` snapshot with these pages (capped). Returns the path, or None with no pages."""
    if kind not in KINDS:
        raise ValueError(kind)
    kept, total = [], 0
    for page in pages[:MAX_PAGES]:
        size = len(page["body"].encode("utf-8"))
        if total + size > MAX_TOTAL_BYTES:
            break
        kept.append(page)
        total += size
    if not kept:
        return None
    path = _path(site, kind, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"kind": kind, "at": time.time(), "site": site.name, "meta": meta or {}, "pages": kept}
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    tmp.replace(path)
    return path


def load(site, kind, root=None):
    path = _path(site, kind, root)
    if not path.exists():
        return None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    return Snapshot(kind=data["kind"], at=data["at"], site=data["site"], pages=data["pages"], meta=data.get("meta", {}))


class _Answer:
    def __init__(self, text, status_code, url="", headers=None):
        self.text, self.status_code, self.url, self.headers = text, status_code, url, headers or {}

    def json(self):
        return json.loads(self.text)


class SnapshotClient:
    """A stand-in for ``SiteClient`` that answers from a snapshot: same ``get`` / ``post_json``, no network."""

    def __init__(self, pages):
        self._get = {p["url"]: p for p in pages if p["method"] == "GET"}
        self._post = {(p["url"], p["payload"]): p for p in pages if p["method"] == "POST"}
        self.calls = []
        self.missing = []

    @classmethod
    def from_snapshot(cls, snapshot):
        return cls(snapshot.pages)

    def _answer(self, page, url):
        return _Answer(page["body"], page["status"], url, {"content-type": page["content_type"]})

    def get(self, url):
        self.calls.append(url)
        page = self._get.get(url) or self._get.get(url.split("#")[0])
        if page is None:
            self.missing.append(url)
            return _Answer("", 404, url)
        return self._answer(page, url)

    def post_json(self, url, payload):
        self.calls.append(f"POST {url}")
        page = self._post.get((url, payload_key(payload)))
        if page is None:
            self.missing.append(f"POST {url}")
            return _Answer("", 404, url)
        return self._answer(page, url)


def to_fixtures(snapshot, directory, slug):
    """Write each page as a file in ``directory`` plus ``<slug>.manifest.json`` (url -> file). Returns the paths.
    ``SnapshotClient.from_manifest`` reads them back, so a breakage becomes a permanent regression test."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written, manifest = [], []
    for i, page in enumerate(snapshot.pages, 1):
        is_json = "json" in page["content_type"].lower() or page["body"].lstrip().startswith(("{", "["))
        ext = "json" if is_json else "html"
        name = f"{slug}_p{i}.{ext}"
        (directory / name).write_text(page["body"], encoding="utf-8")
        written.append(directory / name)
        manifest.append({k: page[k] for k in ("method", "url", "status", "content_type", "payload")} | {"file": name})
    path = directory / f"{slug}.manifest.json"
    document = {"site": snapshot.site, "kind": snapshot.kind, "pages": manifest}
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False), encoding="utf-8")
    return [*written, path]


def client_from_manifest(manifest_path):
    manifest_path = Path(manifest_path)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = [{**p, "body": (manifest_path.parent / p["file"]).read_text(encoding="utf-8")} for p in data["pages"]]
    return SnapshotClient(pages)
