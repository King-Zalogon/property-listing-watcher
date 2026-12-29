"""Capture the local UI with headless Chromium and run light design audits.

Used by ``manage.py screenshot_ui``. Each scenario gets its own throwaway
SQLite DB (via PW_DB_PATH) and its own ``runserver`` on a free port, so the real
database and any running instance are never touched. Every page is captured
per viewport x theme, and each capture is checked for common problems that are
easy to miss by eye: horizontal overflow, low text contrast, unlabeled form
controls, nameless buttons/links, tiny tap targets (mobile), console errors and
HTTP errors. Results land in ``<out>/report.md`` + ``report.json``.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .demo_data import DEMO_PASSWORD, DEMO_USER

# name -> path. "login" is captured logged out; everything else logged in.
PAGES = {
    "login": "/admin/login/",
    "matches": "/",
    "criteria": "/criteria/",
    "duplicates": "/duplicates/",
    "all": "/all/",
    "sites": "/sites/",
    "site_health": "/sites/1/health/",  # demo site 1 (Hakim): surface coverage below its usual
    "runs": "/runs/",
    "listing": "/listing/2/",  # demo listing 7002: three prices over 12 days
    "candidates": "/candidates/",
    "settings": "/settings/",
    "shutdown": "/shutdown/",  # GET only renders the confirm page
    "admin": "/admin/",
}
VIEWPORTS = {
    "desktop": {"width": 1440, "height": 900},
    "tablet": {"width": 820, "height": 1180},
    "mobile": {"width": 390, "height": 844},
}
THEMES = ("dark", "light")
# Stock Django admin pages: captured for completeness, but their styling is
# Django's, so automated findings there are noise rather than actionable.
UNAUDITED_PAGES = {"login", "admin"}
# Pages that need demo rows to exist (they would 404 in the empty scenario).
DEMO_ONLY_PAGES = {"listing", "listing_open", "site_health"}

# The web viewer (web/, served by the local Supabase emulator). Hash routes;
# the ?p= query forces a real page load per capture.
WEB_PAGES = {
    "login": "/?p=login#/",
    "matches": "/?p=matches#/",
    "all": "/?p=all#/all",
    "market": "/?p=market#/market",
    "map": "/?p=map#/map",
    "searches": "/?p=searches#/searches",
    "welcome": "/?p=welcome#/welcome",
    "start": "/?p=start#/start",
    "account": "/?p=account#/account",
    "feedback": "/?p=feedback#/feedback",
    "listing": "/?p=listing#/listing/2",
    "compare": "/?p=compare#/compare?ids=2,3,6",
    "sites": "/?p=sites#/sites",
    "requests": "/?p=requests#/requests",
    # The same pages with every closed section and filter panel opened (Issue #426): what a page folds away
    # must pass the audit too.
    "all_open": "/?p=all_open#/all",
    "matches_open": "/?p=matches_open#/",
    "listing_open": "/?p=listing_open#/listing/2",
    "searches_open": "/?p=searches_open#/searches",
    "sites_open": "/?p=sites_open#/sites",
}
_OPEN_ALL_JS = """() => {
  document.querySelectorAll('main details:not([open])').forEach(d => { d.open = true; });
  document.querySelectorAll('main .filter-toggle[aria-expanded=false]').forEach(b => b.click());
}"""
TILE_URL = "https://tile.openstreetmap.org/**"
_BLANK_TILE = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


def serve_blank_tile(route):
    route.fulfill(status=200, content_type="image/png", body=_BLANK_TILE)


TARGETS = ("local", "web")
SCENARIOS = ("demo", "empty")

# WCAG 2.2 AA: 4.5:1 body text, 3:1 large text; 24x24 CSS px target size.
_AUDIT_JS = r"""
(isMobile) => {
  const out = {overflow: [], contrast: [], unlabeled: [], nameless: [], small_targets: [], leaked_values: []};
  const vw = document.documentElement.clientWidth;
  const visible = el => {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    // checkVisibility: what a closed <details> holds still has a box, but nobody can see or reach it.
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && el.checkVisibility();
  };
  const desc = el => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    const cls = (el.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean).slice(0, 2);
    if (cls.length) s += '.' + cls.join('.');
    const t = (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    return t ? `${s} "${t}"` : s;
  };
  // Horizontal overflow: page-level, then the widest offending elements that
  // are not inside an intentional scroll container.
  const inScroller = el => {
    for (let p = el.parentElement; p; p = p.parentElement) {
      const ox = getComputedStyle(p).overflowX;
      if (ox === 'auto' || ox === 'scroll' || ox === 'hidden') return true;
    }
    return false;
  };
  if (document.documentElement.scrollWidth > vw + 1) {
    out.overflow.push(`page scrolls horizontally: ${document.documentElement.scrollWidth}px > ${vw}px`);
    for (const el of document.body.querySelectorAll('*')) {
      const r = el.getBoundingClientRect();
      if (r.right > vw + 1 && visible(el) && !inScroller(el) && out.overflow.length < 8)
        out.overflow.push(`${desc(el)} extends to ${Math.round(r.right)}px`);
    }
  }
  // Data tables that need sideways scrolling on wide screens hide columns
  // (on phones a scrolling table is an accepted fallback, so skip there).
  if (!isMobile) {
    for (const el of document.querySelectorAll('.table-wrap')) {
      if (el.scrollWidth > el.clientWidth + 1)
        out.overflow.push(`${desc(el)} scrolls sideways: ${el.scrollWidth}px content in ${el.clientWidth}px`);
    }
  }
  // Text contrast against the first opaque ancestor background.
  const parse = c => { const m = c.match(/[\d.]+/g); return m ? m.map(Number) : null; };
  const lum = ([r, g, b]) => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); };
    return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
  const bgOf = el => {
    for (let e = el; e; e = e.parentElement) {
      const c = parse(getComputedStyle(e).backgroundColor);
      if (c && (c.length < 4 || c[3] > 0.9)) return c;
      if (getComputedStyle(e).backgroundImage !== 'none') return null;  // can't judge
    }
    return [255, 255, 255];
  };
  const seen = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!el || !n.textContent.trim() || seen.has(el) || !visible(el)) continue;
    seen.add(el);
    const cs = getComputedStyle(el), fg = parse(cs.color), bg = bgOf(el);
    if (!fg || !bg) continue;
    const alpha = fg.length > 3 ? fg[3] : 1;
    const mixed = fg.slice(0, 3).map((v, i) => v * alpha + bg[i] * (1 - alpha));
    const [a, b] = [lum(mixed), lum(bg)];
    const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    const size = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight) >= 700;
    const need = (size >= 24 || (bold && size >= 18.66)) ? 3 : 4.5;
    if (ratio < need && out.contrast.length < 15)
      out.contrast.push(`${desc(el)} ${ratio.toFixed(2)}:1 (needs ${need}:1)`);
  }
  // Programming values leaking into the page ("null", "undefined", "NaN",
  // "[object Object]"): a rendering bug, never intended copy.
  const leak = /(^|[^\w])(null|undefined|NaN|\[object Object\])([^\w]|$)/;
  const lw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = lw.nextNode(); n; n = lw.nextNode()) {
    const el = n.parentElement;
    if (!el || ['SCRIPT', 'STYLE', 'CODE', 'TEXTAREA'].includes(el.tagName) || !visible(el)) continue;
    if (leak.test(n.textContent) && out.leaked_values.length < 10)
      out.leaked_values.push(`${desc(el)}: "${n.textContent.trim().slice(0, 60)}"`);
  }
  // Form controls without an accessible label.
  for (const el of document.querySelectorAll('input, select, textarea')) {
    if (el.type === 'hidden' || el.type === 'submit' || el.type === 'button' || !visible(el)) continue;
    const labelled = el.labels?.length || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.title;
    if (!labelled) out.unlabeled.push(desc(el) + (el.name ? ` [name=${el.name}]` : ''));
  }
  // Buttons / links with no accessible name.
  for (const el of document.querySelectorAll('a[href], button, input[type=submit]')) {
    if (!visible(el)) continue;
    const name = (el.innerText || el.value || el.getAttribute('aria-label') || el.title || '').trim();
    if (!name && !el.querySelector('img[alt]:not([alt=""])')) out.nameless.push(desc(el));
  }
  // Tap targets below 24x24 on mobile (inline text links are exempt per WCAG).
  if (isMobile) {
    for (const el of document.querySelectorAll('a[href], button, input:not([type=hidden]), select, summary')) {
      if (!visible(el) || getComputedStyle(el).display === 'inline') continue;
      const r = el.getBoundingClientRect();
      if ((r.width < 24 || r.height < 24) && out.small_targets.length < 10)
        out.small_targets.push(`${desc(el)} ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
  }
  return out;
}
"""


@dataclass
class Shot:
    scenario: str
    page: str
    viewport: str
    theme: str
    path: str
    status: int = 0
    console_errors: list = field(default_factory=list)
    findings: dict = field(default_factory=dict)
    visual: str = ""        # vs --compare baseline: "", "new", "same", "changed"
    changed_pct: float = 0.0
    diff_path: str = ""

    @property
    def issue_count(self):
        return len(self.console_errors) + sum(len(v) for v in self.findings.values()) + (
            1 if self.status >= 400 else 0)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_listening(port, proc, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("runserver exited during startup")
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.3)
    raise RuntimeError("runserver did not start in time")


class _Server:
    """A throwaway DB + runserver for one scenario."""

    def __init__(self, base_dir, scenario):
        self.base_dir = Path(base_dir)
        self.scenario = scenario
        self.tmp = tempfile.mkdtemp(prefix="pw-shots-")
        self.env = {**os.environ, "PW_DB_PATH": str(Path(self.tmp) / "demo.sqlite3"),
                    "PW_NOTIFIER": "none", "PYTHONUNBUFFERED": "1"}
        self.port = _free_port()
        self.proc = None

    def _manage(self, *args):
        subprocess.run([sys.executable, "manage.py", *args], cwd=self.base_dir,
                       env=self.env, check=True, capture_output=True, text=True)

    def __enter__(self):
        self._manage("migrate", "-v0")
        self._manage("seed_demo", *(["--empty"] if self.scenario == "empty" else []))
        self.proc = subprocess.Popen(
            [sys.executable, "manage.py", "runserver", "--noreload", f"127.0.0.1:{self.port}"],
            cwd=self.base_dir, env=self.env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _wait_listening(self.port, self.proc)
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *exc):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        shutil.rmtree(self.tmp, ignore_errors=True)


def _login_state(browser, base_url):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(f"{base_url}/admin/login/?next=/")
    page.fill("#id_username", DEMO_USER)
    page.fill("#id_password", DEMO_PASSWORD)
    page.click("input[type=submit]")
    page.wait_for_url(f"{base_url}/")
    state = ctx.storage_state()
    ctx.close()
    return state


class _Target:
    """What to capture: the local Django UI or the web viewer."""

    def __init__(self, name):
        self.name = name
        self.pages = PAGES if name == "local" else WEB_PAGES
        # Stock Django admin pages aren't ours to fix; the web login page is.
        self.unaudited = UNAUDITED_PAGES if name == "local" else set()
        self.prefix = "" if name == "local" else "web/"

    def server(self, base_dir, scenario):
        if self.name == "local":
            return _Server(base_dir, scenario)
        from .cloudstack import DemoCloud
        return _WebServer(DemoCloud(empty=scenario == "empty"))

    def login(self, browser, base_url):
        return _login_state(browser, base_url) if self.name == "local" else _web_login_state(browser, base_url)

    def ready(self, page):
        if self.name == "web":  # the SPA renders after its data fetches
            page.wait_for_selector("main h1", timeout=15000)


class _WebServer:
    def __init__(self, cloud):
        self.cloud = cloud

    def __enter__(self):
        return self.cloud.__enter__().url

    def __exit__(self, *exc):
        self.cloud.__exit__(*exc)


def _web_login_state(browser, base_url):
    from .cloudstack import DEMO_VIEWER
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(f"{base_url}/")
    page.fill("#email", DEMO_VIEWER[0])
    page.fill("#password", DEMO_VIEWER[1])
    page.click("button[type=submit]")
    page.wait_for_selector(".topbar:not([hidden])")
    state = ctx.storage_state()
    ctx.close()
    return state


def capture(base_dir, out_dir, pages=None, viewports=None, themes=None,
            scenarios=("demo",), audit=True, log=print, compare_to=None, target="local"):
    """Capture screenshots; returns the list of Shot results.

    ``compare_to``: a previous output folder; each capture is pixel-diffed
    against the same file there (see ``compare``)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # optional dev dependency
        raise RuntimeError(
            "Playwright is not installed. Run: pip install -r requirements-dev.txt "
            "&& python -m playwright install chromium") from exc

    target = _Target(target)
    pages = [p for p in (pages or list(target.pages)) if p in target.pages]
    viewports = viewports or ["desktop", "mobile"]
    themes = themes or list(THEMES)
    out_dir = Path(out_dir)
    if compare_to and Path(compare_to).resolve() == out_dir.resolve():
        raise RuntimeError("--compare must point at a different folder than --out "
                           "(the output folder is wiped before capturing).")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    shots = []
    with sync_playwright() as pw:
        # PW_CHROMIUM_EXECUTABLE lets an environment with a preinstalled
        # Chromium (e.g. a cloud dev container) skip `playwright install`.
        browser = pw.chromium.launch(
            executable_path=os.environ.get("PW_CHROMIUM_EXECUTABLE") or None)
        try:
            for scenario in scenarios:
                with target.server(base_dir, scenario) as base_url:
                    state = target.login(browser, base_url)
                    for vp in viewports:
                        for theme in themes:
                            shots += _capture_combo(browser, base_url, state, out_dir,
                                                    scenario, vp, theme, pages, audit, log, target)
        finally:
            browser.close()
    if compare_to:
        compare(shots, out_dir, compare_to)
    write_report(shots, out_dir)
    return shots


def compare(shots, out_dir, baseline_dir, *, tolerance=0.001):
    """Pixel-diff each shot against ``baseline_dir``; write highlighted diffs.

    A shot is "changed" when more than ``tolerance`` (0.1%) of its pixels
    differ or its size changed; the diff image shows the new capture dimmed
    with changed pixels in magenta, under ``<out>/diff/``.
    """
    try:
        from PIL import Image, ImageChops
    except ImportError as exc:
        raise RuntimeError("Pillow is needed for --compare: pip install -r requirements-dev.txt") from exc
    out_dir, baseline_dir = Path(out_dir), Path(baseline_dir)
    for s in shots:
        old_path = baseline_dir / s.path
        if not old_path.exists():
            s.visual = "new"
            continue
        new, old = Image.open(out_dir / s.path).convert("RGB"), Image.open(old_path).convert("RGB")
        w, h = max(new.width, old.width), max(new.height, old.height)
        canvas_new = Image.new("RGB", (w, h), (0, 0, 0))
        canvas_new.paste(new)
        canvas_old = Image.new("RGB", (w, h), (0, 0, 0))
        canvas_old.paste(old)
        mask = ImageChops.difference(canvas_new, canvas_old).convert("L").point(lambda v: 255 if v > 16 else 0)
        changed = mask.histogram()[255] / (w * h)
        s.changed_pct = round(changed * 100, 2)
        if changed <= tolerance and new.size == old.size:
            s.visual = "same"
            continue
        s.visual = "changed"
        dimmed = Image.blend(canvas_new, Image.new("RGB", (w, h), (255, 255, 255)), 0.6)
        dimmed.paste(Image.new("RGB", (w, h), (255, 0, 200)), mask=mask)
        rel = Path("diff") / s.path
        (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        dimmed.save(out_dir / rel)
        s.diff_path = rel.as_posix()


# Playwright intermittently fails a capture with a protocol error that has nothing
# to do with the page (Issue #200; seen on PRs #186/#188). Retry that one error once.
_TRANSIENT_CAPTURE_ERROR = "Unable to capture screenshot"


def _screenshot(page, dest, log, *, pause=1.0):
    """``page.screenshot`` with a single retry on Playwright's transient capture error."""
    try:
        page.screenshot(path=str(dest), full_page=True, animations="disabled")
    except Exception as exc:
        if _TRANSIENT_CAPTURE_ERROR not in str(exc):
            raise
        log(f"  retrying {dest.name}: {_TRANSIENT_CAPTURE_ERROR}")
        time.sleep(pause)
        page.screenshot(path=str(dest), full_page=True, animations="disabled")


def _capture_combo(browser, base_url, state, out_dir, scenario, vp, theme, pages, audit, log,
                   target=None):
    target = target or _Target("local")
    shots = []
    is_mobile = vp == "mobile"
    for logged_in in (False, True):
        names = [p for p in pages if (p == "login") != logged_in
                 and not (scenario != "demo" and p in DEMO_ONLY_PAGES)]
        if not names:
            continue
        ctx = browser.new_context(
            viewport=VIEWPORTS[vp], device_scale_factor=1, is_mobile=is_mobile,
            has_touch=is_mobile, color_scheme=theme,
            storage_state=state if logged_in else None)
        # The app's pre-paint script reads this key, so the theme applies
        # before first paint exactly as it does for a returning user.
        ctx.add_init_script(f"try{{localStorage.setItem('pw-theme','{theme}')}}catch(e){{}}")
        if target.name == "web":
            ctx.route(TILE_URL, serve_blank_tile)        # the map's tiles: no network in an audit
        page = ctx.new_page()
        errors = []
        page.on("console", lambda m, errors=errors: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        for name in names:
            errors.clear()
            resp = page.goto(base_url + target.pages[name], wait_until="networkidle")
            target.ready(page)
            if name.endswith("_open"):
                page.evaluate(_OPEN_ALL_JS)
            rel = Path(f"{target.prefix}{scenario}") / f"{name}--{vp}--{theme}.png"
            dest = out_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            _screenshot(page, dest, log)
            shot = Shot(scenario, name, vp, theme, rel.as_posix(),
                        status=resp.status if resp else 0, console_errors=list(errors))
            if audit and name not in target.unaudited:
                shot.findings = {k: v for k, v in page.evaluate(_AUDIT_JS, is_mobile).items() if v}
            log(f"  {rel.as_posix():45} {'OK' if not shot.issue_count else f'{shot.issue_count} issue(s)'}")
            shots.append(shot)
        ctx.close()
    return shots


_LABELS = {
    "overflow": "Horizontal overflow",
    "contrast": "Low text contrast (WCAG AA)",
    "unlabeled": "Form control without label",
    "nameless": "Button/link without accessible name",
    "small_targets": "Tap target < 24x24px",
    "leaked_values": "null / undefined / NaN shown as text",
}


def write_report(shots, out_dir):
    out_dir = Path(out_dir)
    (out_dir / "report.json").write_text(
        json.dumps([asdict(s) for s in shots], indent=2), encoding="utf-8")
    total = sum(s.issue_count for s in shots)
    lines = ["# UI screenshot report", "",
             f"{len(shots)} screenshot(s), {total} automated finding(s).", "",
             "Automated checks catch only mechanical problems. Review each image "
             "against `docs/WEB_APP_DESIGN_STANDARDS.md` as well.", "",
             "| Screenshot | Status | Findings |", "|---|---|---|"]
    for s in shots:
        lines.append(f"| [{s.path}]({s.path}) | {s.status} | {s.issue_count or '—'} |")
    changed = [s for s in shots if s.visual in ("changed", "new")]
    if any(s.visual for s in shots):
        lines += ["", "## Visual changes vs baseline", ""]
        if not changed:
            lines.append("No visual changes.")
        for s in changed:
            if s.visual == "new":
                lines.append(f"- [{s.path}]({s.path}): new (no baseline)")
            else:
                lines.append(f"- [{s.path}]({s.path}): {s.changed_pct}% of pixels changed "
                             f"— [diff]({s.diff_path})")
    for s in shots:
        if not s.issue_count:
            continue
        lines += ["", f"## {s.path}"]
        if s.status >= 400:
            lines.append(f"- HTTP {s.status}")
        for err in s.console_errors:
            lines.append(f"- Console error: {err}")
        for key, items in s.findings.items():
            lines.append(f"- **{_LABELS.get(key, key)}**")
            lines += [f"  - `{i}`" for i in items]
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
