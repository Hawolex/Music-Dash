// One sync run: read the iPod's song list, remove the tracks marked for
// removal, copy the queued songs that are not on it yet, and let the server
// write a new signed iTunesDB. Nothing is removed from the iPod unless it was
// explicitly marked; the queue only ever adds. Podcasts are the one exception:
// finished episodes outside a podcast's keep-N go (ipod/podcasts.js).
//
// Order matters for space and for safety. Removals come first, in a write of
// their own, so a full iPod gets room before anything is copied: the list
// without the removed tracks is written and read back, then their files are
// deleted. Then files are copied, and the iTunesDB with the new tracks is
// written last. If anything fails before that write, the files copied in this
// run are deleted again and the iPod is as it was after the removals. Cover
// art for the new tracks is added after that (ipod/artwork.js); if it fails
// the sync still counts as done and the result carries a warning.

import { api } from "../api.js";
import { toBase64, fromBase64 } from "./b64.js";
import * as device from "./device.js";
import * as queue from "./queue.js";
import { forgetPlays } from "../plays.js";
import * as mdPlaylists from "./playlists.js";
import { fetchEpisode, planPodcasts, shareSettings } from "./podcasts.js";
import { addArtwork } from "./artwork.js";

const MUSIC_DIRS = 20; // F00..F19
const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

/** Byte-for-byte equality of two ArrayBuffers (null-safe). */
export function sameBytes(a, b) {
  if (!a || !b || a.byteLength !== b.byteLength) return false;
  const x = new Uint8Array(a), y = new Uint8Array(b);
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

/** How many iPod songs would get a rating from this server at a sync (see ipodsync._push_ratings). */
export const ratingsToPush = (tracks) => tracks.filter((t) => t.md_rating && t.md_rating !== t.rating && !t.rating_new).length;

/** Read the iTunesDB and let the server parse it.
 *
 *  The iPod's GUID comes from device.readGuid (its files, USB, this browser's
 *  memory). When that gives nothing the server tries the song list's signature
 *  against my registered iPods (`guid_found`), and with ask=true the user is
 *  asked last. A GUID that the signature proves is written to the iPod's
 *  SysInfo (device.saveGuid), so it is in a file the next time. */
export async function readTracks({ ask = false } = {}) {
  const db = await device.read(device.DB_PATH);
  if (!db) throw new Error("iPod_Control/iTunes/iTunesDB is missing on the iPod.");
  let guid = await device.readGuid();
  // Play Counts holds plays and bookmarks since the last sync; the server merges it in memory.
  const playcounts = await device.read(device.PLAYCOUNTS_PATH).catch(() => null);
  // When the iPod last wrote its Play Counts file: the time of the newest play,
  // bookmark or rating made on the device. Settles rating conflicts with the server.
  const pcStat = playcounts ? await device.stat(device.PLAYCOUNTS_PATH).catch(() => null) : null;
  const playcountsAt = pcStat ? new Date(pcStat.lastModified).toISOString() : null;
  const dbStat = await device.stat(device.DB_PATH).catch(() => null);
  const body = { db: toBase64(db), guid, playcounts: playcounts ? toBase64(playcounts) : null, playcounts_at: playcountsAt };
  let info = await api.post("ipod/read", body);
  if (!guid && info.guid_found) {
    guid = info.guid_found;
  } else if (!guid && ask) {
    guid = await device.readGuid({ ask: true });
    if (guid) info = await api.post("ipod/read", { ...body, guid });   // again, for the signature check
  }
  if (guid && info.hash_ok === true) {
    device.rememberGuid(guid);
    await device.saveGuid(guid).catch(() => {});   // a failed write only means it is asked for again
  }
  // Changed by something other than Music Dash (iTunes auto-sync) since our last write?
  const note = await device.dbNote();
  const fp = device.fingerprint(db);
  const foreign = note && (note.hash !== fp.hash || note.size !== fp.size) ? note : null;
  return { ...info, db, guid, playcounts, playcountsAt, dbAt: dbStat ? new Date(dbStat.lastModified).toISOString() : null, foreign };
}

/** Fetch the bytes to put on the iPod (the original MP3/AAC, or an MP3 copy converted by the server).
 *  A song the server could not give (gone from the disk, could not be converted)
 *  throws an error marked `songOnly`: the sync skips that song and goes on. */
async function fetchFile(path, signal) {
  const res = await fetch(`/api/ipod/file?path=${encodeURIComponent(path)}`, { signal });
  if (!res.ok) {
    let detail = `Could not get ${path} (${res.status}).`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* not JSON */ }
    const err = new Error(detail);
    err.songOnly = SONG_ONLY.has(res.status);
    throw err;
  }
  const ext = (res.headers.get("X-Ipod-Ext") || "").toLowerCase();
  return { blob: await res.blob(), ext };
}

