// Artist page: a cover-tinted header with stats, the album wall and singles.

import { starButton } from "../favorites.js";
import { refreshCovers } from "../findcovers.js";
import { tint } from "../ambient.js";
import { api } from "../api.js";
import { isAdmin } from "../auth.js";
import { askText } from "../dialog.js";
import { artistItems, attachMenu } from "../contextmenu.js";
import { cover, coverUrl, emptyState, errorBox, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { bytes, duration, num, plural } from "../format.js";
import { playQueue } from "../player.js";
import { isActive, route } from "../router.js";
import { albumTile, genreLink } from "../tiles.js";
import { formatBadge, trackTable } from "../tracktable.js";
import { addToIpodButton } from "../ipod/button.js";
import { addToPlaylistButton } from "../playlists.js";

/** A shuffled copy of the list (Fisher-Yates); the list itself is left as it is. */
function shuffle(list) {
  const a = list.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

// Album wall order; "added" is the newest file change in the folder (an import).
const SORTS = [["year", "Year"], ["added", "Recently added"], ["name", "A to Z"]];
const SORT_KEY = "md.artist.sort";
const startsWithLetter = (name) => /^\p{L}/u.test(name);
/**
 * Two folder names in name order, like the server's lists: names that start with a
 * letter before names that start with a digit or a sign, then A to Z (case ignored,
 * "2" before "10").
 */
const byName = (a, b) =>
  Number(startsWithLetter(b)) - Number(startsWithLetter(a)) || a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
const compare = {
  year: (a, b) => (b.year || 0) - (a.year || 0) || byName(a.dir, b.dir),
  // `added` is an ISO timestamp: string order is time order.
  added: (a, b) => String(b.added || "").localeCompare(String(a.added || "")) || byName(a.dir, b.dir),
  name: (a, b) => byName(a.dir, b.dir),
};

/**
 * The album grid with its toolbar: sort order, and "Select" to tick albums
 * and move them all to another artist folder at once (the server's
 * folder-move, one album at a time, then a reindex).
 */
function albumWall(name, albums) {
  const state = { sort: localStorage.getItem(SORT_KEY) || "year", selecting: false, picked: new Set() };
  const grid = h("div.album-grid");
  const sortGroup = h("div.segmented", { role: "group", "aria-label": "Sort albums" });
  const moveBtn = h("button.btn.btn-primary.btn-small", { type: "button", onclick: () => moveSelected() }, icon("folder-simple"), "Move to…");
  const allBtn = h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => { albums.forEach((a) => state.picked.add(a.dir)); paint(); } }, "All");
  const selectBtn = h("button.btn.btn-ghost.btn-small", {
    type: "button", "aria-pressed": "false",
    onclick: () => { state.selecting = !state.selecting; state.picked.clear(); paint(); },
  }, icon("check-square"), "Select");
  const selectBar = h("div.select-bar", { hidden: true }, h("span.select-count"), allBtn, moveBtn);

  // Redraw toolbar and grid from `state`: the sort buttons, the select bar
  // (count, "Move to…" only enabled with a selection) and the tiles in the
  // chosen order. In select mode a click on a tile ticks or unticks the album
  // instead of opening it.
  function paint() {
    mount(sortGroup, SORTS.map(([v, l]) => h("button", {
      type: "button", "aria-pressed": String(state.sort === v),
      onclick: () => { state.sort = v; localStorage.setItem(SORT_KEY, v); paint(); },
    }, l)));
    selectBtn.setAttribute("aria-pressed", String(state.selecting));
    selectBar.hidden = !state.selecting;
    selectBar.querySelector(".select-count").textContent = `${state.picked.size} of ${albums.length} selected`;
    moveBtn.disabled = !state.picked.size;
    const sorted = albums.slice().sort(compare[state.sort] || compare.year);
    mount(grid, sorted.map((a) => {
      const tile = albumTile({
        artist: name, dir: a.dir, title: a.album || a.dir,
        meta: [a.year, plural(a.tracks, "track")].filter(Boolean).join(", "),
        badge: a.lossless ? formatBadge({ ext: a.formats[0], lossless: true, hires: a.max_bits > 16 || a.max_rate > 48000 }) : null,
      });
      if (!state.selecting) return tile;
      const on = state.picked.has(a.dir);
      tile.classList.toggle("is-picked", on);
      tile.addEventListener("click", (ev) => {
        ev.preventDefault();
        if (on) state.picked.delete(a.dir); else state.picked.add(a.dir);
        paint();
      });
      return h("div.pick-wrap", h("span.pick-mark", { "aria-hidden": "true" }, on ? icon("check", "fill") : null), tile);
    }));
  }

  // Ask for an artist folder and move every ticked album into it, one request
  // per album (slashes in the typed name become spaces, so it stays one
  // folder). Stops early when the server answers 403, asks for a reindex, and
  // toasts the result; when all moved, opens the target artist's page.
  async function moveSelected() {
    const dirs = [...state.picked];
    const to = await askText({ title: `Move ${plural(dirs.length, "album")} to which artist folder?`,
      text: "Give the folder name; each album keeps its own name under it.", placeholder: "Artist folder", okLabel: "Move" });
    const artist = (to || "").trim().replace(/[\\/]+/g, " ").trim();
    if (!artist || artist === name) return;
    moveBtn.disabled = true;
    toast(`Moving ${plural(dirs.length, "album")} to ${artist}…`);
    const failed = [];
    let moved = 0;
    for (const dir of dirs) {
      try {
        const r = await api.post("sort/folder", { dir: `${name}/${dir}`, mode: "to", target: `${artist}/${dir}` });
        moved += r.moved || 0;
        if (r.errors?.length) failed.push(`${dir}: ${r.errors[0]}`);
      } catch (err) {
        failed.push(`${dir}: ${err.message}`);
        if (err.status === 403) break;     // sorting is off on this server: no point going on
      }
    }
    try { await api.post("index/sync", {}); } catch { /* the indexer picks it up anyway */ }
    toast(failed.length
      ? `${plural(moved, "file")} moved; ${failed.length} failed (first: ${failed[0]})`
      : `${plural(moved, "file")} moved to ${artist}. The library updates when the indexer has run.`);
    if (!failed.length && moved) {
      setTimeout(() => { location.hash = `#/artist/${encodeURIComponent(artist)}`; }, 1500);
    } else {
      moveBtn.disabled = false;
    }
  }

  paint();
  return h("section.section",
    h("div.section-head",
      h("h2.section-title", "Albums", h("span.count", num(albums.length))),
      h("div.toolbar.album-toolbar", sortGroup, selectBtn),
    ),
    selectBar,
    grid,
  );
}

