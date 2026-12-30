// Entry point: registers the views, wires the theme toggle, then waits for the
// session gate (auth.js). Once logged in, the rail figures, the indexer status,
// the iPod badge and the router start; a later re-login just refreshes them.

import { api } from "./api.js";
import { openContextMenu } from "./contextmenu.js";
import { currentUser, gate, onUserChange } from "./auth.js";
import { emptyState, h, icon, mount } from "./dom.js";
import { bytes, duration, num } from "./format.js";
import { THEMES, applySavedTheme, currentTheme, setTheme } from "./theme.js";
import { startTour } from "./tour.js";
import "./player.js";
import { bindPopOut } from "./miniplayer.js";
import { bindModeButtons } from "./playermodes.js";
import { watchIndexer } from "./syncstatus.js";
import "./ipod/autosync.js";
import { bindBadge, load as loadQueue } from "./ipod/queue.js";
import { bindNavSheet } from "./navsheet.js";
import "./prefetch.js";
import "./shortcuts.js";
import { bindQueueMemory } from "./queuememory.js";
import { bindSleepButtons } from "./sleeptimer.js";
import { bindQueuePanel } from "./queuepanel.js";
import { wireNowPlayingRating, wireNowPlayingStar } from "./playerstar.js";
import { wireNowPlayingMenu } from "./playermenu.js";
import { lazyRoute, refresh, restrictRoutes, route, start } from "./router.js";
import { bindTopbar } from "./topbar.js";
import { bindUserChip } from "./userchip.js";
import "./views/album.js";
import "./views/artist.js";
import "./views/coverflow.js";
import "./views/artists.js";
import "./views/favorites.js";
import "./views/home.js";
import "./views/nowplaying.js";
import "./views/podcasts.js";
import "./views/playlists.js";
import "./views/search.js";

// Opened now and then: loaded on the first visit instead of with the page.
lazyRoute("duplicates", () => import("./views/dupes.js"));
lazyRoute("import", () => import("./views/import.js"));
lazyRoute("ipod", () => import("./views/ipod.js"));
lazyRoute("profile", () => import("./views/profile.js"));
lazyRoute("playlist-edit", () => import("./views/playlistedit.js"));
lazyRoute("sort", () => import("./views/sort.js"));
lazyRoute("server", () => import("./views/server.js"));
lazyRoute("sql", () => import("./views/sql.js"));
lazyRoute("stats", () => import("./views/stats.js"));

// An address no view has (an old or mistyped link): say so, with a way back.
route("not-found", (view) => mount(view, emptyState("compass", "Page not found",
  "This address does not lead to a page in Music Dash.",
  h("a.btn.btn-ghost.btn-small", { href: "#/home" }, "Go to Home"))));

// The admin pages, opened by someone else by their address (the menus do not
// show them): say so instead of loading the page. The server refuses them anyway.
route("admin-only", (view) => mount(view, emptyState("lock", "For admins only",
  "This page is for the people who run this Music Dash.",
  h("a.btn.btn-ghost.btn-small", { href: "#/home" }, "Go to Home"))));
restrictRoutes(["duplicates", "import", "sort", "sql"], () => !!currentUser()?.is_admin, "admin-only");

// ---------------------------------------------------------------- theme
const root = document.documentElement;
applySavedTheme();
/** Open the theme menu at the button that was clicked, the theme in use ticked.
 *  Two buttons share it: the icon in the rail foot (desktop) and the "Theme"
 *  row in the phones' More sheet. */
function themeMenu(ev) {
  const r = ev.currentTarget.getBoundingClientRect();
  const now = currentTheme();
  openContextMenu(r.left, r.top - 8, THEMES.map((t) => (
    { label: t.label, icon: t.id === now ? "check" : "circle", onclick: () => setTheme(t.id) })), { title: "Theme" });
}
document.querySelectorAll(".theme-toggle").forEach((b) => b.addEventListener("click", themeMenu));

// A cover that is not there (404) is hidden on every page, so the sleeve behind
// it shows instead of the browser's broken-image sign. Image errors do not
// bubble, hence the capture phase; a later load (Find covers) shows it again.
const isCover = (el) => el.tagName === "IMG" && /\/cover\b/.test(el.src);
document.addEventListener("error", (ev) => { if (isCover(ev.target)) ev.target.classList.add("img-missing"); }, true);
document.addEventListener("load", (ev) => { if (isCover(ev.target)) ev.target.classList.remove("img-missing"); }, true);

// "/" from any page opens Search with the field focused (on Search itself the
// view's own handler focuses the field). Not while typing in a field.
document.addEventListener("keydown", (e) => {
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || root.dataset.route === "search") return;
  if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  e.preventDefault();
  location.hash = "#/search";
});

