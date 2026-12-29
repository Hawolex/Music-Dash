// Music Dash playlists in an iPod sync.
//
// Playlists with "iPod" switched on go along with every sync: their songs are
// added like queued songs (copied when missing) and the server writes them as
// iPod playlists. Which iPod playlist belongs to which Music Dash list is kept
// on the iPod in iPod_Control/iTunes/musicdash-playlists.json, keyed by this
// server's address + playlist id, so several Music Dash servers can share one
// iPod and playlists made in iTunes (or by another server) are never touched.
// One exception: a list on the iPod with the same name as a list synced from
// here (say, written by the other server) is adopted and updated in place, so
// the iPod never gets two lists of one name.

import { api } from "../api.js";
import * as device from "./device.js";
import { uploadTracks } from "./upload.js";

export const MAP_PATH = ["iTunes", "musicdash-playlists.json"];

/** Key of one of this server's playlists in the mapping file: this server's address, "#", the playlist id. */
export const keyFor =(id) => `${location.origin}#${id}`;
/** True for a mapping-file key made by this server (see keyFor). */
export const isMine =(key) => key.startsWith(`${location.origin}#`);

/** A short signature of a list's songs in order, kept in the mapping file to see changes. */
export function sigOf(paths) {
  let hash = 5381;
  const text = paths.join("\n");
  for (let i = 0; i < text.length; i++) hash = ((hash * 33) ^ text.charCodeAt(i)) >>> 0;
  return `${paths.length}:${hash.toString(16)}`;
}

/**
 * The playlists to put on the iPod: [{ id, name, paths, devices }] (paths in play
 * order). Lists aimed at particular iPods count only for that iPod: `guid` is the
 * connected iPod's GUID, null when it is not known yet, undefined to list them all.
 */
export async function wanted(guid) {
  const { playlists } = await api.get("playlists");
  const forThis = (p) => guid === undefined || !(p.devices || []).length || (!!guid && p.devices.includes(guid));
  const on = playlists.filter((p) => p.ipod && forThis(p));
  const details = await Promise.all(on.map((p) => api.get(`playlists/${p.id}`)));
  return details.map((d) => ({ id: d.id, name: d.name, paths: d.tracks.map((t) => t.path), devices: d.devices || [] }));
}

/** The mapping file on the iPod ({ version, playlists: { key: { ipod_id, name, synced_at } } }). */
export async function readMap() {
  const buf = await device.read(MAP_PATH).catch(() => null);
  if (!buf) return { version: 1, playlists: {} };
  try {
    const map = JSON.parse(new TextDecoder().decode(buf));
    if (map && typeof map.playlists === "object" && map.playlists) {
      // Keep only well-formed entries: a damaged file must not stop a sync.
      map.playlists = Object.fromEntries(Object.entries(map.playlists).filter(([, v]) => v && typeof v === "object"));
      return map;
    }
  } catch { /* unreadable: start over (only our own lists are in it) */ }
  return { version: 1, playlists: {} };
}

/**
 * What to send with the write: `playlists` for the server (only the lists that
 * changed since their last sync, or whose iPod list is gone, or that `force`
 * picks) and `drop_playlist_ids` for this server's lists that were deleted or
 * switched off since the last sync. `onDevice`: the iPod's current playlist ids
 * (null when unknown); `deviceLists`: its playlists [{ id, name }], so a list
 * of the same name not linked to one of ours is adopted instead of doubled.
 * `unchanged` counts the lists left alone.
 */
export function planPlaylists(lists, map, { onDevice = null, deviceLists = [], force = () => false } = {}) {
  const send = [], keys = [], sigs = [];
  let unchanged = 0;
  const named = adoptable(deviceLists, map);
  for (const p of lists) {
    const key = keyFor(p.id);
    const entry = map.playlists[key];
    const sig = sigOf(p.paths);
    const stillThere = !!entry?.ipod_id && (!onDevice || onDevice.has(entry.ipod_id));
    if (entry && stillThere && entry.sig === sig && entry.name === p.name && !force(p)) { unchanged++; continue; }
    const adopt = stillThere ? null : named.get(nameKey(p.name)) || null;
    if (adopt) named.delete(nameKey(p.name));
    send.push({ name: p.name, ipod_playlist_id: stillThere ? entry.ipod_id : adopt, paths: p.paths });
    keys.push(key);
    sigs.push(sig);
  }
  const keep = new Set(lists.map((p) => keyFor(p.id)));
  const dropKeys = Object.keys(map.playlists).filter((k) => isMine(k) && !keep.has(k));
  return { send, keys, sigs, unchanged, dropKeys, drop: dropKeys.map((k) => map.playlists[k].ipod_id).filter(Boolean) };
}

const nameKey = (name) => (name || "").trim().toLowerCase();

/** iPod playlists not linked to one of this server's lists, by lower-cased name. */
function adoptable(deviceLists, map) {
  const mine = new Set(Object.entries(map.playlists).filter(([k]) => isMine(k)).map(([, v]) => v.ipod_id));
  const out = new Map();
  for (const pl of deviceLists || []) {
    if (!mine.has(pl.id) && !out.has(nameKey(pl.name))) out.set(nameKey(pl.name), pl.id);
  }
  return out;
}

