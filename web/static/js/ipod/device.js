// The connected iPod: picking the drive, restoring the remembered handle,
// reading the FireWire GUID and the sync lock. All paths here are relative to
// the iPod_Control folder, e.g. ["iTunes", "iTunesDB"].

import { forgetHandle, loadHandle, saveHandle } from "./handles.js";
import { child, dirAt, fileExists, readFile, removeFile, writeFile, statFile } from "./fs.js";
import { customBox } from "../dialog.js";
import { h, icon } from "../dom.js";
import * as usb from "./usb.js";

export const DB_PATH = ["iTunes", "iTunesDB"];
export const PLAYCOUNTS_PATH = ["iTunes", "Play Counts"];
export const BACKUP_PATH = ["iTunes", "iTunesDB.musicdash-backup"];
// What Music Dash last wrote as the song list: its size and hash, when, by which
// server. A song list that differs was changed by something else (iTunes).
export const NOTE_PATH = ["iTunes", "musicdash-db.json"];
const LOCK_PATH = ["iTunes", "musicdash.lock"];
const LOCK_MAX_AGE_MS = 10 * 60 * 1000;
const GUID_KEY = "md.ipod.guid:";

let root = null;     // the picked folder (normally the drive root, e.g. E:\)
let control = null;  // its iPod_Control folder

/** File System Access is only exposed in Chromium, and only in secure contexts. */
export const supported = () => typeof window.showDirectoryPicker === "function";

/** True while this page holds an iPod's iPod_Control folder (after connect() or restore()). */
export const isConnected =() => !!control;

/** The drive or folder name the user picked ("E:\" on Windows). */
export const driveName = () => (root ? root.name : "");

/** The picked folder itself (the drive root), for walking the whole drive. */
export const rootHandle = () => root;

/** Find iPod_Control in the picked folder (or accept iPod_Control itself). */
async function findControl(dir) {
  const ctl = dir.name.toLowerCase() === "ipod_control" ? dir : await child(dir, "iPod_Control", "directory");
  if (!ctl) return null;
  return (await fileExists(ctl, DB_PATH)) ? ctl : null;
}

/** Make `dir` the connected iPod: keep it and its iPod_Control folder. Throws
 *  when there is no iPod_Control/iTunes/iTunesDB in it. */
async function attach(dir) {
  const ctl = await findControl(dir);
  if (!ctl) {
    throw new Error("This is not an iPod: iPod_Control/iTunes/iTunesDB is missing. " +
      "Pick the iPod drive itself (for example E:\\). If the folder looks empty, the iPod may need to be set up once in iTunes.");
  }
  root = dir;
  control = ctl;
}

/** Ask the user for the iPod drive (needs a user gesture) and remember it. */
export async function connect() {
  const dir = await window.showDirectoryPicker({ mode: "readwrite", id: "ipod" });
  await attach(dir);
  await saveHandle(dir);
}

/**
 * Reuse the remembered drive. With ask=true (inside a click handler) the
 * browser may show its permission prompt. Resolves to one of:
 * "none" (never connected), "prompt" (needs a click), "ready", "missing"
 * (permission fine, but the iPod is not plugged in or not an iPod anymore).
 */
export async function restore({ ask = false } = {}) {
  if (control) return "ready";
  const handle = await loadHandle();
  if (!handle) return "none";
  const opts = { mode: "readwrite" };
  let perm = await handle.queryPermission(opts);
  if (perm === "prompt" && ask) perm = await handle.requestPermission(opts);
  if (perm !== "granted") return "prompt";
  try {
    await attach(handle);
    return "ready";
  } catch {
    return "missing";
  }
}

/**
 * False once the connected drive is gone (unplugged): the page then forgets it
 * until restore() finds it again (the permission itself is kept).
 */
export async function stillThere() {
  if (!control) return false;
  try {
    await control.getDirectoryHandle("iTunes");
    return true;
  } catch {
    root = null;
    control = null;
    return false;
  }
}

/** Name of the remembered drive, even before permission is granted. */
export async function rememberedName() {
  const handle = await loadHandle();
  return handle ? handle.name : "";
}

/** Forget the drive (the next connect asks again). */
export async function disconnect() {
  root = null;
  control = null;
  await forgetHandle();
}

/** The connected iPod_Control folder; throws "No iPod connected." when there is none. */
function need() {
  if (!control) throw new Error("No iPod connected.");
  return control;
}

