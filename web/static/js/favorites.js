// Stars: which tracks, albums and artists are favourites, shared by every view.
// The starred keys are loaded once and kept in memory; star buttons update
// themselves when a star changes anywhere on the page.

import { api } from "./api.js";
import { h, icon, toast } from "./dom.js";

const starred = { track: new Set(), album: new Set(), artist: new Set() };
const listeners = new Set();
let loaded = null;

/** Load the starred keys once (later calls reuse the same promise). */
export function loadStars() {
  loaded ||= api.get("favorites/keys").then((k) => {
    starred.track = new Set(k.tracks);
    starred.album = new Set(k.albums);
    starred.artist = new Set(k.artists || []);
    listeners.forEach((fn) => fn());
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
  listeners.forEach((fn) => fn());
  try {
    await api.post("favorites", { kind, ref, on });
  } catch (err) {
    before ? starred[kind].add(ref) : starred[kind].delete(ref);
    listeners.forEach((fn) => fn());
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
  // Draw the button for the current state. A button that has been drawn and
  // has since left the page unsubscribes itself on the next star change.
  const paint = () => {
    if (!btn.isConnected && btn.dataset.drawn) { unsubscribe(); return; }
    btn.dataset.drawn = "1";
    const on = isStarred(kind, ref);
    btn.classList.toggle("is-on", on);
    btn.setAttribute("aria-pressed", String(on));
    btn.setAttribute("aria-label", `${on ? "Remove" : "Add"} ${name || kind} ${on ? "from" : "to"} favourites`);
    btn.replaceChildren(icon("star", on ? "fill" : "light"), label ? (on ? "Favourite" : "Add to favourites") : "");
  };
  const unsubscribe = onStarChange(paint);
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    setStar(kind, ref, !isStarred(kind, ref));
  });
  paint();
  loadStars();
  return btn;
}