// Answers about one song only: it is gone (404) or could not be made (500). Not
// signed in, no access or the server being away stop the whole sync instead.
const SONG_ONLY = new Set([404, 500]);
// This many songs failing one after another means something is wrong beyond
// those songs: the sync stops with the last error.
const MAX_FAILS_IN_A_ROW = 8;

const pad2 = (n) => String(n).padStart(2, "0");
const randomInt = (n) => Math.floor(Math.random() * n);

/** A Music/Fxx folder: random among the existing F00-F19, created when none exist. */
async function pickMusicDir(cache) {
  if (!cache.dirs) {
    const music = await device.folder(["Music"], { create: true });
    const found = [];
    for await (const [name, entry] of music.entries()) {
      const m = entry.kind === "directory" && name.match(/^F(\d\d)$/i);
      if (m && Number(m[1]) < MUSIC_DIRS) found.push(name);
    }
    cache.dirs = found;
  }
  const name = cache.dirs.length ? cache.dirs[randomInt(cache.dirs.length)] : `F${pad2(randomInt(MUSIC_DIRS))}`;
  const dir = await device.folder(["Music", name], { create: true });
  if (!cache.dirs.includes(name)) cache.dirs.push(name);
  return { name, dir };
}

/** A random 4-letter name that is free in the folder (and not used in this run). */
async function freeName(dir, ext, used) {
  for (let attempt = 0; attempt < 200; attempt++) {
    const base = Array.from({ length: 4 }, () => LETTERS[randomInt(26)]).join("");
    const name = `${base}.${ext}`;
    if (used.has(name.toLowerCase())) continue;
    try {
      await dir.getFileHandle(name);
      continue; // taken
    } catch (err) {
      if (err.name !== "NotFoundError") throw err;
    }
    used.add(name.toLowerCase());
    return name;
  }
  throw new Error("No free file name left in the iPod's music folder.");
}

/** Write a blob as the file `name` in a directory handle, replacing what was
 *  there. A failed write is aborted and the error rethrown. */
async function writeBlob(dir, name, blob) {
  const fh = await dir.getFileHandle(name, { create: true });
  const out = await fh.createWritable({ keepExistingData: false });
  try {
    await out.write(blob);
    await out.close();
  } catch (err) {
    await out.abort().catch(() => {});
    throw err;
  }
}

/**
 * Run a sync.
 * opts.queuePaths: library paths to add, or a function of the iPod's GUID that
 *   gives them (so songs aimed at one iPod only go to that one, queue.js).
 * opts.removeIds: iPod track ids (from readTracks) to remove.
 * opts.dropPlaylistIds: iPod playlist ids (from readTracks) to take off the iPod,
 *   whoever made them (the lists this server stopped syncing go on their own).
 * opts.onProgress({ phase, n, total, name, bytes, done }): progress updates.
 * opts.onLock(lock): resolve true to override a recent lock of another sync.
 * opts.signal: AbortSignal; stops before the next file.
 * opts.replaceOld: also replace the songs that are copies from the earlier AAC
 *   encoder (`reencode` on a track from readTracks; they crackle on some
 *   iPods): each is removed and copied again as MP3.
 * Resolves to { added, removed, skipped, missing, failed, ratings, episodes,
 *   playlistsDropped, artworkWarning, reencoded }; a run that had nothing to copy or
 *   write returns early with only { added, removed, skipped, missing } (and
 *   `ratings` when it removed tracks).
 */
