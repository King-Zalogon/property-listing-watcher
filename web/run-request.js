// "Run now" rules shared by the Sites page card and the header button. The database enforces them
// (admin only, one open request, 5 minutes between runs); this only decides what to show and say.
export const RUN_GAP_MINUTES = 5;

// A request is open while it waits for the laptop or runs on it.
export const isOpenRun = (req) =>
  Boolean(req && (req.status === "pending" || req.status === "running"));

// When a new run may be asked for again: RUN_GAP_MINUTES after the last one was asked for or finished, or after
// the last cancelled request was asked for (a cancel doesn't reset the gap, Issue #213). As in the database.
export function nextRunAt(req, cancelledAt = null, now = Date.now()) {
  const times = [cancelledAt ? new Date(cancelledAt).getTime() : 0];
  if (req)
    times.push(
      new Date(req.requested_at).getTime(),
      req.finished_at ? new Date(req.finished_at).getTime() : 0,
    );
  const next = Math.max(...times) + RUN_GAP_MINUTES * 60000;
  return Math.max(...times) > 0 && next > now ? new Date(next) : null;
}

/** @returns {"open" | "too_soon" | null} why a new request would be refused, from the last known state */
export function runBlock(req, cancelledAt = null, now = Date.now()) {
  if (isOpenRun(req)) return "open";
  return nextRunAt(req, cancelledAt, now) ? "too_soon" : null;
}

/** The i18n key and values that explain a refused request. */
export function runErrorMessage(err) {
  if (err && err.status === 409) return ["run.already_open", {}];
  if (/less than 5 minutes/.test(String(err && err.message)))
    return ["run.too_soon", {}];
  return ["run.could_not_request", { message: err && err.message }];
}

// Is the laptop's poll task alive? It stamps a check-in every poll (about 5 minutes); quiet past LAPTOP_QUIET_MINUTES
// means it is off or asleep, unless the laptop still pushed after the last check-in, within PUSH_FRESH_HOURS: then the
// laptop is on and the poll task itself is not running (Issue #362).
export const LAPTOP_QUIET_MINUTES = 20;
export const PUSH_FRESH_HOURS = 30;

/** @returns {"never" | "ok" | "asleep" | "poller_down"} */
export function laptopState(seen, lastPush = null, now = Date.now()) {
  if (!seen) return "never";
  const seenAt = new Date(seen).getTime();
  if (now - seenAt <= LAPTOP_QUIET_MINUTES * 60000) return "ok";
  const pushAt = lastPush ? new Date(lastPush).getTime() : 0;
  const pushedSince = pushAt - seenAt > LAPTOP_QUIET_MINUTES * 60000;
  return pushedSince && now - pushAt <= PUSH_FRESH_HOURS * 3600000
    ? "poller_down"
    : "asleep";
}