// Path helpers bound to the connected iPod_Control folder.
export const read = (parts) => readFile(need(), parts);
/** { size, lastModified } of a file under iPod_Control, or null when it is not there. */
export const stat =(parts) => statFile(need(), parts);
/** Write a file; writing the song list also records its fingerprint (NOTE_PATH). */
export async function write(parts, data) {
  await writeFile(need(), parts, data);
  if (parts.join("/") === DB_PATH.join("/")) {
    const note = { ...fingerprint(data), at: new Date().toISOString(), origin: location.origin };
    await writeFile(need(), NOTE_PATH, new TextEncoder().encode(JSON.stringify(note))).catch(() => {});
  }
}

/** { size, hash } of a buffer (FNV-1a, 32 bit): enough to see that it changed. */
export function fingerprint(buf) {
  const bytes = new Uint8Array(buf);
  let hash = 0x811c9dc5;
  for (let i = 0; i < bytes.length; i++) hash = Math.imul(hash ^ bytes[i], 0x01000193) >>> 0;
  return { size: bytes.length, hash: hash.toString(16) };
}

/** The note of the last Music Dash write of the song list, or null. */
export async function dbNote() {
  const buf = await read(NOTE_PATH).catch(() => null);
  if (!buf) return null;
  try {
    const note = JSON.parse(new TextDecoder().decode(buf));
    return note && typeof note.hash === "string" ? note : null;
  } catch {
    return null;
  }
}
/** Delete a file under iPod_Control; resolves to false when it was not there. */
export const remove =(parts) => removeFile(need(), parts);
/** True when a file exists under iPod_Control (names are matched case-insensitively). */
export const exists =(parts) => fileExists(need(), parts);
/** The directory handle at a path under iPod_Control; null when a part is
 *  missing, unless opts.create is set, which makes the missing folders. */
export const folder =(parts, opts) => dirAt(need(), parts, opts);

/** ":iPod_Control:Music:F01:ABCD.mp3" -> ["Music", "F01", "ABCD.mp3"] */
export function ipodPathParts(ipodPath) {
  const parts = String(ipodPath || "").split(":").filter(Boolean);
  if (parts.length && parts[0].toLowerCase() === "ipod_control") parts.shift();
  return parts;
}

const decode = (buf) => (buf ? new TextDecoder().decode(buf) : "");

/** The FireWire GUID a file on the iPod names: Device/SysInfo, then
 *  Device/SysInfoExtended; null when neither has one. */
async function guidInFiles() {
  const sysInfo = decode(await read(["Device", "SysInfo"]).catch(() => null));
  let m = sysInfo.match(/FirewireGuid:\s*(?:0x)?([0-9a-f]{16})/i);
  if (m) return m[1].toUpperCase();
  const extended = decode(await read(["Device", "SysInfoExtended"]).catch(() => null));
  m = extended.match(/<key>FireWireGUID<\/key>\s*<string>(?:0x)?([0-9a-f]{16})<\/string>/i);
  return m ? m[1].toUpperCase() : null;
}

/**
 * The iPod's FireWire GUID (16 hex digits): what the server knows the iPod by,
 * and what a nano 3G or a classic needs its song list signed with. Tried in
 * turn: the iPod's own files, the iPod as the browser sees it over USB (when
 * allowed before, and exactly one is plugged in), what this browser remembers
 * for the drive. With ask=true the user is asked as a last resort (askGuid).
 * sync.readTracks has one more source: the signature of the song list.
 */
export async function readGuid({ ask = false } = {}) {
  const inFiles = await guidInFiles();
  if (inFiles) return inFiles;
  const overUsb = await usb.attached();
  if (overUsb.length === 1) return overUsb[0].guid;
  const remembered = localStorage.getItem(GUID_KEY + driveName());
  if (remembered && /^[0-9A-F]{16}$/.test(remembered)) return remembered;
  if (!ask) return null;
  const guid = await askGuid();
  if (guid) rememberGuid(guid);
  return guid;
}

/** Ask which iPod this is: the browser reads the GUID from the iPod over USB
 *  (one press, then the iPod is picked in the browser's own list), or the user
 *  types it. Resolves to the GUID, or null when the box was cancelled. */
