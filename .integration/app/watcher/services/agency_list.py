"""Bridge to the public candidate-URL list (crumpled_paper_thrower).

The public repo holds ONE file, `agencies.txt`: a flat, normalized list of
real-estate agency homepage URLs — a candidate roster, not an approval list.
This module normalizes URLs consistently so the list can be reliably diffed
against the private DB's Site records in both directions.
"""
import os
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit, urlunsplit

import httpx
from django.conf import settings

from ..models import Site

PUBLIC_REPO = "King-Zalogon/crumpled_paper_thrower"

# Raw content of the single public file (overridable in tests / settings).
PUBLIC_LIST_URL = getattr(
    settings,
    "PUBLIC_AGENCY_LIST_URL",
    "https://raw.githubusercontent.com/King-Zalogon/crumpled_paper_thrower/main/agencies.txt",
)


def normalize_url(url):
    """Canonical homepage URL for reliable string matching.

    Convention (applied uniformly): scheme forced to https, host lower-cased,
    a leading `www.` dropped, trailing slash removed, query/fragment dropped.
    e.g. 'http://www.Hakimprop.com.ar/' -> 'https://hakimprop.com.ar'.
    """
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/")
    return urlunsplit(("https", host, path, "", ""))


def parse_list(text):
    """Parse agencies.txt content into a set of normalized URLs (ignores blanks)."""
    return {normalize_url(line) for line in (text or "").splitlines() if line.strip()}


def fetch_public_list(url=None, client=None):
    """Fetch + parse the public list. `client` is injectable for tests."""
    url = url or PUBLIC_LIST_URL
    http = client or httpx.Client(timeout=30.0, headers={"User-Agent": settings.WATCHER["USER_AGENT"]})
    try:
        resp = http.get(url)
        resp.raise_for_status()
        return parse_list(resp.text)
    finally:
        if client is None:
            http.close()


def db_site_urls():
    """Every URL already known to the private DB (any status), normalized."""
    return {normalize_url(u) for u in Site.objects.values_list("base_url", flat=True)}


def render_agencies_txt(urls):
    """Sorted, newline-terminated file body from an iterable of URLs."""
    cleaned = sorted({normalize_url(u) for u in urls if normalize_url(u)})
    return "\n".join(cleaned) + "\n" if cleaned else ""


def _git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True)


def open_public_list_pr(urls_to_add, repo=PUBLIC_REPO):
    """Open a PR on the public repo appending `urls_to_add` to agencies.txt.

    Clones the public repo, merges + re-sorts the file on a branch, pushes, and
    opens a PR (never a direct push to its main). Returns the PR URL. Tests
    monkeypatch this whole function — no live git/gh calls in the suite.
    """
    to_add = sorted({normalize_url(u) for u in urls_to_add if normalize_url(u)})
    if not to_add:
        return None
    tmp = tempfile.mkdtemp(prefix="cpt_")
    try:
        subprocess.run(["gh", "repo", "clone", repo, tmp], check=True, capture_output=True, text=True)
        path = os.path.join(tmp, "agencies.txt")
        existing = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                existing = fh.read()
        merged = parse_list(existing) | set(to_add)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_agencies_txt(merged))
        branch = f"sync/add-{len(to_add)}-url"
        _git(tmp, "checkout", "-b", branch)
        _git(tmp, "add", "agencies.txt")
        _git(tmp, "commit", "-m", f"Add {len(to_add)} agency URL(s) noted in the private DB")
        _git(tmp, "push", "-u", "origin", branch)
        body = "URLs present in the private DB but missing from the public list:\n" + \
            "\n".join(f"- {u}" for u in to_add)
        pr = subprocess.run(
            ["gh", "pr", "create", "-R", repo, "--base", "main", "--head", branch,
             "--title", f"Add {len(to_add)} agency URL(s) from the private DB", "--body", body],
            check=True, capture_output=True, text=True,
        )
        return pr.stdout.strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
