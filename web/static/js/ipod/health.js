// Does the iPod's song list agree with the files on its disk? After every read
// the iPod page checks that each track's file exists and that every file under
// Music/Fxx is in the list. An interrupted or overlapping sync can leave
// tracks without a file (silent on the iPod) and files without a track
// (invisible, wasting space). "Repair" lets the server relink or drop the
// tracks and then deletes the stray files it could not use (ipodrepair.py).

import { api } from "../api.js";
import { toBase64, fromBase64 } from "./b64.js";
import * as device from "./device.js";
import * as queue from "./queue.js";

const MUSIC_DIR = /^F\d\d$/i;
const TEMP_FILE = /\.crswap$/i; // Chrome's unfinished writes

/**
 * Compare the tracks (from readTracks) with the disk.
 * Resolves to { missing: [track], orphans: [{ path, size, parts }], bytes }.
 */
export async function checkFiles(tracks) {
  const missing = [];
  const known = new Set();
  for (const t of tracks) {
    known.add(String(t.ipod_path || "").toLowerCase());
    const parts = device.ipodPathParts(t.ipod_path);
    if (!parts.length || !(await device.exists(parts))) missing.push(t);
  }
  const orphans = [];
  let bytes = 0;
  const music = await device.folder(["Music"]).catch(() => null);
  if (music) {
    for await (const [dirName, dir] of music.entries()) {
      if (dir.kind !== "directory" || !MUSIC_DIR.test(dirName)) continue;
      for await (const [name, entry] of dir.entries()) {
        if (entry.kind !== "file" || TEMP_FILE.test(name)) continue;
        const path = `:iPod_Control:Music:${dirName}:${name}`;
        if (known.has(path.toLowerCase())) continue;
        const size = (await entry.getFile()).size;
        orphans.push({ path, size, parts: ["Music", dirName, name] });
        bytes += size;
      }
    }
  }
  return { missing, orphans, bytes };
}

/**
 * What another program (iTunes) took off the iPod: tracks in Music Dash's
 * backup song list (made before our last sync) that the live one no longer
 * has. Resolves null without a backup, else { music: [tracks], podcasts, other }.
 */
export async function lostSinceBackup(info) {
  const bak = await device.read(device.BACKUP_PATH).catch(() => null);
  if (!bak) return null;
  const then = await api.post("ipod/read", { db: toBase64(bak), guid: info.guid });
  const have = new Set(info.tracks.map((t) => t.dbid));
  const gone = then.tracks.filter((t) => !have.has(t.dbid));
  return {
    music: gone.filter((t) => t.kind === "music"),
    podcasts: gone.filter((t) => t.kind === "podcast").length,
    other: gone.filter((t) => t.kind !== "music" && t.kind !== "podcast").length,
  };
}

/**
 * Queue the lost songs this library has, for the iPod `guid`. Resolves
 * { queued, notHere: [tracks the library lacks] }.
 */
export async function requeueLost(lost, guid) {
  const here = lost.music.filter((t) => t.in_library && t.key);
  const notHere = lost.music.filter((t) => !t.in_library);
  if (!here.length) return { queued: 0, notHere };
  const { tracks } = await api.post("ipod/resolve", { keys: here.map((t) => t.key) });
  const byKey = new Map(tracks.map((t) => [t.key, t.path]));
  const items = here.filter((t) => byKey.has(t.key)).map((t) => ({ path: byKey.get(t.key), title: t.title, artist: t.artist }));
  return { queued: queue.add(items, { device: guid }), notHere };
}

/**
 * Repair the song list from a checkFiles() result: takes the sync lock, backs
 * up the iTunesDB, writes the repaired one and deletes the stray files the
 * server could not relink. Resolves to { relinked, dropped, deleted, tracks }.
 */
export async function repair({ health, onLock } = {}) {
  await device.acquireLock(onLock);
  try {
    const db = await device.read(device.DB_PATH);
    if (!db) throw new Error("iPod_Control/iTunes/iTunesDB is missing on the iPod.");
    const guid = await device.readGuid({ ask: true });
    if (!guid) throw new Error("The iPod's FireWire GUID is needed to sign the song list.");
    await device.write(device.BACKUP_PATH, db);
    const r = await api.post("ipod/repair", {
      db: toBase64(db), guid,
      missing: health.missing.map((t) => t.id),
      orphans: health.orphans.map((o) => ({ path: o.path, size: o.size })),
    });
    const next = fromBase64(r.db);
    await device.write(device.DB_PATH, next);
    const back = await device.read(device.DB_PATH);
    if (!back || back.byteLength !== next.byteLength) {
      throw new Error("The repaired song list could not be read back from the iPod; use \"Restore backup\".");
    }
    let deleted = 0;
    const partsOf = new Map(health.orphans.map((o) => [o.path, o.parts]));
    for (const path of r.delete) {
      const parts = partsOf.get(path);
      if (parts && await device.remove(parts).catch(() => false)) deleted++;
    }
    return { relinked: r.relinked.length, dropped: r.dropped, deleted, tracks: r.tracks };
  } finally {
    await device.releaseLock();
  }
}
