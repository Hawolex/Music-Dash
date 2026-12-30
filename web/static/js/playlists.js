// Playlists shared by every view: the cached list of playlists, the small
// "Add to playlist" menu (existing lists + a field for a new one) and the buttons
// that open it (album/artist hero, favourites, one per track row).

import { api } from "./api.js";
import { h, icon, toast } from "./dom.js";
import { num, plural } from "./format.js";

let cache = null;            // promise of the playlist list, shared until something changes
const listeners = new Set();

/** All playlists [{ id, name, ipod, tracks, items, seconds, bytes }], cached. */
export function loadPlaylists({ force = false } = {}) {
  if (force) cache = null;
  cache ||= api.get("playlists").then((r) => r.playlists).catch((err) => { cache = null; throw err; });
  return cache;
}

/** The playlists songs can be added to: mine and those shared with me, not
 *  someone else's public list (that one is to play only), and not a smart
 *  list (its rules choose its songs). */
export async function addablePlaylists() {
  return (await loadPlaylists()).filter((p) => p.can_edit !== false && !p.rules);
}

/** Forget the cached list and tell subscribers (call after any change). */
export function changed() {
  cache = null;
  listeners.forEach((fn) => { try { fn(); } catch { /* ignore */ } });
}

/** Subscribe to playlist changes; returns an unsubscribe function. */
export function onPlaylistsChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Create a playlist with this name on the server and tell subscribers;
 *  resolves to what the server returned for it. */
export async function createPlaylist(name) {
  const p = await api.post("playlists", { name });
  changed();
  return p;
}

const LAST_KEY = "md.playlists.last";

/** Append library paths to playlist `id`; resolves to { added, skipped, missing }.
 *  The list is remembered as the last one used (see lastUsed). */
export async function addPaths(id, paths) {
  const r = await api.post(`playlists/${id}/tracks`, { paths });
  localStorage.setItem(LAST_KEY, String(id));
  changed();
  return r;
}

/** The playlist songs were last added to on this browser, if it still exists. */
export async function lastUsed() {
  const id = Number(localStorage.getItem(LAST_KEY));
  if (!id) return null;
  try {
    return (await addablePlaylists()).find((p) => p.id === id) || null;
  } catch {
    return null;
  }
}

/**
 * The "new playlist" field of a menu: a name and "Create". The name starts
 * with `suggest` (an album's title, say) unless a list in `lists` already has
 * it, and is selected on focus, so typing replaces it. onName(name) gets the
 * trimmed name when it is not empty.
 */
export function newPlaylistForm(lists, suggest, onName) {
  const offer = (suggest || "").trim().slice(0, 120);
  const taken = lists.some((p) => p.name.toLowerCase() === offer.toLowerCase());
  const input = h("input.cmenu-input", { type: "text", placeholder: "New playlist name", "aria-label": "Name of the new playlist", maxlength: 120,
    value: taken ? "" : offer, onfocus: (ev) => ev.target.select() });
  return h("form.cmenu-new", { onsubmit: (ev) => {
    ev.preventDefault();
    const name = input.value.trim();
    if (name) onName(name);
    else input.focus();
  } }, icon("plus"), input, h("button.btn.btn-small.btn-primary", { type: "submit" }, "Create"));
}

// ---------------------------------------------------------------- menu

let open = null; // { el, close }

/** Close the "Add to playlist" menu when one is open. */
function closeMenu() {
  open?.close();
  open = null;
}

/** Place the menu under the anchor (or above it when there is no room), inside the viewport. */
function place(menu, anchor) {
  const r = anchor.getBoundingClientRect();
  const m = menu.getBoundingClientRect();
  const pad = 8;
  let left = Math.min(r.left, window.innerWidth - m.width - pad);
  let top = r.bottom + 6;
  if (top + m.height > window.innerHeight - pad) top = Math.max(pad, r.top - m.height - 6);
  left = Math.max(pad, left);
  Object.assign(menu.style, { left: `${left}px`, top: `${top}px` });
}

/** Add what getTracks() gives (track objects or paths) to the playlist and say
 *  in a toast how many were added or were already there. Errors end up in a
 *  toast as well; nothing is thrown. */
export async function addTracksTo(playlist, getTracks) {
  try {
    const tracks = (await getTracks()) || [];
    const paths = tracks.map((t) => (typeof t === "string" ? t : t.path)).filter(Boolean);
    if (!paths.length) { toast("No songs to add"); return; }
    const r = await addPaths(playlist.id, paths);
    toast(r.added
      ? `Added ${plural(r.added, "song")} to ${playlist.name}` + (r.skipped ? ` (${num(r.skipped)} already there)` : "")
      : `Already in ${playlist.name}`);
  } catch (err) {
    toast(err.message);
  }
}

/**
 * Open the "Add to playlist" menu next to `anchor`.
 * getTracks: () => tracks (objects with .path, or paths); may be async.
 * suggest: a name offered for a new list (see newPlaylistForm).
 */
