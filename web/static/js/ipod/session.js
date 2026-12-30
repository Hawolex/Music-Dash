// Connecting and syncing the iPod from outside the iPod page (the iPod card on
// Home), and the steps the iPod page shares with it: what follows every read
// of the iPod (register it with the server, take podcast settings and ratings
// from it), the question about another sync's lock, and the words of a sync's
// outcome. The run itself is announced through runstate.js, so the iPod page
// follows a sync started here and the other way round.

import { api } from "../api.js";
import { confirmBox } from "../dialog.js";
import { toast } from "../dom.js";
import { num, plural } from "../format.js";
import { reloadRatings } from "../ratings.js";
import * as active from "./active.js";
import * as device from "./device.js";
import * as devices from "./devices.js";
import { shareSettings } from "./podcasts.js";
import * as queue from "./queue.js";
import { endRun, startRun } from "./runstate.js";
import { readTracks, sync } from "./sync.js";
import * as usb from "./usb.js";

/** beforeunload handler, installed while a sync, cover or repair run is writing
 *  to the iPod: makes the browser ask before the tab is closed or reloaded. */
export function warnOnLeave(ev) {
  ev.preventDefault();
  ev.returnValue = "";
}

/** Another sync holds the iPod's lock (`lock`: { origin, at }): ask whether to
 *  go on anyway. Resolves with true to continue. Used by every job that writes
 *  the song list (sync, covers only, repair). */
export const askLock = (lock) => confirmBox({
  title: "Another sync may be running on this iPod",
  text: `A sync (${lock.origin}) started at ${new Date(lock.at).toLocaleTimeString()}, less than 10 minutes ago.\n\n` +
    "Only continue if that sync has finished or was interrupted.",
  okLabel: "Continue anyway", danger: true,
});

/** Register the iPod that was just read (`info` from readTracks) with the
 *  server: its GUID, drive and song count, and what it says about its model in
 *  its files and over USB (a failed model read only means "not identified").
 *  Resolves to the device as the server keeps it; null when the iPod has no
 *  GUID. Rejects when the server refuses (an iPod that belongs to someone else).
 *  A registered iPod becomes the active one (active.js): the iPod that is
 *  plugged in takes over from the one chosen before. */
export async function registerRead(info) {
  if (!info.guid) return null;
  const model = await device.readModel().catch(() => ({}));
  const usbProduct = await usb.productOf(info.guid);
  const dev = await devices.register({ guid: info.guid, drive: device.driveName(), tracks: info.count ?? info.tracks.length, ...model, usbProduct });
  active.choose(info.guid);
  return dev;
}

/** Podcast settings set on another Music Dash server travel on the iPod
 *  (podcasts.js): take the newer ones here after each read. A toast says what
 *  was taken; a failure is only logged. */
export async function takeSettings() {
  try {
    const { applied, episodes } = await shareSettings();
    const parts = [applied.length ? `settings for ${applied.join(", ")}` : null,
                   episodes ? `${plural(episodes, "episode state")}` : null].filter(Boolean);
    if (parts.length) toast(`Taken from the iPod: ${parts.join("; ")}.`, 6000);
  } catch (err) {
    console.warn("Podcast settings file skipped:", err);
  }
}

/**
 * At every read: ratings changed on the iPod since the last sync (rating_new)
 * replace the ones here when the iPod's change is the newer one (Play Counts
 * file time against the rating's time here); older iPod ratings only fill in
 * songs not rated here. Quiet unless something changed. This must run before a
 * sync writes the song list, or a rating made on the iPod would be lost.
 */
export async function takeRatings(info) {
  const rated = info.tracks.filter((t) => t.rating && t.in_library);
  if (!rated.length) return;
  try {
    const r = await api.post("ratings/import", { items: rated.map((t) => ({ artist: t.artist, title: t.title, rating: t.rating, overwrite: !!t.rating_new,
      changed_at: t.rating_new ? info.playcountsAt || null : null })) });
    if (r.set) { reloadRatings(); toast(`${plural(r.set, "rating")} taken from the iPod`); }
  } catch (err) {
    console.warn("ratings from the iPod:", err);
  }
}

