// Indexer status in the rail: "Indexing… 12,000 / 27,000" with a thin progress
// bar while a scan reads tags, "Synced 2 minutes ago" otherwise. Polls
// /api/index-status: every few seconds while scanning, once a minute when idle.

import { api } from "./api.js";
import { isAdmin } from "./auth.js";
import { h, icon, mount, toast } from "./dom.js";
import { ago, num } from "./format.js";

const FAST_MS = 3000;
const SLOW_MS = 60000;

/** The elements for one answer `s` from /api/index-status: an error line
 *  (with the button that tries again at once; the indexer itself retries every
 *  five minutes), a scan in progress (count and progress bar; indeterminate until there is a
 *  number of files to read), or the idle line with the time of the last sync
 *  and the "Sync now" button. A finished scan that left the library empty
 *  (a new setup with the wrong folder) says so, with what to check. */
function view(s) {
  // "Sync now" makes the indexer re-read the whole folder: only admins may ask for that.
  const again = isAdmin() && h("button.sync-now", { type: "button", "aria-label": "Sync now", title: "Sync now: re-check the whole music folder", onclick: syncNow },
    icon("arrows-clockwise"));
  if (s.state === "error") {
    return [h("span.sync-line.is-error", h("span.sync-dot", { "aria-hidden": "true" }), h("span.sync-text", "Indexer needs attention"), again),
      s.message ? h("span.sync-detail", s.message) : null];
  }
  if (s.scanning) {
    const reading = s.files_todo > 0;
    const pct = reading ? Math.min(100, (100 * (s.files_done || 0)) / s.files_todo) : null;
    const label = reading
      ? `Indexing… ${num(s.files_done || 0)} / ${num(s.files_todo)}`
      : `Scanning… ${num(s.files_found || 0)} files`;
    return [
      h("span.sync-line.is-busy", h("span.sync-dot", { "aria-hidden": "true" }), label),
      h("span.sync-bar", { "aria-hidden": "true", dataset: { indeterminate: String(!reading) } },
        h("span", { style: { width: reading ? `${pct.toFixed(1)}%` : "" } })),
    ];
  }
  const when = s.last_sync_at ? `Synced ${ago(s.last_sync_at)}`
    : s.state === "starting" ? "Indexer starting…" : "Waiting for first scan";
  const mode = s.watching ? "Watching the music folder for changes" : "Re-checking the music folder periodically";
  if (s.last_sync_at && s.tracks === 0) {
    return [h("span.sync-line.is-error", { title: mode }, h("span.sync-dot", { "aria-hidden": "true" }), h("span.sync-text", "No music found"), again),
      h("span.sync-detail", "The music folder is empty or cannot be read. Check MUSIC_DIR and PUID/PGID in .env, then press Sync now.")];
  }
  return [h("span.sync-line", { title: mode }, h("span.sync-dot", { "aria-hidden": "true" }), h("span.sync-text", when), again)];
}

let poke = null;
/** "Sync now" was clicked: ask the server to re-check the music folder, say in
 *  a toast how that went, and have the status polled again shortly (`poke`). */
async function syncNow(ev) {
  ev.currentTarget.disabled = true;
  try {
    await api.post("index/sync", {});
    toast("Sync started");
  } catch (err) {
    toast(err.message);
  }
  poke?.();
}

/** Keep every element of `els` up to date with its own copy of the status
 *  (the rail foot and the phones' "More" sheet); call `onChange` after the
 *  library content changed. */
export function watchIndexer(els, onChange) {
  let lastChange = null;
  let wasScanning = false;

  let timer;
  poke = () => { clearTimeout(timer); timer = setTimeout(tick, 2500); };
  /** Poll the status once and repaint: the elements hide when the server says
   *  the indexer is not available, and a failed request keeps the last view.
   *  Calls onChange when the library changed or a scan just ended, then
   *  schedules the next poll. */
  async function tick() {
    let s = null;
    try { s = await api.get("index-status"); } catch { /* keep the last view */ }
    if (s && s.available) {
      for (const el of els) {
        el.hidden = false;
        mount(el, view(s));
        el.dataset.state = s.scanning ? "scanning" : s.state;
      }
      const changed = s.last_change_at !== lastChange && lastChange !== null;
      if (changed || (wasScanning && !s.scanning)) onChange?.();
      lastChange = s.last_change_at;
      wasScanning = s.scanning;
    } else if (s) {
      for (const el of els) el.hidden = true;
    }
    clearTimeout(timer);
    timer = setTimeout(tick, s && s.scanning ? FAST_MS : SLOW_MS);
  }
  tick();
}
