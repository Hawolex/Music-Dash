// Cover art on the iPod. The nano 3G shows art only from iPod_Control/Artwork:
// the ArtworkDB lists the images, F<format>_<n>.ithmb files hold the pixels,
// and each track in the iTunesDB links to an image. The server
// (ipodartwork.py) builds all of that; this module does the file work:
//
//   1. read the ArtworkDB (if any) and the sizes of the .ithmb files,
//   2. send them with the iTunesDB to /api/ipod/artwork,
//   3. append each returned chunk at the end of its .ithmb file,
//   4. write the new ArtworkDB, then the new (signed) iTunesDB.
//
// .ithmb files are only appended to, so a run that stops half-way leaves
// unused bytes at most; the ArtworkDB and iTunesDB are written last. The
// server makes a limited number of images per round; rounds repeat until
// every track that has a cover got it.

import { api } from "../api.js";
import { toBase64, fromBase64 } from "./b64.js";
import { child } from "./fs.js";
import * as device from "./device.js";

const ARTWORK_DIR = ["Artwork"];
const ARTWORKDB_PATH = ["Artwork", "ArtworkDB"];
const ITHMB = /^F\d+_\d+\.ithmb$/i;
const MAX_ROUNDS = 500;

/** Sizes of the .ithmb files in iPod_Control/Artwork (created when missing). */
async function ithmbSizes(dir) {
  const sizes = {};
  for await (const [name, entry] of dir.entries()) {
    if (entry.kind === "file" && ITHMB.test(name)) sizes[name] = (await entry.getFile()).size;
  }
  return sizes;
}

/** Fetch one chunk and write it at `offset` of `file`, which must end exactly there. */
async function appendChunk(dir, { file, offset, size, token }, signal) {
  const res = await fetch(`/api/ipod/artwork/chunk/${encodeURIComponent(token)}`, { signal });
  if (!res.ok) throw new Error(`Could not get cover data (${res.status}).`);
  const data = await res.arrayBuffer();
  if (data.byteLength !== size) throw new Error("Cover data arrived incomplete.");
  const fh = await child(dir, file, "file", { create: true });
  const current = (await fh.getFile()).size;
  if (current !== offset) throw new Error(`${file} changed during the cover step (${current} bytes, expected ${offset}).`);
  const out = await fh.createWritable({ keepExistingData: true });
  try {
    await out.seek(offset);
    await out.write(data);
    await out.close();
  } catch (err) {
    await out.abort().catch(() => {});
    throw err;
  }
}

/**
 * Give tracks cover art.
 * opts.db: the iTunesDB as it is on the iPod now (Uint8Array / ArrayBuffer).
 * opts.guid: FireWire GUID (the iTunesDB is re-signed).
 * opts.only: iPod track ids to cover, or null for every track without art.
 * opts.hints: [{ id, path }] or [{ id, episode_id }] for tracks just added.
 * opts.onProgress({ images, linked }): after each round.
 * Resolves to { images, linked, noCover, db } (db = the iTunesDB last written).
 */
export async function addArtwork({ db, guid, only = null, hints = [], onProgress = () => {}, signal } = {}) {
  const dir = await device.folder(ARTWORK_DIR, { create: true });
  let current = db instanceof Uint8Array ? db : new Uint8Array(db);
  const total = { images: 0, linked: 0, noCover: 0 };
  for (let round = 0; round < MAX_ROUNDS; round++) {
    if (signal?.aborted) throw new DOMException("Cover step stopped.", "AbortError");
    const artworkdb = await device.read(ARTWORKDB_PATH).catch(() => null);
    const r = await api.post("ipod/artwork", {
      db: toBase64(current),
      guid,
      artworkdb: artworkdb ? toBase64(artworkdb) : null,
      ithmb_sizes: await ithmbSizes(dir),
      only,
      hints,
    });
    for (const a of r.appends) await appendChunk(dir, a, signal);
    const next = fromBase64(r.db);
    await device.write(ARTWORKDB_PATH, fromBase64(r.artworkdb));
    await device.write(device.DB_PATH, next);
    current = next;
    total.images += r.images;
    total.linked += r.linked;
    total.noCover = r.no_cover;
    onProgress({ images: total.images, linked: total.linked, remaining: r.remaining });
    if (!r.remaining || !r.images) break;
  }
  return { ...total, db: current };
}

/**
 * "Add covers to iPod": the cover step alone, for songs synced before (or by
 * iTunes without art). Takes the sync lock and backs up the iTunesDB first.
 */
export async function addCoversOnly({ onProgress = () => {}, onLock, signal } = {}) {
  await device.acquireLock(onLock);
  try {
    const db = await device.read(device.DB_PATH);
    if (!db) throw new Error("iPod_Control/iTunes/iTunesDB is missing on the iPod.");
    const guid = await device.readGuid({ ask: true });
    if (!guid) throw new Error("The iPod's FireWire GUID is needed to sign the song list.");
    await device.write(device.BACKUP_PATH, db);
    return await addArtwork({ db, guid, onProgress, signal });
  } finally {
    await device.releaseLock();
  }
}
