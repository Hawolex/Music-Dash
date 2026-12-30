// How often the signed-in user played each song (the Plays column of the song
// tables). Counts are asked for only for the songs a table shows, and kept in
// memory for the session: a song seen once is not asked for again. The player
// adds one when it records a play; an iPod sync adds its plays on the server,
// so after a sync forgetPlays() makes the next table ask again.

import { api } from "./api.js";
import { num, plural } from "./format.js";

const counts = new Map();     // path -> plays (0 for a song asked for and never played)
const listeners = new Set();
const CHUNK = 2000;           // paths per request (the server takes up to 5000)

/** My plays of a song, or null while it has not been asked for yet. */
export function playsOf(path) {
  return counts.has(path) ? counts.get(path) : null;
}

/** Ask the server for the songs among `paths` not known yet, then tell the
 *  listeners. A failed request leaves those songs unknown (an empty cell). */
export async function loadPlays(paths) {
  const want = [...new Set(paths.filter((p) => p && !counts.has(p)))];
  if (!want.length) return;
  for (let i = 0; i < want.length; i += CHUNK) {
    const part = want.slice(i, i + CHUNK);
    try {
      const r = await api.post("plays/counts", { paths: part });
      for (const p of part) counts.set(p, r.counts?.[p] || 0);
    } catch {
      return;
    }
  }
  listeners.forEach((fn) => fn());
}

/** Take counts the page already has (rows with path and plays), so the table need not ask. */
export function seedPlays(rows) {
  for (const r of rows) if (r.path) counts.set(r.path, Number(r.plays) || 0);
}

/** One more play of `path` (the player recorded it). */
export function bumpPlay(path) {
  if (!counts.has(path)) return;   // not shown anywhere yet: the next table asks
  counts.set(path, counts.get(path) + 1);
  listeners.forEach((fn) => fn());
}

/** Forget every count (after an iPod sync brought plays in). */
export function forgetPlays() {
  counts.clear();
}

/** Subscribe to count changes; returns an unsubscribe function. */
export function onPlaysChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Text of a Plays cell: the number, nothing for 0 or unknown. */
export function playsText(path) {
  const n = playsOf(path);
  return n ? num(n) : "";
}

/** "3 plays" for the line under a title (phones), nothing for 0 or unknown. */
export function playsLabel(path) {
  const n = playsOf(path);
  return n ? plural(n, "play") : "";
}
