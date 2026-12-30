// Right-click (or long-press, or the Menu key) on songs, albums and artists:
// one menu with everything that can be done with them. Play now / next /
// later, add to a playlist (with a new playlist typed right there), add to
// the iPod, favourite, go to the artist or album.
//
// Views attach it with attachMenu(element, () => items) and build the items
// with trackItems() / albumItems() / artistItems().

import { h, icon, toast } from "./dom.js";
import { plural, safeDecode } from "./format.js";
import { albumRef, isStarred, setStar } from "./favorites.js";
import { rateItems } from "./ratings.js";
import { queueForIpod } from "./ipod/button.js";
import { addablePlaylists, addTracksTo, createPlaylist, lastUsed, newPlaylistForm } from "./playlists.js";
import { albumHref, artistHref, enqueue, genreHref, playNext, playQueue } from "./player.js";

const LONG_PRESS_MS = 500;
const LONG_PRESS_SLACK = 10;         // px a finger may drift during a long-press
const PAD = 8;                       // free space kept between a menu and the window edge
const PANEL_WIDTH = 230;             // the least a submenu panel takes (min-width of .cmenu)
let open = null;   // { el, close }

/** Close the menu that is open, if any (there is never more than one). */
export function closeContextMenu() {
  open?.close();
  open = null;
}

/** Place the menu at a point, kept inside the viewport of its own window. */
function place(menu, x, y) {
  const win = menu.ownerDocument.defaultView;
  const m = menu.getBoundingClientRect();
  const left = Math.max(PAD, Math.min(x, win.innerWidth - m.width - PAD));
  const top = Math.max(PAD, Math.min(y, win.innerHeight - m.height - PAD));
  Object.assign(menu.style, { left: `${left}px`, top: `${top}px` });
}

/**
 * Keep an open submenu panel on screen. Beside its item when there is room
 * (to the left when the right side is full); otherwise the whole menu becomes
 * "stacked": panels open in place under their item (phones, narrow windows)
 * and the menu is moved up when it grew past the bottom of the window.
 */
function fitPanel(panel) {
  const menu = panel.closest(".cmenu:not(.cmenu-panel)");
  const r = panel.getBoundingClientRect();
  if (!menu || !r.width) return;                      // closed again, or not shown
  const win = menu.ownerDocument.defaultView;
  if (!menu.classList.contains("is-stacked") && r.right > win.innerWidth - PAD) {
    const item = panel.parentElement.getBoundingClientRect();
    if (item.left - r.width >= PAD) panel.classList.add("is-left");
    else menu.classList.add("is-stacked");
  }
  if (menu.classList.contains("is-stacked")) {
    panel.style.top = "";
    const m = menu.getBoundingClientRect();
    place(menu, m.left, m.top);
    panel.scrollIntoView({ block: "nearest" });
  } else if (r.bottom > win.innerHeight - PAD) {
    panel.style.top = `${Math.max(PAD - r.top, win.innerHeight - PAD - r.bottom)}px`;
  }
}

/**
 * Open a menu at (x, y). items: [{ label, icon?, note?, onclick?, submenu?, danger?, sep? }],
 * where submenu is () => Promise<items> | items (opened on hover/click), and
 * `custom` is an element rendered as-is (the inline "new playlist" form).
 */
