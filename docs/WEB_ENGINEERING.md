# Viewer engineering

The viewer remains a static ES-module app. Production uses the existing
`web/build-config.mjs`; no bundler, npm runtime dependency or deployment setting
change is required.

- `app.js`: route selection and translated shell. Optional views import on demand.
- `runtime.js`: navigation sequence and guarded painting; views never import app.js.
- `shell.js`: sign-in/out, version and per-session badge.
- `views/`: Matches, All, Listing, Map, Market, Account, Searches, Sites, Requests.
- `listing-ui.js`: shared safe DOM cards, facts and badges.
- `listing-state.js`, `navigation-state.js`: pure grouping, sorts, URL/visit rules.
- `visits.js`: persistence of the pure visit transition.
- `api.js`: authenticated transport/query boundary. Only the public key is used.

Use `npm ci` then `npm run check`. ESLint checks every owned module, including
nested views. Prettier checks the same code. TypeScript checks all owned JS with
JSDoc, including concrete DOM element types and request options. This starts with
`strict: false` for the legacy payload-heavy views; it is **not a claim that every
REST response has runtime schema validation or strict nullability**. New shared
interfaces should receive explicit types, and strictness can grow by module.
Vendored Leaflet stays unmodified and has its independent hash test.

Node tests cover sorting missing values, property grouping, URL parsing, visit
thresholds, paging and market/negotiation helpers; pytest retains JS/Python parity.
Both full check scripts run the npm checks and authenticated local-demo mobile
Lighthouse (95/95, on every main page: Matches, listing, Compare, Mercado, All, Searches, Sites). Reports and traces are ignored under .reports/. Static gzip
budgets cover all shipped JS (200 KB) and CSS (50 KB), including vendor assets.

The initial HTML preloads the eager module graph. Leaflet and optional views load
only when visited. The loading shell reserves the header and main's space so the
arrival of data does not move the whole page. UI hierarchy and final layout are
preserved. CSS tokens in the first block of styles.css remain the source for
spacing, colours, borders and radii; use WEB_APP_DESIGN_STANDARDS.md before adding
new values. Do not delete selectors based solely on static searches: views create
classes dynamically and both themes/states must be captured before removal.