/** Record the iPod playlist ids the server returned (call after the new iTunesDB is on the iPod). */
export async function saveMap(map, plan, results) {
  const next = { version: 1, playlists: { ...map.playlists } };
  plan.dropKeys.forEach((k) => { delete next.playlists[k]; });
  const now = new Date().toISOString();
  (results || []).forEach((r, i) => {
    next.playlists[plan.keys[i]] = { ipod_id: r.ipod_playlist_id, name: r.name, songs: r.tracks, sig: plan.sigs[i], synced_at: now };
  });
  await device.write(MAP_PATH, new TextEncoder().encode(JSON.stringify(next, null, 1)));
  return next;
}

/**
 * Bring an iPod playlist (made by iTunes or another Music Dash server) into this
 * Music Dash. `pl` is { id, name, track_ids } from ipod/read, `tracks` its track list.
 * The new list syncs back to the same iPod playlist (recorded in the mapping
 * file), so the iPod does not get a second copy of it.
 */
export async function importFromIpod(pl, tracks, onProgress = () => {}) {
  const byId = new Map(tracks.map((t) => [t.id, t]));
  const songs = pl.track_ids.map((id) => byId.get(id)).filter(Boolean);
  const keys = songs.map((t) => t.key);
  // Songs this library lacks are copied from the iPod first ("Add to this MD"),
  // then we wait for the indexer to list them.
  const lacking = [...new Map(songs.filter((t) => !t.in_library && t.kind === "music").map((t) => [t.key, t])).values()];
  let copied = { added: 0, already: 0, failed: [] };
  if (lacking.length) {
    copied = await uploadTracks(lacking, (n, total, t) => onProgress(`Copying ${n}/${total}: ${t.title}`));
  }
  if (copied.added) {
    onProgress("Waiting for the library to list them…");
    for (let i = 0; i < 30; i++) {
      const d = await api.post("playlists/from-ipod", { name: pl.name, keys, dry: true });
      if (!d.missing.length) break;
      await new Promise((ok) => setTimeout(ok, 2000));
    }
  }
  // A song still missing would vanish from the iPod list at the next sync:
  // then the copy here is not linked to the iPod playlist (that stays as it is).
  const check = await api.post("playlists/from-ipod", { name: pl.name, keys, dry: true });
  const complete = !check.missing.length;
  const r = await api.post("playlists/from-ipod", { name: pl.name, keys, ipod: complete });
  r.copied = copied;
  r.linked = complete;
  rememberImport(pl.id);
  if (!complete) return r;
  const map = await readMap();
  map.playlists[keyFor(r.id)] = { ipod_id: pl.id, name: pl.name, synced_at: new Date().toISOString() };
  await device.write(MAP_PATH, new TextEncoder().encode(JSON.stringify(map, null, 1)));
  return r;
}

// iPod playlists already copied here without a link (songs were missing):
// remembered in this browser so they are not offered again and again.
const IMPORTED_KEY = "md.ipodImportedPlaylists";
/** The iPod playlist ids remembered in this browser (empty when the entry is missing or damaged). */
function importedHere() {
  try {
    const ids = JSON.parse(localStorage.getItem(IMPORTED_KEY) || "[]");
    return new Set(Array.isArray(ids) ? ids : []);
  } catch {
    return new Set();
  }
}
/** Add an iPod playlist id to the ones remembered in this browser as imported. */
function rememberImport(ipodId) {
  const s = importedHere();
  s.add(ipodId);
  localStorage.setItem(IMPORTED_KEY, JSON.stringify([...s]));
}

/**
 * iPod playlists this server does not own yet: [{ id, name, count, track_ids, here }].
 * `here`: a playlist with that name already exists in this Music Dash (or this
 * browser imported it before), so it is offered as "Import again" only.
 */
export async function foreignPlaylists(info) {
  const map = await readMap();
  const mine = new Set(Object.entries(map.playlists).filter(([k]) => isMine(k)).map(([, v]) => v.ipod_id));
  const { playlists } = await api.get("playlists");
  const names = new Set(playlists.map((p) => nameKey(p.name)));
  // A list of the same name synced from here adopts the iPod list at the next sync.
  const synced = new Set(playlists.filter((p) => p.ipod).map((p) => nameKey(p.name)));
  const done = importedHere();
  return (info?.playlists || []).filter((p) => !mine.has(p.id) && !synced.has(nameKey(p.name)))
    .map((p) => ({ ...p, here: done.has(p.id) || names.has(nameKey(p.name)) }));
}

// Most paths ipod/plan takes in one request.
const PLAN_CHUNK = 5000;
/** POST ipod/plan in blocks of PLAN_CHUNK paths (its limit), merged into one { items }. */
export async function planChunks(paths) {
  const items = [];
  for (let i = 0; i < paths.length; i += PLAN_CHUNK) {
    const r = await api.post("ipod/plan", { paths: paths.slice(i, i + PLAN_CHUNK) });
    items.push(...r.items);
  }
  return { items };
}

/** All library paths of the playlists (for the add set of the sync). */
export const playlistPaths = (lists) => [...new Set(lists.flatMap((p) => p.paths))];