export async function openPlaylistMenu(anchor, getTracks, { suggest = "" } = {}) {
  const wasOpenHere = open && open.anchor === anchor;
  closeMenu();
  if (wasOpenHere) return; // a second click on the same button closes it

  const list = h("div.pl-menu-list", h("p.pl-menu-note", "Loading…"));
  const menu = h("div.pl-menu", { role: "menu", "aria-label": "Add to playlist" },
    h("p.pl-menu-head", "Add to playlist"), list);
  document.body.append(menu);
  place(menu, anchor);

  const onDown = (ev) => { if (!menu.contains(ev.target) && !anchor.contains(ev.target)) closeMenu(); };
  // Escape closes the menu and hands the focus back to its button; the up and
  // down arrows move through the lists and the new-list field, wrapping round.
  // Capture phase, and Escape goes no further: the queue panel or a row
  // selection behind the menu must not react to the same key.
  const onKey = (ev) => {
    if (ev.key === "Escape") { ev.stopPropagation(); closeMenu(); anchor.focus(); return; }
    if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
    const stops = [...menu.querySelectorAll(".pl-menu-item, input")];
    if (!stops.length) return;
    const at = stops.indexOf(document.activeElement);
    const step = ev.key === "ArrowDown" ? 1 : -1;
    stops[at < 0 ? (step > 0 ? 0 : stops.length - 1) : (at + step + stops.length) % stops.length].focus();
    ev.preventDefault();
  };
  // Scrolling or resizing the page takes the button away from under the menu,
  // so the menu goes too. Not when its own long list is scrolled, and not while
  // a name is being typed in it: a phone's on-screen keyboard resizes or
  // scrolls the page.
  const typing = () => document.activeElement?.matches?.("input") && menu.contains(document.activeElement);
  const onScroll = (ev) => { if (!typing() && !menu.contains(ev.target)) closeMenu(); };
  const onResize = () => { if (!typing()) closeMenu(); };
  document.addEventListener("pointerdown", onDown, true);
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("scroll", onScroll, true);
  window.addEventListener("hashchange", closeMenu);
  window.addEventListener("resize", onResize);
  open = {
    anchor,
    close: () => {
      menu.remove();
      document.removeEventListener("pointerdown", onDown, true);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("hashchange", closeMenu);
      window.removeEventListener("resize", onResize);
    },
  };
  const mine = open;

  let lists = [];
  try {
    lists = await addablePlaylists();
  } catch (err) {
    if (open === mine) list.replaceChildren(h("p.pl-menu-note", err.message));
    return;
  }
  if (open !== mine) return;
  const pick = (p) => { closeMenu(); addTracksTo(p, getTracks); };
  // The list songs were last added to comes first, marked, so it is one click away.
  const lastId = Number(localStorage.getItem(LAST_KEY));
  const ordered = [...lists.filter((p) => p.id === lastId), ...lists.filter((p) => p.id !== lastId)];
  list.replaceChildren(
    ...ordered.map((p) => h(`button.pl-menu-item${p.id === lastId ? ".is-last" : ""}`, { type: "button", role: "menuitem", onclick: () => pick(p),
      title: p.id === lastId ? "Last used" : null },
      icon("playlist", p.id === lastId ? "fill" : "light"), h("span.pl-menu-name", p.name), h("span.pl-menu-count.num", num(p.tracks)))),
  );
  // Under the lists, always in view: a new list with these songs.
  menu.append(newPlaylistForm(lists, suggest, async (name) => {
    closeMenu();
    try {
      await addTracksTo(await createPlaylist(name), getTracks);
    } catch (err) {
      toast(err.message);
    }
  }));
  place(menu, anchor);
  menu.querySelector(".pl-menu-item, .cmenu-input")?.focus();
}

// ---------------------------------------------------------------- buttons

/**
 * Hero/toolbar button. getTracks may be async (the artist page loads all albums).
 * suggest: the name offered for a new list; small: the compact button of a list heading.
 */
export function addToPlaylistButton(getTracks, { label = "Add to playlist", suggest = "", small = false, title = null } = {}) {
  return h(`button.btn.btn-ghost${small ? ".btn-small" : ""}`, {
    type: "button", "aria-haspopup": "menu", title,
    onclick: (ev) => openPlaylistMenu(ev.currentTarget, getTracks, { suggest }),
  }, icon("playlist"), label);
}

/** Small icon button for one track row (next to the iPod "+" and the star). */
export function playlistRowButton(track) {
  return h("button.pl-row-btn", {
    type: "button", "aria-haspopup": "menu",
    title: "Add to a playlist",
    "aria-label": `Add ${track.title || "song"} to a playlist`,
    onclick: (ev) => { ev.stopPropagation(); openPlaylistMenu(ev.currentTarget, () => [track]); },
  }, icon("list-plus"));
}