export async function sync({ queuePaths = [], removeIds = [], dropPlaylistIds = [], onProgress = () => {}, onLock, signal, replaceOld = false } = {}) {
  const report = (phase, extra = {}) => onProgress({ phase, ...extra });
  const aborted = () => { if (signal?.aborted) throw new DOMException("Sync stopped.", "AbortError"); };

  await device.acquireLock(onLock);
  const copied = []; // { dir, name, size } written in this run
  let dbWritten = false;
  let newDb = null;  // the song list this run writes, once the server has made it
  try {
    report("reading");
    const current = await readTracks({ ask: true });
    const playcounts = current.playcounts;
    const onIpod = new Set(current.tracks.map((t) => t.key).filter(Boolean));
    const byId = new Map(current.tracks.map((t) => [t.id, t]));
    const removeSet = new Set(removeIds.filter((id) => byId.has(id)));
    // Copies from the earlier AAC encoder: removed and copied again as MP3.
    // They join the iPod queue first, so that a run which stops between the
    // removal and the copy still has them queued for the next one.
    const redo = replaceOld ? current.tracks.filter((t) => t.reencode && !removeSet.has(t.id)) : [];
    if (redo.length) {
      queue.add(redo.map((t) => ({ path: t.reencode, title: t.title, artist: t.artist })), { device: current.guid || null });
      redo.forEach((t) => removeSet.add(t.id));
    }

    report("planning");
    const wanted = typeof queuePaths === "function" ? queuePaths(current.guid || null) : queuePaths;
    // Music Dash playlists with "iPod" on (and aimed at this iPod, or at every
    // iPod): their songs join the add set (see playlists.js).
    const lists = await mdPlaylists.wanted(current.guid || null);
    const plMap = await mdPlaylists.readMap();
    const addPaths = [...new Set([...wanted, ...mdPlaylists.playlistPaths(lists), ...redo.map((t) => t.reencode)])];
    const plan = await mdPlaylists.planChunks(addPaths);
    const planned = new Set(plan.items.map((it) => it.path));
    const missing = wanted.filter((p) => !planned.has(p));
    const todo = [];
    const skipped = [];
    const keys = new Set();
    for (const it of plan.items) {
      // Already on the iPod (and not about to be removed), or twice in the queue.
      const removedTwin = current.tracks.some((t) => t.key === it.key && removeSet.has(t.id));
      if ((it.key && onIpod.has(it.key) && !removedTwin) || (it.key && keys.has(it.key))) {
        skipped.push(it.path);
        continue;
      }
      if (it.key) keys.add(it.key);
      todo.push(it);
    }
    // Playlists: only lists that changed since their last sync, are gone from the
    // iPod, or get songs copied now are written again (playlists.js).
    const copying = new Set(todo.map((it) => it.path));
    // A list can name another file of a song that is copied now (two copies of
    // one song in the library): it is written again too, so it gets the new copy.
    const copyKeys = new Set(todo.map((it) => it.key).filter(Boolean));
    const keyOf = new Map(plan.items.map((it) => [it.path, it.key]));
    const plPlan = mdPlaylists.planPlaylists(lists, plMap, {
      onDevice: new Set((current.playlists || []).map((p) => p.id)),
      deviceLists: current.playlists || [],
      force: (p) => p.paths.some((x) => copying.has(x) || copyKeys.has(keyOf.get(x))),
    });
    // Lists marked for removal by hand: dropped whoever made them, not written
    // in this run, and forgotten in the mapping file if they were ours.
    const byHand = new Set(dropPlaylistIds.filter((id) => (current.playlists || []).some((p) => p.id === id)));
    if (byHand.size) {
      for (let i = plPlan.send.length - 1; i >= 0; i--) {
        if (!byHand.has(plPlan.send[i].ipod_playlist_id)) continue;
        plPlan.send.splice(i, 1); plPlan.keys.splice(i, 1); plPlan.sigs.splice(i, 1);
      }
      for (const [k, v] of Object.entries(plMap.playlists)) {
        if (byHand.has(v.ipod_id) && !plPlan.dropKeys.includes(k)) plPlan.dropKeys.push(k);
      }
      plPlan.drop = [...new Set([...plPlan.drop, ...byHand])];
    }

    // Podcasts: new episodes to add, finished ones to remove (ipod/podcasts.js).
    report("podcasts");
    await shareSettings().catch((err) => console.warn("Podcast settings file skipped:", err));
    const pods = await planPodcasts(current.tracks, current.guid || null);
    pods.remove.forEach((id) => { if (byId.has(id)) removeSet.add(id); });
    todo.push(...pods.items);

    const states = pods.push || [];
    // podcast_fix: episodes written before the Podcasts-menu fix; one write repairs them.
    // Ratings given here that the iPod does not have yet (a rating set on the
    // iPod since the last sync wins and is not counted).
    const ratingsDue = ratingsToPush(current.tracks);
    const nothing = !todo.length && !removeSet.size && !plPlan.send.length && !plPlan.drop.length && !states.length && !ratingsDue;
    if (nothing && !(current.podcast_fix > 0)) {
      queue.removeSynced(skipped, current.guid || null);
      report("done", { total: 0 });
      return { added: 0, removed: 0, skipped: skipped.length, missing };
    }

    report("backup");
    await device.write(device.BACKUP_PATH, current.db);

    // Removals go first, in a write of their own, so the space they free is
    // there before anything is copied. The song list on the disk never refers
    // to a deleted file: the list is written and read back, then the files go.
    let baseDb = current.db;
    let removed = 0;
    if (removeSet.size) {
      report("removing", { total: removeSet.size });
      const first = await api.post("ipod/write", {
        db: toBase64(current.db), guid: current.guid, add: [], episodes: [], remove: [...removeSet],
        playcounts: playcounts ? toBase64(playcounts) : null, playcounts_at: current.playcountsAt, playlists: [], drop_playlist_ids: [], states: [],
      });
      baseDb = fromBase64(first.db);
      await device.write(device.DB_PATH, baseDb);
      if (!sameBytes(await device.read(device.DB_PATH), baseDb)) {
        throw new Error("The song list without the removed tracks could not be read back from the iPod as written. " +
          "Use \"Restore backup\" and sync again.");
      }
      if (playcounts) { await device.remove(device.PLAYCOUNTS_PATH).catch(() => {}); forgetPlays(); }
      for (const id of first.removed_ids || []) {
        const parts = device.ipodPathParts(byId.get(id)?.ipod_path);
        if (parts.length) await device.remove(parts).catch(() => {});
      }
      removed = first.removed;
      if (!todo.length && !plPlan.send.length && !plPlan.drop.length && !states.length && !ratingsDue) {
        queue.removeSynced(skipped, current.guid || null);
        report("done", { total: 0 });
        return { added: 0, removed, skipped: skipped.length, missing, ratings: first.ratings || 0 };
      }
    }

    const dirCache = {};
    const used = new Set();
    const add = [];
    const episodes = [];
    let doneBytes = 0;
    const failed = [];   // { name, reason } of songs the server could not give; they stay in the queue
    let failsInARow = 0;
    for (let i = 0; i < todo.length; i++) {
      aborted();
      const it = todo[i];
      const label = [it.artist, it.title].filter(Boolean).join(" - ") || it.path;
      report("copy", { n: i + 1, total: todo.length, name: label, bytes: doneBytes, convert: it.convert });
      let got;
      try {
        got = it.episode_id ? await fetchEpisode(it.episode_id, signal) : await fetchFile(it.path, signal);
      } catch (err) {
        if (!err.songOnly || ++failsInARow >= MAX_FAILS_IN_A_ROW) throw err;
        console.warn("iPod sync: skipped", it.path, err.message);
        failed.push({ name: label, reason: err.message });
        continue;
      }
      failsInARow = 0;
      const { blob, ext: headerExt } = got;
      const ext = headerExt === "mp3" || headerExt === "m4a" ? headerExt : it.ext;
      const { name: dirName, dir } = await pickMusicDir(dirCache);
      const name = await freeName(dir, ext, used);
      await writeBlob(dir, name, blob);
      copied.push({ dir, name, size: blob.size });
      doneBytes += blob.size;
      const ipodPath = `:iPod_Control:Music:${dirName}:${name}`;
      if (it.episode_id) episodes.push({ episode_id: it.episode_id, ipod_path: ipodPath, size: blob.size });
      else add.push({ path: it.path, ipod_path: ipodPath, size: blob.size });
    }
    aborted();

    // Every copy must be complete on the disk before the song list refers to it.
    for (const { dir, name, size } of copied) {
      const onDisk = (await (await dir.getFileHandle(name)).getFile()).size;
      if (onDisk !== size) throw new Error(`The copy of ${name} on the iPod is incomplete (${onDisk} of ${size} bytes).`);
    }
    // The song list must still be the one this run started from. Another browser
    // tab or Music Dash server may have synced meanwhile; writing over its list
    // would strand the files it added and lose what it removed.
    if (!sameBytes(await device.read(device.DB_PATH), baseDb)) {
      throw new Error("The iPod's song list was changed by another sync while this one was copying. " +
        "This run changed nothing; reload the page and sync again.");
    }

    report("writing", { total: todo.length, bytes: doneBytes });
    const result = await api.post("ipod/write", {
      db: toBase64(baseDb),
      guid: current.guid,
      add,
      episodes,
      remove: [],
      playcounts: playcounts && !removeSet.size ? toBase64(playcounts) : null,
      playcounts_at: current.playcountsAt,
      playlists: plPlan.send,
      drop_playlist_ids: plPlan.drop,
      states,
    });
    newDb = fromBase64(result.db);
    await device.write(device.DB_PATH, newDb);
    dbWritten = true;
    if (!sameBytes(await device.read(device.DB_PATH), newDb)) {
      throw new Error("The new song list could not be read back from the iPod as written. " +
        "Use \"Restore backup\" and sync again.");
    }
    await mdPlaylists.saveMap(plMap, plPlan, result.playlists)
      .catch((err) => console.warn("could not save", mdPlaylists.MAP_PATH.join("/"), err));

    // The new iTunesDB already holds the play counts; iTunes deletes the file too.
    if (playcounts) { await device.remove(device.PLAYCOUNTS_PATH).catch(() => {}); forgetPlays(); }   // the iPod's plays are counted here now

    report("cleanup");
    queue.removeSynced([...result.added.map((a) => a.path), ...skipped], current.guid || null);

    // Cover art for the tracks of this run (ipod/artwork.js). The songs are on
    // the iPod already, so a failure here is only a warning.
    let artworkWarning = null;
    const hints = [
      ...result.added.map((a) => ({ id: a.id, path: a.path })),
      ...(result.episodes || []).map((e) => ({ id: e.id, episode_id: e.episode_id })),
    ];
    if (hints.length) {
      report("artwork");
      try {
        await addArtwork({
          db: fromBase64(result.db), guid: current.guid, only: hints.map((x) => x.id), hints, signal,
          onProgress: (p) => report("artwork", p),
        });
      } catch (err) {
        console.warn("iPod cover art failed", err);
        artworkWarning = err.name === "AbortError" ? "Cover art was stopped." : `Cover art failed: ${err.message}`;
      }
    }

    report("done", { total: todo.length, bytes: doneBytes });
    return { added: result.added.length, removed, skipped: skipped.length, missing, failed, ratings: result.ratings || 0,
      episodes: (result.episodes || []).length, playlistsDropped: plPlan.drop.length, artworkWarning, reencoded: redo.length };
  } catch (err) {
    if (!dbWritten) {
      // Unless the new song list did land on the disk after all (an error reported
      // late by the write): then it refers to the copied files, which must stay.
      const landed = newDb && await device.read(device.DB_PATH).then((d) => sameBytes(d, newDb)).catch(() => false);
      if (!landed) for (const { dir, name } of copied) await dir.removeEntry(name).catch(() => {});
    }
    throw err;
  } finally {
    await device.releaseLock();
  }
}
