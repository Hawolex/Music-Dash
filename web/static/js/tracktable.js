// Track list used by search, artist singles, albums, favourites and playlists.
// Rows are plain table rows; the leading cell is a play button that shows
// the cover (or track number) and turns into an equaliser for the current track.

import { coverUrl, h, icon, toast } from "./dom.js";
import { attachMenu, openContextMenu, trackItems } from "./contextmenu.js";
import { starButton } from "./favorites.js";
import { loadRatings, onRatingChange, ratingBadge, ratingPicker, repaintPickers } from "./ratings.js";
import { ipodRowButton } from "./ipod/button.js";
import { playlistRowButton } from "./playlists.js";
import { ago, bytes, clock, plural, quality } from "./format.js";
import { albumHref, artistHref, current, enqueue, isPlaying, onChange, playNext, playOrToggle, playQueue } from "./player.js";
import { loadPlays, onPlaysChange, playsLabel, playsText } from "./plays.js";
import { onCleanup } from "./router.js";

/** Format badge: plain for lossy, outlined amber for lossless, filled for hi-res. */
export function formatBadge(t) {
  const cls = t.hires ? ".fmt-hires" : t.lossless ? ".fmt-lossless" : "";
  const label = (t.ext || "?").toUpperCase();
  return h(`span.fmt${cls}`, { title: t.hires ? "Hi-res lossless" : t.lossless ? "Lossless" : "Lossy" }, label);
}

// hide-sm: not shown on phones. col-tech and col-album: give way to the title
// (Plays stays: it says more about a song than its format or size)
// in a narrow table (fitColumns below).
const COLUMNS = {
  album: { label: "Album", sort: "album", cls: "hide-sm col-album", cell: (t) => h("td.t-album.hide-sm.col-album", h("div.ellipsis", albumLink(t))) },
  year: { label: "Year", sort: "year", cls: "r hide-sm col-tech", cell: (t) => h("td.r.num.t-muted.hide-sm.col-tech", t.year || "") },
  format: { label: "Format", sort: "format", cls: "hide-sm col-tech", cell: (t) => h("td.hide-sm.col-tech", formatBadge(t)) },
  quality: { label: "Quality", sort: "quality", cls: "hide-sm col-tech", cell: (t) => h("td.hide-sm.col-tech.quality-tag", quality(t)) },
  size: { label: "Size", sort: "size", cls: "r hide-sm col-tech", cell: (t) => h("td.r.num.t-muted.hide-sm.col-tech", bytes(t.size_bytes)) },
  added: { label: "Added", sort: "added", cls: "r hide-sm col-tech", cell: (t) => h("td.r.t-muted.hide-sm.col-tech", { title: t.mtime }, ago(t.mtime)) },
  plays: { label: "Plays", cls: "r hide-sm t-plays", cell: (t) => h("td.r.num.t-muted.hide-sm.t-plays", { dataset: { plays: t.path } }, playsText(t.path)) },
  length: { label: "Length", sort: "length", cls: "r t-len", cell: (t) => h("td.r.num.t-muted.t-len", clock(t.length_s)) },
};

/** The table's columns with "plays" put in before "length" (at the end when there is no length). */
function withPlays(columns) {
  if (columns.includes("plays")) return columns;
  const at = columns.indexOf("length");
  return at < 0 ? [...columns, "plays"] : [...columns.slice(0, at), "plays", ...columns.slice(at)];
}

/** "3 plays" under the title, shown on phones only (components.css); empty for 0. */
function playsLine(path) {
  return h("span.plays-sm", { dataset: { playsSm: path } }, playsLabel(path));
}

/** Content of the Album cell: a link to the track's album, or "Single" for a
 *  track that is not in an album folder (no album_dir, or the "Mix" folder). */
function albumLink(t) {
  if (!t.album_dir || t.album_dir === "Mix") return h("span.t-muted", "Single");
  return h("a", { href: albumHref(t) }, t.album || t.album_dir);
}

const TITLE_MIN = 200;                                          // px the title column keeps
const TIGHTER = ["is-narrow", "is-narrower", "is-narrowest"];   // steps, in order (components.css)