export function openContextMenu(x, y, items, { title = null, doc = document } = {}) {
  // `doc` is another document when the menu belongs to the pop-out player window.
  closeContextMenu();
  const win = doc.defaultView;
  const menu = h("div.cmenu", { role: "menu" }, title ? h("div.cmenu-title.ellipsis", title) : null);
  renderItems(menu, items);
  doc.body.append(menu);
  // No room for a panel beside the menu (phone, narrow window), or a menu
  // taller than the window (a phone on its side): open the panels in place, in
  // a menu that keeps its width when a panel opens and scrolls when too tall.
  const { width, height } = menu.getBoundingClientRect();
  if (win.innerWidth < width + PANEL_WIDTH + 2 * PAD || height > win.innerHeight - 2 * PAD) {
    menu.classList.add("is-stacked");
    menu.style.width = `${width}px`;
  }
  place(menu, x, y);

  const onDown = (ev) => { if (!menu.contains(ev.target)) closeContextMenu(); };
  // Escape closes the menu; the up and down arrows move the focus through its
  // enabled items and inputs, wrapping around at the ends. The listener runs in
  // the capture phase and keeps Escape to itself, so the page behind (queue
  // panel, row selection) does not also react to it.
  const onKey = (ev) => {
    if (ev.key === "Escape") { ev.stopPropagation(); closeContextMenu(); return; }
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      const focusables = [...menu.querySelectorAll(".cmenu-item:not([disabled]), .cmenu input")];
      const i = focusables.indexOf(doc.activeElement);   // the menu's own document (pop-out player)
      const next = focusables[(i + (ev.key === "ArrowDown" ? 1 : -1) + focusables.length) % focusables.length];
      next?.focus();
      ev.preventDefault();
    }
  };
  // Listen from the next tick on, so the press that opened the menu does not close it.
  const listen = setTimeout(() => {
    doc.addEventListener("pointerdown", onDown, true);
    doc.addEventListener("keydown", onKey, true);
  }, 0);
  // Scrolling or resizing the page closes the menu; scrolling inside a long
  // submenu does not, and neither does anything while a name is being typed in
  // the menu: a phone's on-screen keyboard resizes or scrolls the page.
  const typing = () => doc.activeElement?.matches?.("input") && menu.contains(doc.activeElement);
  const onScroll = (ev) => { if (!typing() && !(ev.target instanceof Node && menu.contains(ev.target))) closeContextMenu(); };
  const onResize = () => { if (!typing()) closeContextMenu(); };
  win.addEventListener("hashchange", closeContextMenu);
  win.addEventListener("resize", onResize);
  win.addEventListener("scroll", onScroll, true);
  open = {
    close: () => {
      clearTimeout(listen);   // closed before the listeners were added: they must not be added afterwards
      menu.remove();
      doc.removeEventListener("pointerdown", onDown, true);
      doc.removeEventListener("keydown", onKey, true);
      win.removeEventListener("hashchange", closeContextMenu);
      win.removeEventListener("resize", onResize);
      win.removeEventListener("scroll", onScroll, true);
    },
  };
  menu.querySelector(".cmenu-item")?.focus();
  return menu;
}

/**
 * Append the items to `container` (the menu, or a submenu panel): separators,
 * custom elements and one button per item; null entries are skipped. A plain
 * item closes the menu and runs its onclick, and an error from it is shown as
 * a toast. An item with a submenu opens its panel on hover, click or focus;
 * a click (a tap on a touch screen) keeps it open until it is clicked again
 * or another submenu is opened.
 */
function renderItems(container, items) {
  for (const it of items) {
    if (!it) continue;
    if (it.sep) { container.append(h("div.cmenu-sep", { role: "separator" })); continue; }
    if (it.custom) { container.append(it.custom); continue; }
    const btn = h("button.cmenu-item", {
      type: "button", role: "menuitem", disabled: it.disabled || null,
      "aria-haspopup": it.submenu ? "menu" : null,
    }, it.icon ? icon(it.icon, it.iconWeight || "light") : h("span.cmenu-gap"),
    h("span.cmenu-label", it.label), it.note ? h("span.cmenu-note", it.note) : null,
    it.submenu ? icon("caret-right") : null);
    if (it.danger) btn.classList.add("is-danger");
    if (it.submenu) {
      const wrap = h("div.cmenu-sub", btn);
      let panel = null;
      // Build this item's submenu panel, once: "Loading…" until submenu() has
      // answered, then its items, or the error message when it failed.
      const show = async () => {
        if (panel) return;
        panel = h("div.cmenu.cmenu-panel", { role: "menu" }, h("div.cmenu-note", "Loading…"));
        wrap.append(panel);
        try {
          const sub = await it.submenu();
          panel.replaceChildren();
          renderItems(panel, sub);
        } catch (err) {
          panel.replaceChildren(h("div.cmenu-note", err.message));
        }
        fitPanel(panel);
      };
      // Hold a submenu open, or let go of it.
      const hold = (sub, on) => {
        sub.classList.toggle("is-open", on);
        sub.firstElementChild.setAttribute("aria-expanded", String(on));
      };
      // Only one submenu of a menu is held open at a time.
      const closeOthers = () => {
        for (const other of container.querySelectorAll(":scope > .cmenu-sub.is-open")) {
          if (other !== wrap) hold(other, false);
        }
      };
      // A click holds the panel open (touch screens have no hover, and a tap
      // does not focus a button in Safari); a second click lets go of it.
      btn.addEventListener("click", () => {
        const on = !wrap.classList.contains("is-open");
        closeOthers();
        hold(wrap, on);
        if (!on) btn.blur();
        else if (panel) fitPanel(panel);
        show();
      });
      // The pointer on another item takes over from a held panel. Not in a
      // stacked menu: closing a panel there moves the items, and a tap (which
      // also counts as a pointer entering) would then land on the wrong one.
      btn.addEventListener("mouseenter", () => {
        if (!wrap.closest(".is-stacked")) closeOthers();
        show();
      });
      btn.addEventListener("focus", show);
      container.append(wrap);
    } else {
      btn.addEventListener("click", async () => {
        closeContextMenu();
        try {
          await it.onclick?.();
        } catch (err) {
          toast(err.message);
        }
      });
      container.append(btn);
    }
  }
}