// ---------------------------------------------------------------- rail figures
/** Release notes of every version, on the project's site. */
const NOTES_URL = "https://musicdash.app/notes.html";
/** Fetch the library totals (tracks, artists, bytes on disk, playing time) and
 *  show them in the rail, with the release that runs under them (a link to its
 *  release notes on musicdash.app, and "Update available" when git.skui.io has a
 *  newer one). A failed request leaves them as they were. */
function loadFigures() {
  api.get("summary").then((s) => {
    const line = document.getElementById("rail-version");
    if (s.version) {
      const tag = `v.${s.version}`;
      mount(line, h("span", "Music Dash ",
        h("a.rail-ver", { href: `${NOTES_URL}#r-${s.version.replace(/\./g, "-")}`, target: "_blank", rel: "noopener",
          title: `What's new in ${tag}` }, tag)));
      line.hidden = false;
      api.get("update").then((u) => {
        if (u.newer) line.append(h("a.rail-update", { href: u.url, target: "_blank", rel: "noopener",
          title: `${u.latest} is out: how to update` }, icon("arrow-circle-up"), "Update available"));
      }).catch(() => {});
    }
    mount(document.getElementById("rail-figures"),
      h("dt", num(s.tracks)), h("dd", "tracks"),
      h("dt", num(s.artists)), h("dd", "artists"),
      h("dt", bytes(s.bytes)), h("dd", "on disk"),
      h("dt", duration(s.seconds).replace(" hours", " h")), h("dd", "of music"),
    );
  }).catch(() => {});
}

/** Navigation entries marked data-admin-only (the Manage group and its pages in the More sheet) show for admins only. */
function paintAdminNav() {
  const admin = !!currentUser()?.is_admin;
  for (const el of document.querySelectorAll("[data-admin-only]")) el.hidden = !admin;
}

// ---------------------------------------------------------------- boot
/** Everything that needs a session: runs once, after the first successful login. */
function startApp() {
  loadFigures();
  paintAdminNav();
  onUserChange(paintAdminNav);
  // Indexer state above the figures; refresh the figures whenever the library changed.
  // The same line sits in the phones' "More" sheet, where the rail foot is hidden.
  watchIndexer([document.getElementById("sync-status"), document.getElementById("sync-status-sheet")], loadFigures);
  // Pop-out mini player (Chrome/Edge): the button shows only where the browser supports it.
  bindPopOut(document.getElementById("btn-pip"));
  // Shuffle and repeat in the player bar (shown by the Future theme).
  bindModeButtons(document.getElementById("btn-shuffle"), document.getElementById("btn-repeat"));
  // The play queue: a button in the player bar opens a panel on the right.
  bindQueuePanel(document.getElementById("btn-queue"), document.getElementById("queue-count"));
  bindSleepButtons(document.getElementById("btn-sleep"), document.getElementById("btn-speed"));
  // Star of the playing track: one button on desktop (right side), one on phones (by the title).
  wireNowPlayingStar(document.getElementById("btn-star"));
  wireNowPlayingStar(document.getElementById("btn-star-sm"));
  // Rating of the playing track: five stars beside the star (desktop).
  wireNowPlayingRating(document.getElementById("player-rating"));
  wireNowPlayingMenu(document.querySelector(".player-track"));
  // Songs waiting for the iPod: on the rail's iPod item, and on phones on the
  // More tab and the sheet's iPod row (the rail item is hidden there).
  for (const id of ["ipod-badge", "ipod-badge-more", "ipod-badge-sheet"]) bindBadge(document.getElementById(id));
  loadQueue().catch(() => {});   // the server-side iPod queue; the badges follow it
  // The play queue is remembered in this browser, per user, and put back paused.
  bindQueueMemory(currentUser().id).catch((err) => console.warn("Play queue not restored:", err));
  start();
  // First visit of this user: the tour, once the start page has been drawn.
  if (currentUser().tour_pending) {
    if (location.hash && location.hash !== "#/home") location.hash = "#/home";
    setTimeout(startTour, 1500);
  }
}

// The account row exists three times: in the rail foot (desktop), in the top
// bar (Future theme) and in the More sheet (phones).
bindUserChip(document.getElementById("user-chip"));
bindUserChip(document.getElementById("user-chip-top"));
bindTopbar(document.getElementById("topbar-search"), document.getElementById("topbar-q"));
// Future theme: the cover in the player bar opens the "Now playing" page.
document.getElementById("player-cover").addEventListener("click", () => {
  if (root.dataset.theme === "future") location.hash = "#/now";
});
bindUserChip(document.getElementById("user-chip-sheet"), { variant: "sheet" });
bindNavSheet(document.getElementById("nav-sheet"), document.getElementById("nav-more"));

gate({
  onReady: startApp,
  // The session came back (same person): the view was built without it, so rebuild.
  onRelogin: () => { loadFigures(); paintAdminNav(); loadQueue({ fresh: true }).catch(() => {}); refresh(); },
});