/**
 * Let the other columns give way when a table gets too narrow for its titles:
 * first the technical ones (year, format, quality, size, added), then a
 * shorter album column, then no album column. Refitted whenever the table
 * changes width (window resized, side panel opened). Phones hide these
 * columns anyway (hide-sm). For any table whose cells carry col-tech /
 * col-album and whose title cell is .t-main (the playlist editor's too).
 */
export function fitColumns(table) {
  let fitted = -1;
  let seen = false;
  const titleWidth = () => table.querySelector("tbody .t-main")?.getBoundingClientRect().width ?? TITLE_MIN;
  // Start from every column and take one step at a time until the title fits.
  const fit = () => {
    table.classList.remove(...TIGHTER);
    for (const step of TIGHTER) {
      if (titleWidth() >= TITLE_MIN) break;
      table.classList.add(step);
    }
    fitted = Math.round(table.getBoundingClientRect().width);
  };
  // Fitting can change the table's own width; the next frame sees the width
  // it was fitted for and leaves it alone.
  // A table replaced by a newer render stops being watched.
  const observer = new ResizeObserver(() => {
    if (table.isConnected) seen = true;
    else if (seen) { observer.disconnect(); return; }
    const width = Math.round(table.getBoundingClientRect().width);
    if (width && width !== fitted) requestAnimationFrame(fit);
  });
  observer.observe(table);
  onCleanup(() => observer.disconnect());
}

/**
 * Render a track table.
 * opts.lead: "cover" | "number"; opts.columns: keys of COLUMNS;
 * opts.sort / opts.dir / opts.onSort for sortable headers;
 * opts.showArtist: show the artist line under the title.
 */