/** The outcome of a sync (`r` from sync()) as the parts of one sentence. */
export function resultParts(r) {
  const parts = [`Added ${plural(r.added, "song")}`, `removed ${plural(r.removed, "track")}`];
  if (r.reencoded) parts.push(`${plural(r.reencoded, "song")} of those replaced by a new MP3 copy (the earlier AAC copies crackled)`);
  if (r.episodes) parts.push(`${plural(r.episodes, "podcast episode")} added`);
  if (r.playlistsDropped) parts.push(`${plural(r.playlistsDropped, "playlist")} taken off`);
  if (r.ratings) parts.push(`${plural(r.ratings, "rating")} pushed`);
  if (r.skipped) parts.push(`${num(r.skipped)} already on the iPod`);
  if (r.missing.length) parts.push(`${num(r.missing.length)} no longer in the library (left in the queue)`);
  if (r.failed?.length) {
    const names = r.failed.slice(0, 3).map((f) => f.name).join("; ") + (r.failed.length > 3 ? "; …" : "");
    parts.push(`${plural(r.failed.length, "song")} could not be copied and stay in the queue (${names})`);
  }
  return parts;
}

/** Read the connected iPod and do what follows every read: register it, then
 *  take its podcast settings and its ratings. Resolves to the read. */
async function readAndTake() {
  const info = await readTracks({ ask: true });
  await registerRead(info);
  await takeSettings();
  await takeRatings(info);
  return info;
}

/**
 * Connect the iPod from a click: the remembered drive when the browser lets us
 * use it (it may ask for permission again), else the browser's folder picker.
 * Then the iPod is read and registered. Resolves to the read, or null when the
 * permission was not given. Rejects with an AbortError when the picker is
 * closed, and with the reason when the drive is no iPod or cannot be read.
 */
export async function connect() {
  const status = await device.restore({ ask: true }).catch(() => "none");
  if (status === "prompt") return null;
  if (status !== "ready") await device.connect();
  return readAndTake();
}

/**
 * Run a sync of the connected iPod, as "Sync now" on the iPod page does with
 * nothing marked for removal: the queue, the playlists, podcasts, ratings, and
 * new MP3 copies of songs from the earlier AAC encoder. The iPod is read first
 * so its ratings and podcast settings are taken before anything is written.
 * Starts a run (runstate.js) at once; throws when one is already running.
 * Resolves to that run when it is over, with `summary` (one sentence),
 * `failed` (true unless it went through) and `artworkWarning` (text or null).
 */
export async function syncNow() {
  const run = startRun();
  run.from = "Home";
  const tell = (p) => { run.last = p; run.listeners.forEach((fn) => fn(p)); };
  window.addEventListener("beforeunload", warnOnLeave);
  try {
    tell({ phase: "reading" });
    await readAndTake();
    const r = await sync({
      queuePaths: (guid) => queue.forDevice(guid).map((t) => t.path),
      replaceOld: true, signal: run.ctrl.signal, onLock: askLock, onProgress: tell,
    });
    run.summary = `${resultParts(r).join(", ")}.`;
    run.failed = false;
    run.artworkWarning = r.artworkWarning || null;
    await readTracks().then(registerRead).catch(() => null);   // the new song count, for the server
  } catch (err) {
    run.failed = true;
    run.summary = err.name === "AbortError"
      ? "Sync stopped. Songs copied in this run were deleted again; the iPod is unchanged."
      : `Sync failed: ${err.message} The iPod's song list was not changed.`;
  } finally {
    window.removeEventListener("beforeunload", warnOnLeave);
    endRun(run);
  }
  toast(run.summary, 8000);
  return run;
}
