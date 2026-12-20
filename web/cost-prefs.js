// The cost assumptions a person edits on the Total cost card (Issue #237), shared with the Matches cost filters
// (Issue #375). Kept per browser only: they are conveniences, not data.
import { COST_DEFAULTS } from "./cost.js";

const COST_KEY = "pw-cost";
const COST_FIELDS = ["loanPct", "years", "tnaPct", "incomeArs", "singleHome"];

/** @returns {{ loanPct?: number, years?: number, tnaPct?: number, incomeArs?: number, singleHome?: boolean }} */
export function loadCostAssumptions() {
  try {
    const saved = JSON.parse(localStorage.getItem(COST_KEY) || "{}");
    const out = {};
    for (const k of COST_FIELDS) if (k in saved) out[k] = saved[k];
    return out;
  } catch {
    return {};
  }
}

export function saveCostAssumptions(values) {
  try {
    localStorage.setItem(COST_KEY, JSON.stringify(values));
  } catch {
    // private window or blocked storage: the card still works for this visit
  }
}

// The formula parameters: the defaults with the person's edits on top (income is a check, not a parameter).
export function costParams(assumptions) {
  const p = { ...COST_DEFAULTS };
  for (const [k, v] of Object.entries(assumptions || {}))
    if (v !== undefined && k !== "incomeArs") p[k] = v;
  return p;
}