/**
 * Swallow the click some browsers send when the finger of a long-press lifts.
 * The menu has just opened under that finger, so the click would pick whatever
 * item lies there (or select the row). Stops listening shortly after the lift.
 */
function swallowReleaseClick(doc) {
  const stop = (ev) => { ev.preventDefault(); ev.stopPropagation(); };
  // The finger is up: the click, if one comes, follows at once.
  const lifted = () => {
    doc.removeEventListener("pointerup", lifted, true);
    doc.removeEventListener("pointercancel", lifted, true);
    setTimeout(() => doc.removeEventListener("click", stop, true), 350);
  };
  doc.addEventListener("click", stop, { capture: true, once: true });
  doc.addEventListener("pointerup", lifted, true);
  doc.addEventListener("pointercancel", lifted, true);
}

/**
 * Attach the menu to an element: right-click, long-press (touch) and the
 * keyboard Menu key / Shift+F10 open it. getItems() returns the items (may be async).
 * Where menus nest (a genre link inside an album header), the innermost one opens.
 */
export function attachMenu(el, getItems, { title, doc } = {}) {
  // Ask for the items and open the menu at (x, y); nothing opens when there are none.
  const openAt = async (x, y) => {
    const items = await getItems();
    if (items?.length) openContextMenu(x, y, items, { title: typeof title === "function" ? title() : title, doc: doc || el.ownerDocument });
  };
  // Long-press on touch screens: the finger may drift a little, and its lift
  // is not a click. Android also sends "contextmenu" for the same press; that
  // one is ignored when the long-press has just opened the menu.
  let timer = null;
  let start = null;
  let pressedAt = 0;
  const cancel = () => { if (timer) { clearTimeout(timer); timer = null; } };
  // True when the event belongs to an element inside `el` that has a menu of its own.
  const inner = (ev) => ev.target.closest?.(".has-menu") !== el;
  el.classList.add("has-menu");
  el.addEventListener("contextmenu", (ev) => {
    if (inner(ev) || ev.target.closest("input, textarea")) return;
    ev.preventDefault();
    cancel();
    if (Date.now() - pressedAt < 1000) return;
    openAt(ev.clientX, ev.clientY);
  });
  el.addEventListener("pointerdown", (ev) => {
    if (ev.pointerType !== "touch" || inner(ev)) return;
    cancel();
    start = { x: ev.clientX, y: ev.clientY };
    timer = setTimeout(() => {
      timer = null;
      pressedAt = Date.now();
      swallowReleaseClick(el.ownerDocument);
      openAt(start.x, start.y);
    }, LONG_PRESS_MS);
  });
  el.addEventListener("pointerup", cancel);
  el.addEventListener("pointercancel", cancel);
  el.addEventListener("pointermove", (ev) => {
    if (!timer || ev.pointerType !== "touch") return;
    if (Math.hypot(ev.clientX - start.x, ev.clientY - start.y) > LONG_PRESS_SLACK) cancel();
  });
  el.addEventListener("keydown", (ev) => {
    if (inner(ev)) return;
    if (ev.key === "ContextMenu" || (ev.shiftKey && ev.key === "F10")) {
      ev.preventDefault();
      const r = el.getBoundingClientRect();
      openAt(r.left + 24, r.top + r.height / 2);
    }
  });
  return el;
}

