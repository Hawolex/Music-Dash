// Hash router: "#/name/arg1/arg2?query". Each route renders into #view and
// may register cleanup callbacks that run before the next view mounts.

import { safeDecode } from "./format.js";

const routes = new Map();
let cleanups = [];
let renderToken = 0;

/** Register a view: render(container, { args, params, token }) */
export function route(name, render) {
  routes.set(name, render);
}

/** Register a callback to run when the current view is left. */
export function onCleanup(fn) {
  cleanups.push(fn);
}

/** True while the view rendered with `token` is still the active one. */
export const isActive = (token) => token === renderToken;

/** The current hash as { name, args, params }: "#/album/A/B?x=1" -> album, [A, B], x=1. */
export function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, qs = ""] = raw.split("?");
  const [name = "search", ...args] = path.split("/").map(safeDecode);
  return { name: name || "search", args, params: new URLSearchParams(qs) };
}

/** Build "#/name/a/b?x=1" with encoding. */
export function href(name, args = [], params = null) {
  const path = [name, ...args.map(encodeURIComponent)].join("/");
  const qs = params && params.toString();
  return `#/${path}${qs ? `?${qs}` : ""}`;
}

/** Update the query string without re-rendering (for live search state). */
export function replaceParams(params) {
  const { name, args } = parseHash();
  history.replaceState(null, "", href(name, args, params));
}

// Detail routes light up their parent's nav item.
const NAV_PARENT = { artist: "artists", album: "artists", playlist: "playlists", "playlist-edit": "playlists", now: "home" };

/** Mark the current page in the rail, the phones' More sheet, and the "More" tab itself. */
function markNav(name) {
  const navName = NAV_PARENT[name] || name;
  document.documentElement.dataset.route = name;   // for styles that depend on the page
  document.querySelectorAll("[data-nav]").forEach((a) => {
    if (a.dataset.nav === navName) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const more = document.getElementById("nav-more");
  if (more) {
    const inSheet = !!document.querySelector("#nav-sheet [data-nav][aria-current]");
    if (inSheet) more.setAttribute("aria-current", "page");
    else more.removeAttribute("aria-current");
  }
}

/** Phones: put a zoomed-in page back to its normal size. The tab bar and the
 *  player are fixed to the screen's edges, so a page left zoomed (a pinch, a
 *  double tap, a text selection) keeps them partly off the screen. Capping the
 *  viewport's scale for a moment makes the browser zoom back out; the cap is
 *  lifted again so that pinching still works. */
function resetZoom() {
  const scale = window.visualViewport?.scale || 1;
  const meta = document.querySelector('meta[name="viewport"]');
  if (scale <= 1.01 || !meta || meta.dataset.normal) return;
  meta.dataset.normal = meta.content;
  meta.content = `${meta.dataset.normal}, maximum-scale=1`;
  setTimeout(() => { meta.content = meta.dataset.normal; delete meta.dataset.normal; }, 300);
}

/** Render the route the hash names into #view (the search view for a name
 *  that is not registered): run the cleanups of the view being left, issue a
 *  new token, mark the navigation, empty the view, scroll to the top and undo
 *  any zoom, then call the route's render function. */
async function render() {
  const view = document.getElementById("view");
  const { name, args, params } = parseHash();
  const fn = routes.get(name) || routes.get("search");

  cleanups.forEach((c) => { try { c(); } catch { /* ignore */ } });
  cleanups = [];
  const token = ++renderToken;

  markNav(name);

  view.replaceChildren();
  view.classList.remove("view-enter");
  void view.offsetWidth; // restart the entrance animation
  view.classList.add("view-enter");
  view.style.removeProperty("--ambient");
  [window, document.getElementById("view")].forEach((el) => el?.scrollTo({ top: 0 }));
  resetZoom();
  await fn(view, { args, params, token });
}

/** Start routing: render on every hash change and once now. An empty hash
 *  becomes the start page, Home ("#/home"), in both themes. */
export function start() {
  window.addEventListener("hashchange", render);
  if (!location.hash) history.replaceState(null, "", "#/home");
  render();
}

/** Render the current hash again (after a login the view must be rebuilt for the session). */
export function refresh() {
  return render();
}
