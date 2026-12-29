// Automatic podcast sync while the iPod stays plugged in: when an episode is
// paused or finished in the web player, its position (or "played") goes to
// the iPod a moment later, finished episodes come off and the next ones go on,
// just as a sync from the iPod page does. Only podcasts with auto-sync count,
// and only while this tab holds the iPod drive (any page of Music Dash).

import { toast } from "../dom.js";
import { plural } from "../format.js";
import * as device from "./device.js";
import { anyAutoSync } from "./podcasts.js";
import { endRun, runState, startRun } from "./runstate.js";
import { sync } from "./sync.js";

const AFTER_PAUSE_MS = 8000;   // a short pause is not worth a sync; wait for it to settle
const AFTER_PLAYED_MS = 1500;
const WHILE_BUSY_MS = 8000;    // another sync is running: look again this much later
let timer = null;

/** Run one podcast sync now (no queued songs, no removals by hand). Skipped
 *  when no iPod is connected or no podcast has auto-sync. While another sync
 *  is running (one from the iPod page as well) it waits and tries again, so
 *  the change is not lost. A recent lock of another sync is never overridden. The outcome becomes the run's summary and, unless the
 *  sync was stopped, a toast. */
async function run() {
  timer = null;
  if (!device.isConnected()) return;
  if (runState.running) { schedule(WHILE_BUSY_MS); return; }
  if (!(await anyAutoSync().catch(() => false))) return;
  const job = startRun();
  try {
    const r = await sync({
      queuePaths: [], removeIds: [], signal: job.ctrl.signal,
      onLock: async () => false,
      onProgress: (p) => { job.last = p; job.listeners.forEach((fn) => fn(p)); },
    });
    const parts = [r.episodes ? `${plural(r.episodes, "episode")} added` : null,
                   r.removed ? `${plural(r.removed, "episode")} removed` : null].filter(Boolean);
    job.summary = parts.length ? `Podcasts synced to the iPod: ${parts.join(", ")}.` : "Listening positions written to the iPod.";
    toast(job.summary, 8000);
  } catch (err) {
    job.summary = err.name === "AbortError" ? "Podcast sync stopped." : `Podcast sync failed: ${err.message}`;
    if (err.name !== "AbortError") toast(job.summary, 8000);
  } finally {
    endRun(job);
  }
}

/** Start a sync in `ms` milliseconds, replacing a timer that is already
 *  waiting. Nothing is scheduled while no iPod is connected. */
function schedule(ms) {
  if (!device.isConnected()) return;
  clearTimeout(timer);
  timer = setTimeout(run, ms);
}

// player.js: { episode_id, played } after a pause or the end of an episode.
window.addEventListener("md:episode-state", (ev) => schedule(ev.detail?.played ? AFTER_PLAYED_MS : AFTER_PAUSE_MS));
