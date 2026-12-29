// Entry point: registers the views, wires the theme toggle, then waits for the
// session gate (auth.js). Once logged in, the rail figures, the indexer status,
// the iPod badge and the router start; a later re-login just refreshes them.

import { api } from "./api.js";
import { openContextMenu } from "./contextmenu.js";
import { currentUser, gate, onUserChange } from "./auth.js";
import { h, mount } from "./dom.js";
import { bytes, duration, num } from "./format.js";
import "./player.js";
import { bindPopOut } from "./miniplayer.js";
import { bindModeButtons } from "./playermodes.js";
import { watchIndexer } from "./syncstatus.js";
import "./ipod/autosync.js";
import { bindBadge, load as loadQueue } from "./ipod/queue.js";
import { bindNavSheet } from "./navsheet.js";
import { bindQueueMemory } from "./queuememory.js";
import { bindQueuePanel } from "./queuepanel.js";
import { wireNowPlayingRating, wireNowPlayingStar } from "./playerstar.js";
import { wireNowPlayingMenu } from "./playermenu.js";
import { refresh, start } from "./router.js";
import { bindTopbar } from "./topbar.js";
import { bindUserChip } from "./userchip.js";
import "./views/album.js";
import "./views/artist.js";
import "./views/coverflow.js";
import "./views/artists.js";
import "./views/dupes.js";
import "./views/favorites.js";
import "./views/home.js";
import "./views/import.js";
import "./views/nowplaying.js";
import "./views/ipod.js";
import "./views/podcasts.js";
import "./views/playlists.js";
import "./views/profile.js";
import "./views/search.js";
import "./views/playlistedit.js";
import "./views/sort.js";
import "./views/sql.js";
import "./views/stats.js";

// ---------------------------------------------------------------- theme
const THEME_KEY = "crate.theme";
const root = document.documentElement;
const saved = localStorage.getItem(THEME_KEY);
if (saved) root.dataset.theme = saved;

// The looks to choose from: "Original" in its dark and light rooms, and "Future".
const THEMES = [
  { id: "dark", label: "Original, dark" },
  { id: "light", label: "Original, light" },
  { id: "future", label: "Future" },
];
/** The theme in use: the saved choice, or Original after the system's dark/light setting. */
const currentTheme = () => root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
/** Switch to theme `id` and remember it in this browser. */
function setTheme(id) {
  root.dataset.theme = id;
  localStorage.setItem(THEME_KEY, id);
}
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

// ---------------------------------------------------------------- rail figures
/** Fetch the library totals (tracks, artists, bytes on disk, playing time) and
 *  show them in the rail. A failed request leaves the figures as they were. */
function loadFigures() {
  api.get("summary").then((s) => {
    mount(document.getElementById("rail-figures"),
      h("dt", num(s.tracks)), h("dd", "tracks"),
      h("dt", num(s.artists)), h("dd", "artists"),
      h("dt", bytes(s.bytes)), h("dd", "on disk"),
      h("dt", duration(s.seconds).replace(" hours", " h")), h("dd", "of music"),
    );
  }).catch(() => {});
}

/** Navigation entries marked data-admin-only (the SQL console) show for admins only. */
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