export function trackTable(tracks, opts = {}) {
  const {
    lead = "cover",
    sort, dir = "asc", onSort, showArtist = true, caption,
    extraItems = null,   // (chosenTracks, i) => menu items put before the song actions (a playlist's "Remove")
  } = opts;
  // Every table counts my plays, just before Length (or last).
  const columns = withPlays(opts.columns || ["album", "year", "format", "quality", "length"]);

  const header = h("tr",
    h("th", h("span.visually-hidden", "Play")),
    h("th", sortButton("Title", "title")),
    columns.map((key) => {
      const col = COLUMNS[key];
      return h(`th${col.cls ? "." + col.cls.split(" ").join(".") : ""}`, sortAttrs(col.sort), sortButton(col.label, col.sort));
    }),
    h("th.t-rating.hide-sm", sortAttrs("rating"), sortButton("Rating", "rating")),
    h("th.t-star", h("span.visually-hidden", "Favourite")),
  );

  /** aria-sort for the header cell of the column the table is sorted on; nothing for the others. */
  function sortAttrs(key) {
    return sort === key ? { "aria-sort": dir === "desc" ? "descending" : "ascending" } : {};
  }
  /** Header content of a column: a button that asks onSort for this key
   *  (descending when it is already sorted ascending on it, ascending
   *  otherwise), with a caret on the sorted column. Just the label when the
   *  table is not sortable. */
  function sortButton(label, key) {
    if (!onSort || !key) return label;
    const active = sort === key;
    return h("button", {
      type: "button",
      onclick: () => onSort(key, active && dir === "asc" ? "desc" : "asc"),
    }, label, active ? icon(dir === "desc" ? "caret-down" : "caret-up", "fill") : null);
  }

  const rows = tracks.map((t, i) => {
    const leadCell = h("td.t-thumb",
      h("button.thumb-btn", {
        type: "button",
        "aria-label": `Play ${t.title}`,
        onclick: () => playOrToggle(tracks, i),
      },
      lead === "cover"
        ? h("img", { src: coverUrl({ track: t.path }, 64), alt: "", loading: "lazy", decoding: "async", width: 40, height: 40 })
        : h("span.t-num.num", { style: { display: "grid", placeItems: "center", height: "100%", width: "100%" } }, t.track || i + 1),
      h("span.thumb-play", icon("play", "fill"))),
    );
    const titleCell = h("td.t-main",
      h("span.t-title.ellipsis", { title: t.filename }, t.title, ratingBadge(t.path)),
      // Phones hide the Plays column: the count shows on the line under the title.
      showArtist ? h("span.t-sub.ellipsis", h("a", { href: artistHref(t.folder_artist) }, t.artist), playsLine(t.path))
        : h("span.t-sub.plays-only", playsLine(t.path)),
    );
    const tr = h("tr", { dataset: { path: t.path }, ondblclick: () => playOrToggle(tracks, i) },
      leadCell, titleCell, columns.map((key) => COLUMNS[key].cell(t)),
      h("td.t-rating.hide-sm", ratingPicker(t.path, { name: t.title })),
      h("td.t-star", playlistRowButton(t), ipodRowButton(t), starButton("track", t.path, { name: t.title })));
    // Click selects (Ctrl toggles, Shift extends); right-click / long-press opens the menu.
    // On a touch screen a tap plays the song, as in any phone music app; picking
    // rows is the menu's "Pick more rows", after which a tap toggles a row instead.
    tr.addEventListener("click", (ev) => {
      if (ev.target.closest("a, button, input")) return;
      if (coarse() && !pickMode) { playOrToggle(tracks, i); return; }
      selectRow(table, i, ev);
    });
    attachMenu(tr, async () => {
      if (!selection.has(table, i)) selectRow(table, i, {});
      const chosen = selection.tracksOf(table, tracks);
      const extra = extraItems ? await extraItems(chosen.length ? chosen : [tracks[i]], i) : [];
      // Touch screens have no Ctrl: "Pick more rows" makes every tap toggle a row.
      const pickItem = coarse() || pickMode ? { label: pickMode ? "Stop picking rows" : "Pick more rows", icon: pickMode ? "x-square" : "check-square",
        note: pickMode ? null : "then tap rows to add them", onclick: () => setPickMode(!pickMode) } : null;
      return [pickItem, pickItem ? { sep: true } : null, ...extra, extra.length ? { sep: true } : null, ...(await trackItems(tracks, i, { selected: chosen }))];
    });
    return tr;
  });

  const tbody = h("tbody", rows);
  // Up and down arrows move between the songs while one of them has the focus
  // (Tab reaches a row's play button; Enter plays it, the Menu key opens its menu).
  tbody.addEventListener("keydown", (ev) => {
    if ((ev.key !== "ArrowDown" && ev.key !== "ArrowUp") || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    const tr = ev.target.closest("tr");
    const to = ev.key === "ArrowDown" ? tr?.nextElementSibling : tr?.previousElementSibling;
    if (!to) return;
    ev.preventDefault();
    to.querySelector(".thumb-btn")?.focus();
  });
  // The rating cells follow changes made anywhere (menu, player, another row).
  const table = h("table.tracks", caption ? h("caption.visually-hidden", caption) : null, h("thead", header), tbody);
  loadRatings();
  onCleanup(onRatingChange(() => repaintPickers(table)));
  /** Write my play counts into the Plays cells and the phone line under each title. */
  const paintPlays = () => {
    table.querySelectorAll("td[data-plays]").forEach((td) => { td.textContent = playsText(td.dataset.plays); });
    table.querySelectorAll(".plays-sm").forEach((el) => { el.textContent = playsLabel(el.dataset.playsSm); });
  };
  onCleanup(onPlaysChange(paintPlays));
  loadPlays(tracks.map((t) => t.path)).then(paintPlays);
  table.dataset.rows = String(tracks.length);
  tables.set(table, tracks);
  fitColumns(table);

  // Keep the "now playing" row marked as the player moves on.
  // A table replaced by a newer render (same view) unsubscribes itself.
  let seen = false;
  // Mark the row of the current track (and whether it is paused) and show the
  // equaliser in place of its play icon while it plays.
  const mark = () => {
    if (table.isConnected) seen = true;
    else if (seen) { unsubscribe(); return; }
    const cur = current();
    const playing = isPlaying();
    for (const tr of tbody.rows) {
      const on = !!cur && tr.dataset.path === cur.path;
      tr.classList.toggle("is-current", on);
      tr.classList.toggle("is-paused", on && !playing);
      const play = tr.querySelector(".thumb-play");
      if (play) play.replaceChildren(on && playing ? h("span.eq", h("span"), h("span"), h("span")) : icon("play", "fill"));
    }
  };
  const unsubscribe = onChange(mark);
  mark();
  onCleanup(unsubscribe);
  return table;
}

// ---------------------------------------------------------------- selection
// One selection at a time, in one table: a click picks a row, Ctrl+click
// toggles, Shift+click extends from the last pick. A bar above the player
// offers what to do with the selected songs; the context menu does the same.

const tables = new WeakMap();   // table -> its tracks
const coarse = () => window.matchMedia("(pointer: coarse)").matches;
// Pick mode (touch): a plain tap toggles a row, as Ctrl+click does with a mouse.
let pickMode = false;
/** Turn pick mode on or off and repaint the selection (rows and bar). */
function setPickMode(on) {
  pickMode = on;
  paintSelection();
}
const selection = {
  table: null, rows: new Set(), anchor: -1,
  has: (table, i) => selection.table === table && selection.rows.has(i),
  tracksOf: (table, tracks) => (selection.table === table ? [...selection.rows].sort((a, b) => a - b).map((i) => tracks[i]) : []),
};
let bar = null;

/** Row i of `table` was clicked. Shift extends from the anchor row, Ctrl/Cmd or
 *  pick mode toggles the row, and a plain click selects it alone (or unselects
 *  it when it was the only one). A selection in another table is dropped first. */
function selectRow(table, i, ev) {
  if (selection.table !== table) { clearSelection(); selection.table = table; }
  if (ev.shiftKey && selection.anchor >= 0) {
    const [a, b] = [Math.min(selection.anchor, i), Math.max(selection.anchor, i)];
    if (!ev.ctrlKey && !ev.metaKey) selection.rows.clear();
    for (let k = a; k <= b; k++) selection.rows.add(k);
  } else if (ev.ctrlKey || ev.metaKey || pickMode) {
    selection.rows.has(i) ? selection.rows.delete(i) : selection.rows.add(i);
    selection.anchor = i;
  } else {
    const only = selection.rows.size === 1 && selection.rows.has(i);
    selection.rows.clear();
    if (!only) selection.rows.add(i);
    selection.anchor = i;
  }
  paintSelection();
}

/** Drop the selection, leave pick mode and take the selection bar away. */
export function clearSelection() {
  selection.rows.clear();
  selection.anchor = -1;
  pickMode = false;
  paintSelection();
  selection.table = null;
}

/** Mark the selected rows and show the bar with the bulk actions (play, play
 *  next, play later, "Add to…") when two or more rows are selected or pick
 *  mode is on. Otherwise, or when the table has left the page, the bar goes. */
function paintSelection() {
  const table = selection.table;
  if (table) {
    [...table.tBodies[0].rows].forEach((tr, i) => tr.classList.toggle("is-selected", selection.rows.has(i)));
  }
  // The bar is for multi-selections; one picked row just shows as picked.
  table?.classList.toggle("is-picking", pickMode);
  const n = selection.rows.size;
  if ((n < 2 && !pickMode) || !table?.isConnected) { bar?.remove(); bar = null; return; }
  const tracks = tables.get(table) || [];
  const chosen = () => selection.tracksOf(table, tracks);
  const act = (label, iconName, fn) => h("button.btn.btn-ghost.btn-small", { type: "button", onclick: fn }, icon(iconName), label);
  const next = h("div.selbar",
    h("span.selbar-count", plural(n, "song") + " selected" + (pickMode ? " · tap rows to add" : "")),
    act("Play", "play", () => playQueue(chosen())),
    act("Play next", "skip-forward", () => { playNext(chosen()); toast(`${plural(n, "song")} up next`); }),
    act("Play later", "list-plus", () => { enqueue(chosen()); toast(`${plural(n, "song")} added to the play queue`); }),
    act("Add to…", "dots-three", async (ev) => {
      const r = ev.currentTarget.getBoundingClientRect();
      const first = [...selection.rows].sort((a, b) => a - b)[0];
      openContextMenu(r.left, r.top - 8, await trackItems(tracks, first, { selected: chosen() }), { title: plural(n, "song") + " selected" });
    }),
    act(pickMode ? "Done" : "Clear", "x", clearSelection),
  );
  if (bar) bar.replaceWith(next); else document.body.append(next);
  bar = next;
}

// Leaving the page (or Escape) drops the selection.
window.addEventListener("hashchange", clearSelection);
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && selection.rows.size && !document.querySelector(".cmenu")) clearSelection(); });
