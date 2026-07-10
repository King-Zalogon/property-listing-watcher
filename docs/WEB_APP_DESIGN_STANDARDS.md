# WEB_APP_DESIGN_STANDARDS.md

> **Audience:** Claude Code (or any coding agent) building or modifying web applications for this user.
> **Status:** v1.0 — 2026-07-08
> **Keywords:** MUST / MUST NOT = non-negotiable. SHOULD = default, deviate only with a stated reason in the report. MAY = optional.

---

## 0. Context & Priorities

These apps are primarily **operator interfaces**: tools the owner (a single technical user) uses to interact with his own solutions (monitors, dashboards, ML tools, games' tooling). This changes the design priorities versus a public consumer product:

1. **Efficiency first.** The primary metric is *actions-to-outcome*: the operator MUST reach the most frequent outcome with the minimum number of clicks/keystrokes. Optimize for the expert daily user, not the first-time visitor.
2. **Responsive is mandatory.** Every app MUST be usable on mobile (~360px), tablet, and desktop. Mobile-first CSS.
3. **Accessibility WCAG 2.2 Level AA** is the baseline (Section 7). It is cheap to do from the start and expensive to retrofit.
4. **Performance budgets** (Section 8) are part of "done", not an afterthought.
5. **Zero budget.** Only free/open-source tooling, system fonts or free fonts (Google Fonts self-hosted or system stack), no paid services, no paid icon sets (use Lucide, Heroicons, or inline SVG).

Conflict resolution order: user's explicit instruction in the prompt > this document > framework defaults > aesthetics.

---

## 1. Non-Negotiable Checklist (Definition of Done — UI)

Before reporting a UI task as complete, verify ALL of the following:

- [ ] Renders correctly at 360px, 768px, 1024px, 1440px widths (no horizontal scroll, no overlapping elements).
- [ ] Every interactive element reachable and operable by keyboard alone; visible focus indicator; logical tab order.
- [ ] Text contrast ≥ 4.5:1 (normal) / 3:1 (large ≥24px or ≥18.5px bold); UI component contrast ≥ 3:1.
- [ ] Touch/click targets ≥ 24×24 CSS px (prefer 44×44 for primary mobile actions) — WCAG 2.2 SC 2.5.8.
- [ ] All async operations show a loading state; all failures show an actionable error message; all lists have an empty state.
- [ ] No layout shift from images/media (explicit `width`/`height` or `aspect-ratio` on all media).
- [ ] Destructive/irreversible actions require confirmation; reversible actions offer undo instead of confirmation when feasible.
- [ ] Dark and light theme both work if theming is in scope (Section 5); if only one theme, it follows the token rules.
- [ ] Lighthouse (or equivalent) run on the main view: Performance ≥ 90, Accessibility ≥ 95 in a local production build. Report the scores.
- [ ] State the assumptions made and any deviations from this document in the closing report.

---

## 2. UX Principles (decision rules, not theory)

Apply these as concrete rules when making layout/interaction decisions:

| Principle | Rule for implementation |
|---|---|
| Hick's Law | Max **one primary CTA per view**. Secondary actions visually subordinate. Hide advanced/rare options behind progressive disclosure (menus, "Advanced" sections, expandable panels). |
| Fitts's Law | Frequent actions get big, close targets. On mobile, primary actions live in the bottom half of the screen (thumb zone). Never put a frequent action in a tiny icon in a corner. |
| Jakob's Law | Use standard patterns: logo top-left links home, search top-right or ⌘K, gear = settings, trash = delete, sidebar = section nav. Do NOT invent novel interaction patterns for standard operations. |
| Chunking | Group related info into labeled blocks of ~3–5 items. NOTE: the classic "7±2" figure is outdated; modern working-memory research points to ~4 chunks. The actionable rule is: group and label, don't enumerate long flat lists. |
| Tesler's Law | Complexity that can't be removed goes to the backend/defaults, not to the user. Compute, infer, and pre-fill everything possible. |
| Paradox of the active user | Users won't read docs. The UI must be learnable by safe trial and error: previews, undo, no irreversible surprises. |

### Nielsen's 10 heuristics → implementation checklist

1. **System status visible:** every action >100ms gets feedback (spinner, skeleton, progress text like "Saving…"). Long jobs (>2s) get progress or step indication. Disable-and-spin the submit button during requests to prevent double-submit.
2. **Speak the user's language:** error messages in plain language with a next step. Never surface raw exceptions, status codes alone, or internal field names.
3. **User control & freedom:** provide Undo where feasible; Cancel always visible in flows; Escape closes modals; breadcrumbs or clear back-navigation in nested views.
4. **Consistency:** one design-token system per app (Section 5); same verb = same button label everywhere ("Save" → toast "Saved"); same component for the same job.
5. **Error prevention:** disable invalid options instead of erroring after the fact (e.g., end-date picker can't precede start-date); smart defaults; confirm destructive actions with explicit consequence text ("This will delete 42 records").
6. **Recognition over recall:** show recent items, autocomplete inputs, keep filter state visible, never require remembering values across screens (also WCAG 3.3.7 Redundant Entry).
7. **Flexibility & efficiency:** keyboard shortcuts for the top operator actions (Section 3.3); sensible tab order in forms so Enter submits.
8. **Minimalist aesthetic:** every element must justify itself. When something needs emphasis, remove competitors rather than adding decoration (bigger type + more whitespace > extra icons/colors).
9. **Error recovery:** errors state what happened + why (if known) + how to fix, with an inline retry/fix action. Semantic colors: red = error, amber = warning, green = success, blue = info — always paired with an icon or text, never color alone.
10. **Help & docs:** tooltips on non-obvious controls; a short README-level "how to use" if the app has non-trivial workflows. Help affordance in a consistent location on every screen (WCAG 3.2.6).

---

## 3. Operator-Efficiency Rules (this user's #1 requirement)

These rules exist to minimize the number of actions per outcome:

### 3.1 Defaults and memory
- Every form field that CAN have a sensible default MUST have one.
- The app MUST remember operator context between sessions where it matters: last-used filters, sort order, selected project/tab, theme. Persist in `localStorage` (or backend if one exists). *(Exception: Claude.ai artifacts don't support localStorage — use in-memory state there.)*
- Re-opening the app SHOULD land on the most-used view, not a splash/landing page.

### 3.2 Fewer screens, fewer clicks
- Prefer **inline editing** over navigate → edit page → save → navigate back.
- Prefer **single-view dashboards** with progressive disclosure over multi-page wizards. If a wizard is unavoidable, steps MUST be clickable to jump, and state MUST auto-save.
- Provide **bulk actions** on any list the operator manages (select-all + action bar).
- Frequent multi-step operations SHOULD be collapsed into one-click macros ("Run full check", "Sync & report").
- Optimistic UI for low-risk mutations: update immediately, reconcile in background, roll back with a toast on failure.

### 3.3 Keyboard support (desktop)
- `Enter` submits the focused form; `Escape` cancels/closes.
- Provide shortcuts for the 3–5 most frequent actions; document them in a `?`-triggered shortcut overlay or tooltip.
- A command palette (⌘K / Ctrl+K) MAY be added in apps with many actions; it's usually cheaper than more navigation UI.

### 3.4 Information density
- Operator tools favor **higher density than consumer defaults**: compact tables, horizontal label layouts on desktop forms (Section 6), summary stats above the fold.
- Critical values (alerts, failures, deltas) MUST be visually salient by *removing* surrounding noise and using size/weight — not by adding badges everywhere.

---

## 4. Layout, Navigation & Responsive Strategy

### 4.1 Navigation
- **Data-dense app with ≥4 sections:** persistent left sidebar on desktop, collapsible to icons; on mobile it becomes a drawer (hamburger) or bottom tab bar (≤5 destinations).
- **Simple app (≤3 sections):** top navbar or tabs. Don't build a sidebar you don't need.
- Max **3 levels** of navigation hierarchy. Deeper than that → restructure the IA.
- Current location MUST always be indicated (active state in nav + page title).

### 4.2 Responsive rules
- **Mobile-first CSS**: base styles for narrow screens, enhance upward with `min-width` media queries.
- Standard breakpoints (align to framework if using one, e.g. Tailwind): `640 / 768 / 1024 / 1280`.
- Layout primitives: CSS Grid for page-level layout, Flexbox for component-level alignment. Use `gap`, never margin-hacks between siblings.
- Fluid type/space where useful: `clamp()` for headings and section padding.
- Tables on mobile: horizontal scroll within a container with sticky first column, OR reflow to cards — choose per table, never let the page itself scroll horizontally.
- Respect `prefers-reduced-motion`: wrap non-essential animation in `@media (prefers-reduced-motion: no-preference)`.
- Content MUST work in both portrait and landscape (don't lock orientation).

### 4.3 Container queries (component-level responsiveness)
- For reusable components that can live in both wide and narrow slots (cards, panels, charts), prefer **container queries** over viewport media queries: the component adapts to its container, not the screen.
```css
.card-wrapper { container-type: inline-size; }
@container (min-width: 400px) {
  .card { grid-template-columns: auto 1fr; }
}
```
- **Gotcha:** implicit CSS Grid cells are not real boxes — a container query inside a grid cell will measure the grid, not the cell. Wrap each grid item in an explicit wrapper element with `container-type: inline-size`.
- Container queries are Baseline-supported in all modern browsers; use them freely. Viewport media queries remain correct for page-level layout (sidebar collapse, nav switching).

---

## 5. Design Tokens & Theming

### 5.1 Token system (mandatory)
All colors, spacing, radii, shadows, and font sizes MUST be defined once as CSS custom properties (or the framework's token config, e.g. Tailwind theme) and referenced everywhere. No hardcoded hex values in components.

```css
:root {
  /* Semantic tokens, not raw color names */
  --color-bg: #FAFAF8;
  --color-surface: #FFFFFF;
  --color-text: #1A1A1A;
  --color-text-muted: #5C5C5C;
  --color-primary: /* per-project */;
  --color-danger: #C0392B;
  --color-warning: #B7791F;
  --color-success: #2F7D46;
  --color-border: #E2E2DE;
  --radius: 8px;
  --space-1: 4px; --space-2: 8px; --space-3: 12px;
  --space-4: 16px; --space-6: 24px; --space-8: 32px;
  --shadow-1: 0 1px 3px rgb(0 0 0 / .08);
}
```
- Spacing scale: **4px base grid**. All padding/margin/gaps are multiples of 4.
- One `--radius` value per app (plus maybe a `--radius-full` for pills). Consistency > variety.

### 5.2 Dark mode (when in scope)
Implement via a `[data-theme="dark"]` attribute (or `prefers-color-scheme` with manual override) that swaps token values only — components never know which theme is active.

Rules:
- Background base: **never pure black `#000000`** → use deep dark gray (`#121212`–`#1A1A1A`).
- Primary text: **never pure white `#FFFFFF`** → use `#E0E0E0`–`#F0F0F0` (prevents halation/glare, keeps ≥4.5:1).
- Brand/semantic colors: **desaturate ~10–20%** relative to their light-mode values so they don't vibrate on dark surfaces.
- Elevation = lightness, not shadows. Four levels:

| Level | Use | Approx. |
|---|---|---|
| 1 Base | App background | `#121212` |
| 2 Raised | Cards, sidebar | `#1E1E1E` |
| 3 Elevated | Hover states, active panels | `#2A2A2A` |
| 4 Overlay | Modals, dropdowns, tooltips | `#333333` |

### 5.3 Typography
- Body: 16px minimum (14px acceptable in dense data tables only). Line-height 1.5 for prose, 1.2–1.3 for headings.
- One or two typefaces max: a body/UI face + optionally a display face. Free options only. System stack (`system-ui, -apple-system, Segoe UI, Roboto, sans-serif`) is a perfectly good default and costs 0 bytes.
- If loading a webfont: self-host, `font-display: swap`, preload the main weight, and pick a fallback with similar metrics to limit CLS.
- Establish a type scale (e.g. 13/14/16/18/22/28/36) as tokens; don't invent sizes per component.
- Visual identity note: avoid producing the same generic look every time (cream background + serif display + terracotta accent is an overused AI-default). Derive palette/type from the project's actual subject, then apply it through the token system.

---

## 6. Components: Forms, Tables, Feedback

### 6.1 Forms
- **Labels:** always visible (never placeholder-as-label). Vertical label-above-field is the default (best for mobile and scanning). For dense desktop data-entry screens, a compact mode with left-aligned horizontal labels MAY be used.
- Group related fields with `<fieldset>` + `<legend>` (or equivalent semantic grouping).
- Validation: inline, on blur or on submit — not on every keystroke for incomplete input. Error text next to the field + `aria-describedby` + `aria-invalid`.
- Never ask twice for data already provided in the same flow (WCAG 3.3.7): auto-fill or offer selection.
- Use correct input types (`type="email" | number | date"`, `inputmode`, `autocomplete` attributes) — this is free mobile UX.
- Submit button states: default → loading (disabled + spinner + "Saving…") → success feedback. Errors keep the user's input intact, always.
- Login (if any): support password managers (proper `autocomplete` attrs), allow paste, no cognitive puzzles (WCAG 3.3.8 AA).

### 6.2 Data tables
- Row height by density: default **40–48px**; compact **32px** for high-density comparison views; **≥48px** if rows are touch targets on mobile.
- Sticky header on scroll. Right-align numeric columns, tabular numerals (`font-variant-numeric: tabular-nums`).
- Sortable columns: persistent sort icon only on the active column; inactive columns show the affordance on hover/focus.
- Row actions: overflow menu (⋯) visible by default; hover-only reveal is acceptable only in dense desktop views.
- Every table needs: loading skeleton, empty state (with a CTA when applicable), and error state with retry.
- Pagination or virtualization for >~100 rows; never render unbounded lists.

### 6.3 Feedback patterns
- **Toasts** for async confirmations (auto-dismiss 4–6s, with Undo when applicable). **Inline messages** for form/context errors. **Modals** only for decisions that must block (confirmation of destructive action, critical input).
- **Skeletons** for initial content loads; **spinners** for actions; **progress** (bar or steps) for anything >2–3s.
- Empty states MUST say what the section is for and how to add the first item.

---

## 7. Accessibility — WCAG 2.2 Level AA (baseline)

WCAG 2.2 (Oct 2023) is the current standard; regulations (EAA/EN 301 549, Section 508 guidance) reference Level AA. Meeting AA = meeting all A + AA criteria.

### 7.1 Structural basics (covers most of Level A)
- Semantic HTML first: `<nav> <main> <header> <button> <table>`… A `<div onclick>` is a bug. Real `<button>` for actions, real `<a>` for navigation.
- One `<h1>` per view; heading levels don't skip.
- All images: `alt` (empty `alt=""` if decorative). All form controls: programmatically associated `<label>`.
- Never convey meaning by color alone (add icon/text/pattern).
- `lang` attribute on `<html>`. Page `<title>` describes the view.

### 7.2 Keyboard & focus
- Everything operable by keyboard; no traps; modals trap focus while open and return it on close.
- Visible focus indicator, e.g. `outline: 2px solid var(--color-primary); outline-offset: 2px;` on `:focus-visible`. Never `outline: none` without a replacement.
- Focused elements MUST NOT be fully hidden behind sticky headers/footers (WCAG 2.4.11 — add `scroll-padding-top` matching sticky header height).

### 7.3 WCAG 2.2 additions to implement by default
(9 new criteria vs 2.1; 4.1.1 Parsing was removed)

| SC | Level | Rule |
|---|---|---|
| 2.4.11 Focus Not Obscured (Min) | AA | Focused element at least partially visible; watch sticky bars. |
| 2.5.7 Dragging Movements | AA | Any drag interaction (reorder, sliders, kanban) MUST have a single-pointer alternative (↑/↓ buttons, +/− steppers). |
| 2.5.8 Target Size (Minimum) | AA | Targets ≥ 24×24 CSS px or sufficiently spaced. |
| 3.2.6 Consistent Help | A | Help mechanism in the same place on every page. |
| 3.3.7 Redundant Entry | A | Don't re-ask for info within a process. |
| 3.3.8 Accessible Authentication (Min) | AA | No memorization/transcription tests to log in; allow paste & password managers. |

### 7.4 ARIA — only where HTML falls short
Rule of thumb: **no ARIA is better than wrong ARIA**. Prefer native elements. For custom widgets, follow the WAI-ARIA Authoring Practices patterns exactly. The two most common in these apps:

**Autocomplete/combobox:** input has `role="combobox"`, `aria-expanded` toggling, `aria-controls` → listbox id; list has `role="listbox"`, options `role="option"` + `aria-selected`; DOM focus stays on the input, visual focus tracked via `aria-activedescendant`; ↑/↓ navigate, `Enter` accepts, `Escape` closes. (Or just use a well-maintained accessible library component — preferred.)

**Keyboard-sortable list (drag alternative):** focus item → `Space` grabs (announce politely via live region) → ↑/↓ move → `Space` drops / `Escape` cancels. Or simpler: visible per-row up/down buttons, which also satisfies 2.5.7.

- Use `aria-live="polite"` regions for async status updates (e.g., "3 results loaded", "Saved").

### 7.5 Verification
- Run an automated pass (axe-core / Lighthouse a11y) — catches ~30–50% of issues.
- Manually tab through the primary user journey once per feature. Automated tools cannot catch focus-order and keyboard-trap issues.

---

## 8. Performance Budgets (Core Web Vitals)

Official "good" thresholds at p75 (Google, current as of mid-2026): **LCP ≤ 2.5s · INP ≤ 200ms · CLS ≤ 0.1**. Target them in local Lighthouse runs on production builds; for internal tools there's no SEO stake, but the same numbers define "feels fast".

### 8.1 INP (responsiveness — the one JS-heavy apps fail)
INP replaced FID (March 2024) and measures the worst interaction latency across the whole session, in three phases:

1. **Input delay** — main thread busy. Fixes: code-split (route/component level), defer non-critical scripts, avoid megabundle, avoid global catch-all event listeners.
2. **Processing** — heavy handlers. Fixes: handlers do only what's needed to update UI; move CPU-heavy work (parsing, image processing, ML inference) to Web Workers; for unavoidable long loops, chunk and yield (`await scheduler.yield()` where available, else `setTimeout(0)`).
3. **Presentation delay** — rendering cost. Fixes: avoid **layout thrashing** — batch all DOM reads, then all writes:

```js
// BAD: read-write-read-write forces synchronous reflow each iteration
// GOOD:
const width = container.offsetWidth;          // all reads first
cards.forEach(c => c.style.width = `${width}px`); // then all writes
```
Also: keep DOM shallow, `content-visibility: auto` for heavy below-the-fold sections, CSS transforms/opacity for animation (never animate layout properties like `width`/`top`).

### 8.2 LCP & CLS
- LCP: optimize the hero/main content — preload the LCP image (`fetchpriority="high"`), modern formats (WebP/AVIF), no render-blocking CSS/JS for above-the-fold, SSR/static render where the stack allows.
- CLS: explicit dimensions or `aspect-ratio` on every image/iframe/embed; reserve space for async content (skeletons with final dimensions); `font-display: swap` + metric-compatible fallback.

### 8.3 General budgets
- Initial JS ≤ ~200KB gzipped for typical operator apps. Justify anything larger in the report.
- Images: lazy-load below the fold (`loading="lazy"`), responsive `srcset` when serving photos.
- Dependencies: every new package must earn its place (Section 9 licensing rules also apply). Prefer platform features over libraries (native `<dialog>`, `fetch`, CSS instead of JS animation libs).

---

## 9. Process Rules for the Agent

1. **Before building a view:** state (briefly, in your plan) the view's single job, the primary action, and the expected device mix. Design the primary action path first; everything else is secondary.
2. **Component reuse:** check for an existing component/token before creating a new one. Duplicated one-off styles are a defect.
3. **Libraries:** prefer a small set of well-maintained, accessibility-audited components (e.g., shadcn/ui, Radix primitives, or the framework's native equivalents) over hand-rolling complex widgets (comboboxes, dialogs, menus). MIT/Apache-2.0/BSD licenses only; check maintenance activity.
4. **States are part of the feature:** a feature is not done without loading, empty, error, and success states. Include them in the same PR.
5. **Test what you claim:** run the app, resize to mobile width, tab through with the keyboard, run Lighthouse on the production build. Include actual numbers/results in the structured closing report (per the standard report format for all prompts).
6. **Deviation protocol:** if a rule here conflicts with the task, framework constraints, or produces a worse result, deviate — but record it explicitly in the report: *rule, deviation, reason*.

---

## Appendix A — Quick reference

```
Spacing: 4px grid → 4/8/12/16/24/32/48/64
Type scale: 13/14/16/18/22/28/36 (body = 16)
Breakpoints: 640 / 768 / 1024 / 1280 (mobile-first)
Touch targets: ≥24px (AA), prefer 44px on mobile primaries
Contrast: 4.5:1 text, 3:1 large text & UI components
Dark bg: #121212 base, never #000; text #E0E0E0–#F0F0F0, never #FFF
CWV "good": LCP ≤2.5s · INP ≤200ms · CLS ≤0.1
Nav depth: ≤3 levels
Primary CTA: 1 per view
Every async op: loading + error + empty + success states
```

## Appendix B — Sources of truth
- WCAG 2.2: https://www.w3.org/TR/WCAG22/ (new-in-2.2: https://www.w3.org/WAI/standards-guidelines/wcag/new-in-22/)
- WAI-ARIA Authoring Practices: https://www.w3.org/WAI/ARIA/apg/
- Core Web Vitals: https://web.dev/articles/vitals
- NN/g complex-application guidelines & usability heuristics: https://www.nngroup.com/
- Reference design systems for patterns (not for copying visuals): IBM Carbon, Salesforce Lightning, Material 3
