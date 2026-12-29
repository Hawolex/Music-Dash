// The sync that is running right now, shared by the iPod page (ipod.js) and
// the automatic podcast sync (autosync.js), so only one runs at a time and the
// page can follow a run that something else started.
//
// running: null, or { listeners: Set<fn(progress)>, last: progress|null, ctrl: AbortController }.

export const runState = { running: null };

/** Start a run: the object others follow. Throws when one is already running. */
export function startRun() {
  if (runState.running) throw new Error("A sync is already running.");
  const run = { listeners: new Set(), last: null, ctrl: new AbortController() };
  runState.running = run;
  window.dispatchEvent(new CustomEvent("md:ipod-sync", { detail: { phase: "start", run } }));
  return run;
}

/** End a run: it stops being the running one (when it still is) and "done" is
 *  announced on window ("md:ipod-sync"), as startRun() announces "start". */
export function endRun(run) {
  if (runState.running === run) runState.running = null;
  window.dispatchEvent(new CustomEvent("md:ipod-sync", { detail: { phase: "done", run } }));
}
