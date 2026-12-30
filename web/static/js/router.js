// Hash router: "#/name/arg1/arg2?query". Each route renders into #view and
// may register cleanup callbacks that run before the next view mounts.

import { setReturnVisit } from "./api.js";
import { safeDecode } from "./format.js";

const routes = new Map();
let cleanups = [];
let renderToken = 0;

// Back/Forward return to where the page was. Every history entry gets an id in
// its state; leaving a page notes its scroll position under that id. Coming
// back to an id with a noted position is a return visit: the page renders from
// the kept answers (api.js) and scrolls back. The browser's own restoring is
// off, because the page is rebuilt after the browser would have scrolled.
const scrolls = new Map();   // entry id -> { win, view }
let shownId = null;          // the id of the entry on screen
let returnTimer = 0;
if ("scrollRestoration" in history) history.scrollRestoration = "manual";

// The scroll position, kept up to date while the user scrolls: by the time the
// hash changes, the browser has already jumped to the top, so it is read from
// here. That jump is not noted: the hash is no longer the shown page's.
let lastScroll = { win: 0, view: 0 };
let shownHash = "";
window.addEventListener("scroll", () => {
  if (location.hash !== shownHash) return;
  lastScroll = { win: window.scrollY, view: document.getElementById("view")?.scrollTop || 0 };
}, { passive: true, capture: true });

/** Register a view: render(container, { args, params, token }) */
export function route(name, render) {
  routes.set(name, render);
}

/** Register a view whose module is loaded the first time it is opened: `load()`
 *  imports the module, whose own route() call then takes this stand-in's place.
 *  Keeps rarely used views (admin pages, iPod, statistics) out of the first load. */
export function lazyRoute(name, load) {
  /** Load the module, then render with the view it registered. */
  const standIn = async (container, ctx) => {
    await load();
    const render = routes.get(name);
    if (render !== standIn) return render(container, ctx);
  };
  routes.set(name, standIn);
}

// View name -> [allowed(), view shown instead]: see restrictRoutes().
const restricted = new Map();

/** While allowed() is false, open the view `instead` in place of each of
 *  `names` (an admin page opened by its address by someone else). The page's
 *  own module is then not even loaded. */
export function restrictRoutes(names, allowed, instead) {
  for (const name of names) restricted.set(name, [allowed, instead]);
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
  history.replaceState(history.state, "", href(name, args, params));
  shownHash = location.hash;
}

/** This history entry's id, given one first when it has none (a new entry). */
function entryId() {
  if (history.state?.md) return history.state.md;
  const id = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
  history.replaceState({ ...(history.state || {}), md: id }, "");
  return id;
}

/** Scroll the page back to `pos` once it is tall enough: the view fills in after
 *  its data arrives, so try each frame for up to 2 s. Stops at once when the
 *  user scrolls, touches or types, or when another page is opened. */
function restoreScroll(pos, token) {
  const view = document.getElementById("view");
  const useView = pos.view > 0;
  const el = useView ? view : document.scrollingElement;
  const target = useView ? pos.view : pos.win;
  const until = performance.now() + 2000;
  let stopped = false;
  const stop = () => { stopped = true; };
  const events = ["wheel", "touchstart", "keydown", "pointerdown"];
  events.forEach((e) => window.addEventListener(e, stop, { passive: true, once: true }));
  const done = () => events.forEach((e) => window.removeEventListener(e, stop));
  // One try per frame: scroll once the page is tall enough or time is up.
  const step = () => {
    if (stopped || token !== renderToken) return done();
    const room = el.scrollHeight - el.clientHeight;
    if (room >= target - 2 || performance.now() > until) {
      el.scrollTop = Math.min(target, room);
      return done();
    }
    requestAnimationFrame(step);
  };
  step();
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

/** Render the route the hash names into #view (the "not-found" view for a
 *  name that is not registered): run the cleanups of the view being left, issue a
 *  new token, mark the navigation, empty the view, scroll to the top and undo
 *  any zoom, then call the route's render function. */
async function render() {
  const view = document.getElementById("view");
  const { name, args, params } = parseHash();
  const rule = restricted.get(name);
  const shown = rule && !rule[0]() ? rule[1] : name;
  const fn = routes.get(shown) || routes.get("not-found") || routes.get("search");

  // Note where the page being left was scrolled, then see whether this is a return.
  if (shownId) scrolls.set(shownId, lastScroll);
  if (scrolls.size > 100) scrolls.delete(scrolls.keys().next().value);
  const id = entryId();
  const saved = id !== shownId ? scrolls.get(id) : undefined;
  shownId = id;
  shownHash = location.hash;

  cleanups.forEach((c) => { try { c(); } catch { /* ignore */ } });
  cleanups = [];
  const token = ++renderToken;

  markNav(name);

  view.replaceChildren();
  view.classList.remove("view-enter");
  if (!saved) {
    void view.offsetWidth; // restart the entrance animation (not on a return: it should look as it was left)
    view.classList.add("view-enter");
  }
  view.style.removeProperty("--ambient");
  [window, view].forEach((el) => el?.scrollTo({ top: 0 }));
  lastScroll = { win: 0, view: 0 };
  resetZoom();
  clearTimeout(returnTimer);
  setReturnVisit(!!saved);
  if (saved) returnTimer = setTimeout(() => setReturnVisit(false), 1500);
  await fn(view, { args, params, token });
  if (saved) restoreScroll(saved, token);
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
