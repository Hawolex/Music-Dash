// The pending "add to iPod" queue. Adding anywhere in the app only queues;
// the queue is written to the iPod on the iPod page's "Sync now".
//
// The queue lives on the server (ipodqueue.py), one per user, so it can be
// filled on one computer or a phone and synced from another. This module keeps a mirror of
// it in memory: reads are synchronous (list, count), writes change the mirror
// at once, tell listeners, and send the change to the server behind the scenes.
//
// An entry may be aimed at one iPod (`device`: its FireWire GUID); entries
// without a device go to whichever iPod syncs next.

import { api } from "../api.js";

const EVENT = "ipodqueue";

let items = [];
let loading = null;

/** Tell the page the queue changed: an "ipodqueue" event on window with the new count. */
function emit() {
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { count: items.length } }));
}

/** A failed write leaves the mirror wrong: take the server's truth again. */
function send(promise) {
  return promise.catch((err) => {
    console.warn("iPod queue not saved:", err.message);
    return load({ fresh: true });
  });
}

/** A queue row from the server as a mirror entry { path, title, artist, device? }; a row without a title shows its path. */
function fromServer(row) {
  return { path: row.path, title: row.title || row.path, artist: row.artist || "", ...(row.device ? { device: row.device } : {}) };
}

/** Fetch my queue from the server (once; `fresh` fetches again). */
export function load({ fresh = false } = {}) {
  if (loading && !fresh) return loading;
  loading = (async () => {
    const { items: rows } = await api.get("ipod/queue");
    items = rows.map(fromServer);
    emit();
    return items;
  })();
  loading.catch(() => { loading = null; });
  return loading;
}

/** All queued entries: [{ path, title, artist, device? }]. */
export const list = () => items.slice();

/** How many entries are queued, for all iPods together. */
export const count =() => items.length;

const devOf = (t) => t.device || null;
const key = (path, device) => `${device || ""}|${path}`;

/**
 * Queue tracks ({ path, title, artist }) for one iPod (device = its GUID) or
 * for whichever syncs next (null); returns how many were new.
 */
export function add(tracks, { device = null } = {}) {
  const seen = new Set(items.map((t) => key(t.path, devOf(t))));
  const fresh = [];
  for (const t of tracks) {
    if (!t || !t.path || seen.has(key(t.path, device))) continue;
    seen.add(key(t.path, device));
    fresh.push({ path: t.path, title: t.title || t.filename || t.path, artist: t.artist || "", ...(device ? { device } : {}) });
  }
  if (fresh.length) {
    items = items.concat(fresh);
    emit();
    send(api.post("ipod/queue", { items: fresh.map((t) => ({ path: t.path, title: t.title, artist: t.artist, device: device })) }));
  }
  return fresh.length;
}

/** Entries for this iPod (its GUID, or null when it is not known): aimed at it or at any iPod. */
export const forDevice = (guid) => items.filter((t) => !t.device || t.device === guid);

/** Entries aimed at other iPods than this one. */
export const waitingElsewhere = (guid) => items.filter((t) => t.device && t.device !== guid);

/** Apply a filter locally and send the same removal to the server. */
function drop(keep, body) {
  const before = items.length;
  items = items.filter(keep);
  if (items.length !== before) emit();
  send(api.post("ipod/queue/remove", body));
}

/** Remove one entry; device undefined removes the path for every iPod. */
export function remove(path, device) {
  drop((t) => !(t.path === path && (device === undefined || devOf(t) === device)),
    device === undefined ? { paths: [path] } : { paths: [path], device });
}

/** After a sync to the iPod `guid`: drop these paths' entries that were for it (or for any iPod). */
export function removeSynced(paths, guid) {
  if (!paths.length) return;
  const gone = new Set(paths);
  drop((t) => !(gone.has(t.path) && (!t.device || t.device === guid)),
    guid ? { paths, device: guid, any: true } : { paths, device: null });
}

/** Empty the whole queue, entries for every iPod included, here and on the server. */
export function clear() {
  drop(() => false, { all: true });
}

/** Empty the queue as the iPod `guid` sees it; entries for other iPods stay. */
export function clearFor(guid) {
  drop((t) => t.device && t.device !== guid, guid ? { all: true, device: guid, any: true } : { all: true, device: null });
}

/** Call fn(count) now and whenever the queue changes. */
export function onQueueChange(fn) {
  const local = () => fn(count());
  window.addEventListener(EVENT, local);
  fn(count());
  return () => window.removeEventListener(EVENT, local);
}

/** Keep a rail badge element showing the queue length. */
export function bindBadge(el) {
  if (!el) return;
  onQueueChange((n) => {
    el.textContent = n > 999 ? "999+" : String(n);
    el.hidden = !n;
    el.setAttribute("aria-label", `${n} songs waiting for the iPod`);
  });
}
