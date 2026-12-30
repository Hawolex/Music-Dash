// Opening an artist or an album: its page starts loading while the pointer rests
// on the link (or a finger rests on it), so it is ready by the click.
// api.js keeps the answer for a few seconds and the page takes it from there.

import { prefetch } from "./api.js";
import { safeDecode } from "./format.js";

const REST_MS = 80;   // how long the pointer rests on a link before it counts
const LINKS = "a[href^='#/artist/'], a[href^='#/album/']";
let timer = 0;
let restingOn = null;

/** The API request a link's page makes first, as [path, params], or null. */
function requestFor(href) {
  const m = /^#\/(artist|album)\/([^?]*)/.exec(href || "");
  if (!m) return null;
  const args = m[2].split("/").map(safeDecode);
  if (m[1] === "artist" && args[0]) return ["artist", { name: args[0] }];
  if (m[1] === "album" && args[0] && args[1]) return ["album", { artist: args[0], dir: args[1] }];
  return null;
}

/** Start loading the page `link` opens. */
function load(link) {
  const req = requestFor(link.getAttribute("href"));
  if (req) prefetch(...req);
}

document.addEventListener("pointerover", (ev) => {
  if (ev.pointerType !== "mouse") return;
  const link = ev.target.closest?.(LINKS) || null;
  if (link === restingOn) return;
  clearTimeout(timer);
  restingOn = link;
  if (link) timer = setTimeout(() => load(link), REST_MS);
}, { passive: true });

// A finger: load when it has rested on the link for REST_MS without moving, so
// scrolling a grid of artists does not load every artist the finger starts on.
let touchTimer = 0;
document.addEventListener("touchstart", (ev) => {
  clearTimeout(touchTimer);
  const link = ev.target.closest?.(LINKS);
  if (link) touchTimer = setTimeout(() => load(link), REST_MS);
}, { passive: true, capture: true });
["touchmove", "touchcancel"].forEach((type) =>
  document.addEventListener(type, () => clearTimeout(touchTimer), { passive: true, capture: true }));
