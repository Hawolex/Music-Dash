// Stars: which tracks, albums and artists are favourites, shared by every view.
// The starred keys are loaded once and kept in memory; star buttons update
// themselves when a star changes anywhere on the page.

import { api } from "./api.js";
import { h, icon, toast } from "./dom.js";

const starred = { track: new Set(), album: new Set(), artist: new Set() };
const listeners = new Set();
let loaded = null;

// Star buttons that may be on the page: button -> { paint, seen, born }. One that
// has been on the page (seen) and left it is dropped at the next star change or
// sweep; one not on the page UNSEEN_MS after it was made goes too. Without that,
// every list ever shown would stay in memory (a search shows hundreds of buttons).
// A sweep runs SWEEP_DELAY_MS after new buttons are made, when their list is on
// the page. A clicked button signs up again, so its own click always shows.
const buttons = new Map();
const SWEEP_DELAY_MS = 1000;
const UNSEEN_MS = 5000;
let sweepQueued = false;

/** Drop the buttons that have left the page (or never came). */
function sweep() {
  sweepQueued = false;
  const now = performance.now();
  for (const [btn, b] of buttons) {
    if (btn.isConnected) b.seen = true;
    else if (b.seen || now - b.born > UNSEEN_MS) buttons.delete(btn);
  }
}

/** Tell subscribers and repaint the star buttons (not those that left the page). */
function tell() {
  listeners.forEach((fn) => fn());
  for (const [btn, b] of buttons) {
    if (btn.isConnected) b.seen = true;
    if (!btn.isConnected && b.seen) buttons.delete(btn);
    else b.paint();
  }
}

/** Load the starred keys once (later calls reuse the same promise). */
export function loadStars() {
  loaded ||= api.get("favorites/keys").then((k) => {
    starred.track = new Set(k.tracks);
    starred.album = new Set(k.albums);
    starred.artist = new Set(k.artists || []);
    tell();
  }).catch(() => { loaded = null; });
  return loaded;
}

/** Is this ref a favourite? kind: "track" | "album" | "artist". Answers from
 *  memory, so everything is unstarred until loadStars() has answered. */
export const isStarred =(kind, ref) => starred[kind].has(ref);

/** Subscribe to star changes; returns an unsubscribe function. */
export function onStarChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Star or unstar a ref. The change shows at once (subscribers are told) and
 *  is then saved to the server; when that fails it is put back and the error
 *  is shown as a toast. */
export async function setStar(kind, ref, on) {
  const before = starred[kind].has(ref);
  on ? starred[kind].add(ref) : starred[kind].delete(ref);
  tell();
  try {
    await api.post("favorites", { kind, ref, on });
  } catch (err) {
    before ? starred[kind].add(ref) : starred[kind].delete(ref);
    tell();
    toast(err.message);
  }
}

/** Album ref as stored by the server: "folder_artist/album_dir". */
export const albumRef = (artist, dir) => `${artist}/${dir}`;

/**
 * Star toggle button. opts.label shows text next to the icon (album page);
 * without it the button is icon-only (track rows).
 */
export function starButton(kind, ref, { label = false, name = "" } = {}) {
  const btn = h(`button.star-btn${label ? ".btn.btn-ghost" : ""}`, { type: "button" });
  // Draw the button for the current state (repainted by tell() while on the page).
  const paint = () => {
    const on = isStarred(kind, ref);
    btn.classList.toggle("is-on", on);
    btn.setAttribute("aria-pressed", String(on));
    btn.setAttribute("aria-label", `${on ? "Remove" : "Add"} ${name || kind} ${on ? "from" : "to"} favourites`);
    btn.replaceChildren(icon("star", on ? "fill" : "light"), label ? (on ? "Favourite" : "Add to favourites") : "");
  };
  const entry = { paint, seen: false, born: performance.now() };
  buttons.set(btn, entry);
  if (!sweepQueued) { sweepQueued = true; setTimeout(sweep, SWEEP_DELAY_MS); }
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    buttons.set(btn, entry);
    setStar(kind, ref, !isStarred(kind, ref));
  });
  paint();
  loadStars();
  return btn;
}