// ---------------------------------------------------------------- item sets

/**
 * The two playlist items of a menu: "Add to <last used>" (when there is one) and
 * the submenu. `suggest` is a name offered for a new list (an album's title, say).
 */
export async function playlistItems(getTracks, suggest = "") {
  const last = await lastUsed();
  return [
    last ? { label: `Add to ${last.name}`, icon: "playlist", iconWeight: "fill", note: "last used", onclick: () => addTracksTo(last, getTracks) } : null,
    { label: last ? "Add to another playlist" : "Add to playlist", icon: "playlist", submenu: playlistSubmenu(getTracks, suggest) },
  ];
}

/**
 * "Add to playlist" submenu: every list, plus a field to make a new one with
 * these songs (playlists.js newPlaylistForm; `suggest` is the name it offers).
 */
export function playlistSubmenu(getTracks, suggest = "") {
  return async () => {
    const lists = await addablePlaylists();
    const addTo = (p) => addTracksTo(p, getTracks);
    const form = newPlaylistForm(lists, suggest, async (name) => {
      closeContextMenu();
      try {
        await addTo(await createPlaylist(name));
      } catch (err) {
        toast(err.message);
      }
    });
    return [
      ...lists.map((p) => ({ label: p.name, icon: "playlist", note: String(p.tracks), onclick: () => addTo(p) })),
      lists.length ? { sep: true } : null,
      { custom: form },
    ];
  };
}

/** Is the page already showing this hash (ignoring query parameters)? */
const onPage = (hash) => safeDecode(location.hash.split("?")[0]) === safeDecode(hash);

/**
 * Items for one or more songs. tracks: the list the song sits in; i: its index
 * (so "Play now" continues with the rest of the list); selected: other songs
 * chosen with it (a multi-selection), in which case the actions take them all.
 */
export async function trackItems(tracks, i, { selected = null } = {}) {
  const t = tracks[i];
  const many = selected && selected.length > 1 ? selected : null;
  const chosen = many || [t];
  const get = () => chosen;
  const n = chosen.length;
  const label = (one, more) => (many ? more.replace("%n", String(n)) : one);
  const single = !many;
  return [
    { label: label("Play now", "Play these %n"), icon: "play", iconWeight: "fill",
      onclick: () => (many ? playQueue(chosen) : playQueue(tracks, i)) },
    { label: "Play next", icon: "skip-forward", onclick: () => { playNext(chosen); toast(`${plural(n, "song")} up next`); } },
    { label: "Play later", icon: "list-plus", note: "end of the play queue", onclick: () => { enqueue(chosen); toast(`${plural(n, "song")} added to the play queue`); } },
    { sep: true },
    ...await playlistItems(get),
    await ipodItem(get),
    single ? { label: isStarred("track", t.path) ? "Remove from favourites" : "Add to favourites",
      icon: "star", iconWeight: isStarred("track", t.path) ? "fill" : "light",
      onclick: () => setStar("track", t.path, !isStarred("track", t.path)) } : null,
    { label: label("Rate", "Rate these %n"), icon: "star-half", submenu: async () => rateItems(() => chosen.map((x) => x.path)) },
    { sep: true },
    single && t.folder_artist ? { label: "Go to artist", icon: "microphone-stage", note: t.artist || t.folder_artist, onclick: () => { location.hash = artistHref(t.folder_artist); } } : null,
    single && t.album_dir && t.album_dir !== "Mix" ? { label: "Go to album", icon: "vinyl-record", note: t.album || t.album_dir, onclick: () => { location.hash = albumHref(t); } } : null,
    single && navigator.clipboard ? { label: "Copy file path", icon: "copy", onclick: () => navigator.clipboard.writeText(t.path).then(() => toast("Path copied")) } : null,
  ];
}