/** All tracks of the artist, albums first in page order, then singles (one request). */
async function allTracks(name, data) {
  const { albums } = await api.get("artist/tracks", { name });
  return [...data.albums.flatMap((a) => albums[a.dir] || []), ...data.singles];
}

route("artist", async (view, { args, token }) => {
  const name = args[0] || "";
  mount(view, h("div.artist-loading", h("div.skeleton", { style: { height: "260px", borderRadius: "12px" } }), skeletonRows(6)));

  let data;
  try {
    data = await api.get("artist", { name });
  } catch (err) {
    if (!isActive(token)) return;
    mount(view, err.status === 404
      ? emptyState("microphone-stage", "Artist not found", `There is no folder called "${name}" in the library. It may have been renamed by the organiser.`,
          h("a.btn.btn-ghost.btn-small", { href: "#/artists" }, "Browse artists"))
      : errorBox(err, () => location.reload()));
    return;
  }
  if (!isActive(token)) return;

  const s = data.stats;
  const heroSource = { artist: name };
  const years = s.year_min ? (s.year_min === s.year_max ? String(s.year_min) : `${s.year_min}-${s.year_max}`) : null;

  const facts = [
    s.albums ? [num(s.albums), s.albums === 1 ? "album" : "albums"] : null,
    s.singles ? [num(s.singles), s.singles === 1 ? "single" : "singles"] : null,
    [bytes(s.bytes).split(" ")[0], bytes(s.bytes).split(" ")[1]],
    [duration(s.seconds), "playing time"],
    years ? [years, "release years"] : null,
  ].filter(Boolean);

  const formats = Object.entries(s.formats || {}).sort((a, b) => b[1] - a[1]);

  // Play everything by the artist (albums, then singles): as listed, or
  // shuffled when mode is "shuffle". Fetches every album's tracks first.
  const play = async (mode) => {
    const tracks = await allTracks(name, data);
    playQueue(mode === "shuffle" ? shuffle(tracks) : tracks, 0);
  };

  const hero = h("header.artist-hero",
    h("div.artist-hero-cover", cover(heroSource, { size: 640, alt: "", eager: true })),
    h("div.artist-hero-text",
      h("h1.artist-name-display", name),
      h("dl.fact-row", facts.map(([v, l]) => h("div.fact", h("dt", v), h("dd", l)))),
      h("p.artist-formats",
        formats.map(([ext, n]) => h("span.fmt-count", formatBadge({ ext, lossless: ext === "flac" }), ` ${num(n)}`)),
        s.genres?.length ? h("span.genre-list", s.genres.flatMap((g, i) => [
          i ? ", " : null, genreLink("a.genre-link", g)])) : null,
      ),
      h("div.hero-actions",
        h("button.btn.btn-primary", { type: "button", onclick: () => play("order") }, icon("play", "fill"), "Play all"),
        h("button.btn.btn-ghost", { type: "button", onclick: () => play("shuffle") }, icon("shuffle"), "Shuffle"),
        starButton("artist", name, { label: true, name }),
        addToIpodButton(() => allTracks(name, data)),
        addToPlaylistButton(() => allTracks(name, data), { suggest: name }),
        // The artist's picture by name, plus each single's own cover (saving it is for admins).
        isAdmin() && h("button.btn.btn-ghost", {
          type: "button", title: "Look up the artist's picture (Deezer) and covers for the singles",
          onclick: async (ev) => {
            const btn = ev.currentTarget;
            btn.disabled = true;
            toast("Looking up the artist and their songs…");
            try {
              const r = await api.post("cover/fetch-artist", { name, paths: data.singles.map((t) => t.path) });
              const parts = [r.artist ? `Artist picture from ${r.artist}` : "No artist picture found"];
              if (r.found.length) parts.push(r.found.join(", "));
              if (r.missing.length) parts.push(`${r.missing.length} songs not found`);
              toast(parts.join("; "));
              refreshCovers(view);
            } catch (err) {
              toast(err.message);
            }
            btn.disabled = false;
          },
        }, icon("image"), "Find cover"),
      ),
    ),
  );
  // Right-click (long-press on touch) on the heading: the artist's own menu.
  attachMenu(hero, () => artistItems(name, () => allTracks(name, data)), { title: name });
  tint(view, coverUrl(heroSource, 640));

  const albumSection = data.albums.length ? albumWall(name, data.albums) : null;

  const singlesSection = data.singles.length
    ? h("section.section",
        h("h2.section-title", "Singles", h("span.count", num(data.singles.length))),
        trackTable(data.singles, { columns: ["year", "format", "quality", "added", "length"], showArtist: true, caption: `Singles by ${name}` }),
      )
    : null;

  mount(view, h("article.artist-page", hero, albumSection, singlesSection));
  document.title = `${name} · Music Dash`;
});
