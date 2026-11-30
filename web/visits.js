import { visitTransition } from "./navigation-state.js";
import { api } from "./api.js";
import { hasChosenLang, setLang } from "./i18n.js";

// ---- since your last visit (Issue #159) -------------------------------------------------

// Records this visit and returns the baseline to compare against (the visit before this one), or null on
// the first visit ever. Stored per person in user_state, so it follows them across browsers.
export async function trackVisit() {
  const state = await api.userState().catch(() => null);
  if (state && state.prefs && state.prefs.lang && !hasChosenLang())
    await setLang(state.prefs.lang);
  const { baseline, patch } = visitTransition(state, Date.now());
  if (patch) await api.saveVisit(patch).catch(() => {});
  return baseline;
}