function askGuid() {
  const canRead = usb.supported();
  return customBox({
    title: "Which iPod is this?",
    text: "This iPod does not keep its FireWire GUID in a file. Music Dash knows the iPod by it, and a nano 3G or a classic " +
      "only accepts a song list that is signed with it." +
      (canRead ? "\n\nThe browser can read it from the iPod: press the button and choose \"iPod\" in the list that opens." : ""),
    build: (close) => {
      const note = h("p.dialog-note", { role: "status" });
      const input = h("input.input.dialog-input", { type: "text", placeholder: "16 digits", "aria-label": "FireWire GUID",
        autocomplete: "off", spellcheck: "false", maxlength: 18, autofocus: !canRead });
      // Take the typed GUID when it is one; else say what a GUID looks like.
      const useTyped = () => {
        const guid = input.value.trim().replace(/^0x/i, "").toUpperCase();
        if (/^[0-9A-F]{16}$/.test(guid)) close(guid);
        else note.textContent = "A FireWire GUID is 16 characters: digits and the letters A to F.";
      };
      input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); useTyped(); } });
      const readIt = h("button.btn.btn-primary", { type: "button", autofocus: true, onclick: async () => {
        note.textContent = "";
        try {
          const found = await usb.request();
          if (found) close(found.guid);
        } catch (err) {
          note.textContent = err.message;
        }
      } }, icon("usb"), "Read it from the iPod");
      const typing = [
        h("p.dialog-text", "Type the 16-character GUID (for example 000A27001A3E0820). In Windows it is in Device Manager: " +
          "the iPod, Details, Device instance path, the part after the last backslash."),
        h("div.dialog-row", input, h("button.btn.btn-ghost", { type: "button", onclick: useTyped }, "Use this GUID")),
      ];
      return { body: h("div.dialog-stack",
        canRead ? readIt : null,
        canRead ? h("details.dialog-more", h("summary", "Type it instead"), ...typing) : typing,
        note) };
    },
  });
}

/** Remember the GUID of the connected iPod in this browser, for a GUID that
 *  is in no file on it (read over USB, found by its signature, or typed). */
export function rememberGuid(guid) {
  localStorage.setItem(GUID_KEY + driveName(), guid);
}

/**
 * Write the GUID into the iPod's own Device/SysInfo, as the line other iPod
 * software reads too ("FirewireGuid: 0x..."), so the iPod says which one it is
 * in every browser and on every server from then on. Only for a GUID that is
 * proven (the song list's signature matches it). A file that names a GUID is
 * left alone; anything else in the file is kept. Resolves to true when written.
 */
export async function saveGuid(guid) {
  if (await guidInFiles()) return false;
  const text = decode(await read(["Device", "SysInfo"]).catch(() => null));
  const before = text && !text.endsWith("\n") ? `${text}\n` : text;
  await write(["Device", "SysInfo"], `${before}FirewireGuid: 0x${guid}\n`);
  return true;
}

/**
 * What the iPod says about its own model: { modelNum, serial }, each null when
 * the iPod does not have it. `modelNum` is ModelNumStr from Device/SysInfo
 * ("MB261": Apple's order number), `serial` the serial number from SysInfo or
 * SysInfoExtended. The server looks the model up from these (ipodmodels.py).
 */
export async function readModel() {
  const sysInfo = decode(await read(["Device", "SysInfo"]).catch(() => null));
  const extended = decode(await read(["Device", "SysInfoExtended"]).catch(() => null));
  const line = (key) => (sysInfo.match(new RegExp(`^${key}:\\s*([A-Za-z0-9]+)\\s*$`, "m")) || [])[1] || null;
  const fromPlist = (extended.match(/<key>SerialNumber<\/key>\s*<string>([A-Za-z0-9]+)<\/string>/) || [])[1] || null;
  return { modelNum: line("ModelNumStr"), serial: line("pszSerialNumber") || fromPlist };
}

/** Forget a typed GUID (when it turned out to be wrong). */
export const forgetGuid = () => localStorage.removeItem(GUID_KEY + driveName());

/** The current lock, if any: { origin, at } with `at` in ms. */
export async function readLock() {
  const text = decode(await read(LOCK_PATH).catch(() => null));
  if (!text) return null;
  try {
    const lock = JSON.parse(text);
    return { origin: String(lock.origin || "unknown"), at: Number(lock.at) || 0 };
  } catch {
    return { origin: "unknown", at: 0 };
  }
}

/**
 * Take the sync lock. A lock younger than 10 minutes means another Music Dash
 * (or this one in another tab) may be writing; then `override(lock)` decides.
 */
export async function acquireLock(override = async () => false) {
  const lock = await readLock();
  if (lock && Date.now() - lock.at < LOCK_MAX_AGE_MS && !(await override(lock))) {
    throw new Error(`The iPod is being synced by ${lock.origin} (started ${new Date(lock.at).toLocaleTimeString()}). Try again later.`);
  }
  await write(LOCK_PATH, JSON.stringify({ origin: location.origin, at: Date.now() }));
}

/** Delete the sync lock file. Does nothing without an iPod; a failure is ignored. */
export async function releaseLock() {
  if (control) await remove(LOCK_PATH).catch(() => {});
}

/** Write the backup made before the last sync back over the iTunesDB. */
export async function restoreBackup() {
  const backup = await read(BACKUP_PATH);
  if (!backup) throw new Error("There is no Music Dash backup on this iPod.");
  await write(DB_PATH, backup);
  return backup.byteLength;
}
