// The play queue's memory: the queue survives a page reload, and it follows
// the library when files have moved.
//
// Remembering: the queue, the position in it and the seconds into the song are
// kept in this browser (localStorage, one entry per user) and put back, paused,
// when the page loads.
//
// Following: a remembered queue, and a queue made from a page that has been
// open for a while, can name files that the Sort page has since moved. Before a
// remembered queue is put back, and whenever a song will not load, the server
// is asked where the songs are now (POST /api/tracks/locate, locate.py): moved
// songs get their new path, songs that are gone are taken out of the queue.

import { api } from "./api.js";
import { toast } from "./dom.js";
import { plural } from "./format.js";
import { onMissing, onQueueChange, onTime, progress, queueState, relocate, relocated, restoreQueue } from "./player.js";

const MAX_ITEMS = 2000;        // the newest part of a longer queue is what is kept
const LOCATE_BATCH = 5000;     // most songs the server looks up per request (locate.MAX_ITEMS)
const POSITION_EVERY_MS = 5000;

/** Read and parse one localStorage entry; null when missing or broken. */
function read(key) {
  try {
    return JSON.parse(localStorage.getItem(key) || "null");
  } catch {
    return null;
  }
}

/** Write one localStorage entry; a full or blocked storage is not an error worth showing. */
function write(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch { /* quota or private mode: the queue is just not remembered */ }
}

const text = (value) => (value === null || value === undefined ? "" : String(value));

/**
 * A remembered item as the player may use it, or null. What is in localStorage
 * is not trusted: only the two shapes the app itself queues come through (a
 * library song with a path; a podcast episode with its own file URL), texts
 * are made strings, and links must stay inside the app.
 */
function clean(item) {
  if (!item || typeof item !== "object") return null;
  const out = { ...item, title: text(item.title), artist: text(item.artist), album: text(item.album) };
  if (item.url) {
    const ok = /^\/api\/podcasts\/episodes\/\d+\/file$/.test(item.url) && Number.isInteger(item.episode_id) && item.episode_id > 0;
    if (!ok) return null;
  } else {
    if (typeof item.path !== "string" || !item.path) return null;
    delete out.episode_id;
  }
  if (typeof out.cover !== "string" || !out.cover.startsWith("/api/")) delete out.cover;
  if (typeof out.href !== "string" || !out.href.startsWith("#/")) delete out.href;
  for (const key of ["folder_artist", "album_dir", "label"]) if (out[key] !== undefined) out[key] = text(out[key]);
  return out;
}

/** Ask the server where these songs are now: Map of sent path -> row, or null when gone. */
async function locate(tracks) {
  const found = new Map();
  const songs = tracks.filter((t) => t && t.path && !t.url)
    .map((t) => ({ path: t.path, artist: String(t.artist || "").slice(0, 1000), title: String(t.title || "").slice(0, 1000) }));
  for (let i = 0; i < songs.length; i += LOCATE_BATCH) {
    const { tracks: rows } = await api.post("tracks/locate", { items: songs.slice(i, i + LOCATE_BATCH) });
    for (const [path, row] of Object.entries(rows)) found.set(path, row);
  }
  return found;
}

/** Tell the user what a repair did, when it did anything. */
function report({ moved, gone }) {
  if (gone) toast(`${plural(gone, "song")} in the queue ${gone === 1 ? "is" : "are"} no longer in the library and ${gone === 1 ? "was" : "were"} removed`);
  else if (moved) toast(`${plural(moved, "song")} in the queue had moved; the queue is up to date again`);
}

/**
 * Start remembering the queue for this user: put the remembered one back
 * (checked against the library), then save every change from here on.
 */
export async function bindQueueMemory(userId) {
  const itemsKey = `md.queue.${userId}`;        // the songs: rewritten only when the list changes
  const placeKey = `md.queue.${userId}.at`;     // { index, seconds }: small, rewritten often

  const saved = read(itemsKey);
  if (Array.isArray(saved) && saved.length && !queueState().items.length) {
    const tracks = saved.map(clean).filter(Boolean);
    const place = read(placeKey) || {};
    let next = { items: tracks, index: Number(place.index) || 0, moved: 0, gone: 0 };
    try {
      next = relocated(tracks, next.index, await locate(tracks));
    } catch { /* offline or the server is restarting: put the queue back as it was */ }
    // The seconds belong to the song that was playing; only keep them when it is still the one.
    const same = next.items[next.index] === tracks[Number(place.index) || 0];
    restoreQueue(next.items, next.index, same ? Number(place.seconds) || 0 : 0);
    if (next.gone) report(next);
  }

  let last = null;   // the item list as last written, to skip rewriting an unchanged list
  // Where playback is, counted within the part of the queue that is kept.
  const savePlace = () => {
    const { items, index } = queueState();
    write(placeKey, { index: Math.max(0, index - Math.max(0, items.length - MAX_ITEMS)), seconds: Math.floor(progress().cur) });
  };
  // Write the queue (its newest MAX_ITEMS items) when it differs from the list
  // last written, and the place in it every time.
  const saveItems = ({ items }) => {
    const kept = items.slice(-MAX_ITEMS);
    if (!last || last.length !== kept.length || kept.some((t, i) => t !== last[i])) {
      write(itemsKey, kept);
      last = kept;
    }
    savePlace();
  };
  onQueueChange(saveItems);
  let stamp = 0;
  onTime(() => {
    if (Date.now() - stamp < POSITION_EVERY_MS) return;
    stamp = Date.now();
    savePlace();
  });
  window.addEventListener("pagehide", savePlace);

  // A song that will not load: look the whole queue up again, then carry on playing.
  onMissing(async () => {
    const result = relocate(await locate(queueState().items), { autoplay: true });
    report(result);
    return result.moved + result.gone > 0;
  });
}