/** "Add to iPod": a plain item with one iPod; with several a submenu with the
 *  active iPod first, then "any iPod" and the others. */
export async function ipodItem(getTracks) {
  const targets = await queueForIpod.targets();
  if (targets.length < 2) {
    return { label: "Add to iPod", icon: "device-mobile-speaker", onclick: async () => queueForIpod.add(await getTracks(), targets[0]) };
  }
  return { label: "Add to iPod", icon: "device-mobile-speaker", submenu: async () => targets.map((d) => ({
    label: d.label, icon: "device-mobile-speaker", note: d.note, onclick: async () => queueForIpod.addPicked(await getTracks(), d, targets) })) };
}

/** Items for an album: artist (folder) + dir; getTracks loads its songs when needed. */
export async function albumItems({ artist, dir, title }, getTracks) {
  const ref = albumRef(artist, dir);
  return [
    { label: "Play album", icon: "play", iconWeight: "fill", onclick: async () => playQueue(await getTracks()) },
    { label: "Play next", icon: "skip-forward", onclick: async () => { const l = await getTracks(); playNext(l); toast(`${plural(l.length, "song")} up next`); } },
    { label: "Play later", icon: "list-plus", onclick: async () => { const l = await getTracks(); enqueue(l); toast(`${plural(l.length, "song")} added to the play queue`); } },
    { sep: true },
    ...await playlistItems(getTracks, title || dir),
    await ipodItem(getTracks),
    { label: isStarred("album", ref) ? "Remove from favourites" : "Add to favourites", icon: "star",
      iconWeight: isStarred("album", ref) ? "fill" : "light", onclick: () => setStar("album", ref, !isStarred("album", ref)) },
    { sep: true },
    { label: "Go to artist", icon: "microphone-stage", note: artist, onclick: () => { location.hash = artistHref(artist); } },
    onPage(`#/album/${encodeURIComponent(artist)}/${encodeURIComponent(dir)}`) ? null
      : { label: "Open album", icon: "vinyl-record", note: title || dir, onclick: () => { location.hash = `#/album/${encodeURIComponent(artist)}/${encodeURIComponent(dir)}`; } },
  ];
}

/**
 * Items for a genre. getTracks draws a random mix of it (tiles.js genreMix), a
 * new one each time, so "Add to playlist" makes a list of that mix.
 */
export async function genreItems(genre, getTracks) {
  return [
    { label: "Play a mix", icon: "shuffle", note: genre, onclick: async () => playQueue(await getTracks()) },
    { label: "Play later", icon: "list-plus", onclick: async () => { const l = await getTracks(); enqueue(l); toast(`${plural(l.length, "song")} added to the play queue`); } },
    { sep: true },
    ...await playlistItems(getTracks, `${genre} mix`),
    await ipodItem(getTracks),
    { sep: true },
    { label: "Show all songs", icon: "magnifying-glass", note: genre, onclick: () => { location.hash = genreHref(genre); } },
  ];
}

/** Items for an artist; getTracks loads everything by them when needed. */
export async function artistItems(name, getTracks) {
  return [
    { label: "Play everything", icon: "play", iconWeight: "fill", onclick: async () => playQueue(await getTracks()) },
    { label: "Play later", icon: "list-plus", onclick: async () => { const l = await getTracks(); enqueue(l); toast(`${plural(l.length, "song")} added to the play queue`); } },
    { sep: true },
    ...await playlistItems(getTracks, name),
    await ipodItem(getTracks),
    { label: isStarred("artist", name) ? "Remove from favourites" : "Add to favourites", icon: "star",
      iconWeight: isStarred("artist", name) ? "fill" : "light", onclick: () => setStar("artist", name, !isStarred("artist", name)) },
    onPage(artistHref(name)) ? null : { sep: true },
    onPage(artistHref(name)) ? null : { label: "Open artist", icon: "microphone-stage", note: name, onclick: () => { location.hash = artistHref(name); } },
  ];
}
