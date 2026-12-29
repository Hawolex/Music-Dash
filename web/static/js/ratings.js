// Song ratings (1-5) of the signed-in user, separate from the star (favourite).
// Loaded once and kept in memory; views that show ratings repaint when one changes.

import { api } from "./api.js";
import { h, icon, mount, toast } from "./dom.js";

let ratings = new Map();   // path -> 1..5
const listeners = new Set();
let loaded = null;

/** Load my ratings once (later calls reuse the same promise). */
export function loadRatings() {
  loaded ||= api.get("ratings/keys").then((r) => {
    ratings = new Map(Object.entries(r.ratings || {}));
    listeners.forEach((fn) => fn());
  }).catch(() => { loaded = null; });
  return loaded;
}

/** Forget the cached ratings and load them again (after an import from the iPod). */
export function reloadRatings() { loaded = null; return loadRatings(); }

/** My rating of a song (1-5), or 0 when it has none. Answers from memory, so
 *  everything is 0 until loadRatings() has answered. */
export const ratingOf =(path) => ratings.get(path) || 0;

/** Subscribe to rating changes; returns an unsubscribe function. */
export function onRatingChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Rate a song 1-5, or 0 to clear. */
export async function setRating(path, rating) {
  const before = ratings.get(path) || 0;
  rating ? ratings.set(path, rating) : ratings.delete(path);
  listeners.forEach((fn) => fn());
  try {
    await api.post("ratings", { path, rating });
  } catch (err) {
    before ? ratings.set(path, before) : ratings.delete(path);
    listeners.forEach((fn) => fn());
    toast(err.message);
  }
}

/** "★★★☆☆" as a small inline element; empty element when unrated. */
export function stars(rating, { className = "stars" } = {}) {
  const el = h(`span.${className}`, { "aria-label": rating ? `${rating} of 5` : "Not rated" });
  for (let i = 1; i <= 5; i++) el.append(icon("star", i <= rating ? "fill" : "light"));
  el.classList.toggle("is-empty", !rating);
  return el;
}

/** Five clickable stars for one song (a table cell). Clicking the lit star
 * clears the rating. repaintPickers(root) refreshes them after a change. */
export function ratingPicker(path, { name = "" } = {}) {
  const el = h("span.stars.stars-pick", { dataset: { path } });
  for (let i = 1; i <= 5; i++) {
    el.append(h("button", { type: "button", "aria-label": `Rate ${name} ${i} of 5`, title: `${i} of 5`,
      onclick: () => setRating(path, ratingOf(path) === i ? 0 : i) }));
  }
  paintPicker(el);
  return el;
}

/** Draw a picker's five stars for the current rating of its song (data-path). */
function paintPicker(el) {
  const r = ratingOf(el.dataset.path);
  el.classList.toggle("is-empty", !r);
  el.querySelectorAll("button").forEach((b, i) => { mount(b, icon("star", i < r ? "fill" : "light")); b.setAttribute("aria-pressed", String(i + 1 === r)); });
}

/** Small read-only stars after a title (phones, where the Rating column is hidden). */
export function ratingBadge(path) {
  const el = h("span.stars.stars-inline.stars-badge", { dataset: { path } });
  paintBadge(el);
  return el;
}

/** Draw a badge: one filled star per point of its song's rating, nothing when unrated. */
function paintBadge(el) {
  const r = ratingOf(el.dataset.path);
  el.classList.toggle("is-empty", !r);
  el.setAttribute("aria-label", r ? `${r} of 5` : "Not rated");
  mount(el, Array.from({ length: r }, () => icon("star", "fill")));
}

/** Repaint every rating picker and badge under `root` (after loadRatings or a change). */
export function repaintPickers(root = document) {
  root.querySelectorAll(".stars-pick").forEach(paintPicker);
  root.querySelectorAll(".stars-badge").forEach(paintBadge);
}

/** Context-menu items: rate 1-5 and clear. `getPaths` gives the songs to rate. */
export function rateItems(getPaths) {
  const paths = getPaths();
  const current = paths.length === 1 ? ratingOf(paths[0]) : 0;
  const items = [5, 4, 3, 2, 1].map((n) => ({
    label: "★".repeat(n) + "☆".repeat(5 - n), note: n === current ? "current" : "",
    onclick: () => paths.forEach((p) => setRating(p, n)),
  }));
  if (current || paths.length > 1) items.push({ sep: true }, { label: "Clear rating", icon: "x", onclick: () => paths.forEach((p) => setRating(p, 0)) });
  return items;
}
