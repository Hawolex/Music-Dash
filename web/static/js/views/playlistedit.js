// Playlist editor: "#/playlist-edit/<id>". Find songs on the left (free text,
// artist, genre, year range; results page by page) and add them with "+", by
// double-click, or many at once from a selection; the list itself is on the
// right (drag or arrows to reorder, x to remove). Every change is saved at
// once through the same endpoints the playlist page uses.

import { api } from "../api.js";
import { attachMenu, trackItems } from "../contextmenu.js";
import { coverUrl, debounce, emptyState, errorBox, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { clock, duration, num, plural } from "../format.js";
import { playOrToggle } from "../player.js";
import { addPaths, changed, onPlaylistsChange } from "../playlists.js";
import { isStarred, loadStars, onStarChange } from "../favorites.js";
import { loadRatings, onRatingChange, ratingOf, stars } from "../ratings.js";
import { rememberRemoval, undoOnKey } from "../plundo.js";
import { href, isActive, onCleanup, route } from "../router.js";
import { fitColumns } from "../tracktable.js";

const PAGE = 50;
const ADD_ALL_MAX = 500;   // "Add all results" only up to this many

let facetsPromise = null;
const facets = () => (facetsPromise ||= api.get("facets").catch(() => null));

route("playlist-edit", async (view, { args, token }) => {
  const id = Number(args[0]);
  mount(view, h("section.pl-page", h("div.skeleton", { style: { height: "80px", borderRadius: "12px" } }), skeletonRows(6)));

  const state = { q: "", artist: "", genre: "", year_from: "", year_to: "", starred: false, min_rating: 0, page: 1, total: 0, results: [], selected: new Set(), lastPick: -1,
                  sort: "", dir: "asc" };   // sort "": best match with text, else by title
  let p = null;          // the playlist as the server has it
  let inList = new Set();
  let busy = false;

  // ------------------------------------------------------------ the playlist
  const curTitle = h("h2.section-title", icon("playlist"), "In the playlist", h("span.count", "0"));
  const curSub = h("p.pl-hint");
  const curSlot = h("div");

  // Fetch the playlist into `p`, rebuild the set of paths already in it, set
  // the page title and back link, and repaint both columns. A 404 replaces
  // the page with "Playlist not found", any other error with a retry box; an
  // aborted request or an answer after the page was left is ignored.
  async function loadList() {
    try {
      p = await api.get(`playlists/${id}`, {}, "playlist");
    } catch (err) {
      if (err.name === "AbortError" || !isActive(token)) return;
      mount(view, h("section.pl-page", err.status === 404
        ? emptyState("playlist", "Playlist not found", "It may have been deleted.", h("a.btn.btn-ghost.btn-small", { href: "#/playlists" }, "All playlists"))
        : errorBox(err, loadList)));
      return;
    }
    if (!isActive(token)) return;
    if (!p.can_edit) {   // someone else's public list: to play, not to change
      mount(view, h("section.pl-page", emptyState("lock", "This list is to play, not to change",
        `${p.owner} made "${p.name}" public. Duplicate it to have a list of your own to change.`,
        h("a.btn.btn-ghost.btn-small", { href: href("playlist", [String(id)]) }, "Open the list"))));
      return;
    }
    if (p.rules) {   // a smart list: its rules choose the songs
      mount(view, h("section.pl-page", emptyState("sparkle", "This list fills itself",
        `"${p.name}" is a smart playlist: its rules choose the songs.${p.mine ? " Change the rules on the list instead." : ""}`,
        h("a.btn.btn-ghost.btn-small", { href: href("playlist", [String(id)]) }, "Open the list"))));
      return;
    }
    inList = new Set(p.tracks.map((t) => t.path));
    document.title = `Edit ${p.name} · Music Dash`;
    head.querySelector(".page-title").textContent = p.name;
    head.querySelector(".pl-kicker a").href = href("playlist", [String(id)]);
    paintList();
    paintResults();   // the "already in" marks follow the list
  }

  // Run one change against the server (`fn`), tell the playlist subscribers,
  // and reload the list whether it worked or not; a failure is toasted as
  // "<label>: reason". A change asked for while another is being saved is
  // dropped.
  async function save(label, fn) {
    if (busy) return;
    busy = true;
    try {
      await fn();
      changed();
    } catch (err) {
      toast(`${label}: ${err.message}`);
    }
    busy = false;
    loadList();
  }
  // Move the song at index `from` to index `to` and save the new order. The
  // positions of the playlist's missing entries (`p.missing`) are sent last,
  // so the server gets every position.
  const reorder = (from, to) => {
    const order = p.tracks.map((t) => t.position);
    const [it] = order.splice(from, 1);
    order.splice(to, 0, it);
    save("Reorder", () => api.post(`playlists/${id}/order`, { positions: [...order, ...p.missing.map((m) => m.position)] }));
  };
  // Removals can be undone (toast button or Ctrl+Z): plundo.js puts the songs back where they were.
  const removeMany = (idxs) => {
    const gone = idxs.map((i) => p.tracks[i]);
    return save("Remove", async () => { await api.del(`playlists/${id}/tracks`, { positions: gone.map((t) => t.position) }); rememberRemoval(id, gone); });
  };
  const removeAt = (idx) => removeMany([idx]);
  onCleanup(undoOnKey(id));
  onCleanup(onPlaylistsChange(() => { if (!busy) loadList(); }));   // an undo (or another tab) changed the list
  // Touch screens have no Ctrl: pick mode (from the long-press menu) makes every tap toggle a row.
  const coarse = () => window.matchMedia("(pointer: coarse)").matches;
  const pickModes = { cur: false, find: false };
  // The "Pick more rows" / "Stop picking rows" menu entry for one side ("cur"
  // is the playlist, "find" the results). Null on a mouse-driven screen unless
  // that side's pick mode is on; choosing it flips the mode and calls `repaint`.
  const pickItem = (side, repaint) => (coarse() || pickModes[side]
    ? { label: pickModes[side] ? "Stop picking rows" : "Pick more rows", icon: pickModes[side] ? "x-square" : "check-square",
        note: pickModes[side] ? null : "then tap rows to add them", onclick: () => { pickModes[side] = !pickModes[side]; repaint(); } }
    : null);
  // Rows picked in the list on the right (click, Ctrl adds, Shift takes a range): removed or moved together.
  const picked = { rows: new Set(), last: -1 };
  // A click on row `i` of the playlist: a plain click picks only that row (or
  // unpicks it when it was the only one), Ctrl/Cmd or pick mode toggles it,
  // Shift takes the range from the last clicked row (Ctrl+Shift adds the range
  // to what is picked). Repaints the list.
  const pickCur = (i, ev) => {
    if (ev.shiftKey && picked.last >= 0) {
      const [a, b] = [Math.min(picked.last, i), Math.max(picked.last, i)];
      if (!ev.ctrlKey && !ev.metaKey) picked.rows.clear();
      for (let k = a; k <= b; k++) picked.rows.add(k);
    } else if (ev.ctrlKey || ev.metaKey || pickModes.cur) {
      picked.rows.has(i) ? picked.rows.delete(i) : picked.rows.add(i);
      picked.last = i;
    } else {
      const only = picked.rows.size === 1 && picked.rows.has(i);
      picked.rows.clear();
      if (!only) picked.rows.add(i);
      picked.last = i;
    }
    paintList();
  };
  // Move the picked rows as a block so that the first of them lands at `to`.
  const moveBlock = (idxs, to) => {
    const order = p.tracks.map((t) => t.position);
    const block = idxs.map((i) => order[i]);
    const rest = order.filter((_, i) => !idxs.includes(i));
    const at = Math.max(0, Math.min(rest.length, to - idxs.filter((i) => i < to).length));
    rest.splice(at, 0, ...block);
    picked.rows.clear();
    save("Reorder", () => api.post(`playlists/${id}/order`, { positions: [...rest, ...p.missing.map((m) => m.position)] }));
  };

  // Draw the playlist column from `p`: the count and hint, the bar for picked
  // rows (to the top, to the end, remove), and one draggable row per song with
  // play, move up/down and remove buttons and its right-click menu.
  function paintList() {
    const tracks = p.tracks;
    curTitle.lastChild.textContent = num(tracks.length);
    curSub.textContent = tracks.length
      ? `${duration(p.seconds)} · drag a song, or use the arrows, to change the order.`
      : "Nothing yet. Find songs on the left and press + to add them.";
    if (!tracks.length) { picked.rows.clear(); mount(curSlot, emptyState("playlist", "Empty playlist", "Songs you add appear here.")); return; }
    [...picked.rows].forEach((i) => { if (i >= tracks.length) picked.rows.delete(i); });
    const sel = [...picked.rows].sort((a, b) => a - b);
    const bar = sel.length > 1 || pickModes.cur ? h("div.pl-cur-bar",
      h("span.pl-hint", `${num(sel.length)} selected` + (pickModes.cur ? " · tap rows to add" : "")),
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => moveBlock(sel, 0) }, icon("arrow-line-up"), "To the top"),
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => moveBlock(sel, tracks.length) }, icon("arrow-line-down"), "To the end"),
      sel.length ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => removeMany(sel) }, icon("x"), `Remove ${num(sel.length)}`) : null,
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => { picked.rows.clear(); pickModes.cur = false; paintList(); } }, pickModes.cur ? "Done" : "Clear")) : null;
    const list = h(`ol.pl-cur-list${pickModes.cur ? ".is-picking" : ""}`, tracks.map((t, i) => {
      const li = h("li.pl-cur-item", { draggable: "true", dataset: { i: String(i) }, class: picked.rows.has(i) ? "is-selected" : null,
        onclick: (ev) => { if (ev.target.closest("button, a")) return; if (ev.shiftKey) window.getSelection()?.removeAllRanges(); pickCur(i, ev); } },
        h("span.pl-cur-handle", { "aria-hidden": "true" }, icon("dots-six-vertical")),
        h("span.pl-cur-n.num", String(i + 1)),
        h("button.thumb-btn.pl-cur-thumb", { type: "button", "aria-label": `Play ${t.title}`, onclick: () => playOrToggle(tracks, i) },
          h("img", { src: coverUrl({ track: t.path }, 64), alt: "", loading: "lazy", width: 32, height: 32 })),
        h("span.pl-cur-text", h("span.pl-cur-title.ellipsis", t.title), h("span.pl-cur-artist.ellipsis", t.artist || "")),
        h("span.pl-cur-len.num", clock(t.length_s || 0)),
        h("span.pl-cur-btns",
          h("button.pl-edit-btn", { type: "button", "aria-label": "Move up", title: "Move up", disabled: i === 0 || null, onclick: () => reorder(i, i - 1) }, icon("arrow-up")),
          h("button.pl-edit-btn", { type: "button", "aria-label": "Move down", title: "Move down", disabled: i === tracks.length - 1 || null, onclick: () => reorder(i, i + 1) }, icon("arrow-down")),
          h("button.pl-edit-btn", { type: "button", "aria-label": "Remove from playlist", title: "Remove", onclick: () => removeAt(i) }, icon("x"))));
      attachMenu(li, async () => {
        const many = picked.rows.has(i) && picked.rows.size > 1 ? [...picked.rows].sort((a, b) => a - b) : null;
        const pm = pickItem("cur", paintList);
        return [
          pm, pm ? { sep: true } : null,
          many ? { label: `Remove ${num(many.length)} from playlist`, icon: "x", onclick: () => removeMany(many) }
               : { label: "Remove from playlist", icon: "x", onclick: () => removeAt(i) },
          many ? { label: "Move to the top", icon: "arrow-line-up", onclick: () => moveBlock(many, 0) } : null,
          many ? { label: "Move to the end", icon: "arrow-line-down", onclick: () => moveBlock(many, tracks.length) } : null,
          { sep: true },
          ...(await trackItems(tracks, i, { selected: many ? many.map((k) => tracks[k]) : null })),
        ];
      }, { title: t.title });
      return li;
    }));
    dragSort(list, reorder);
    mount(curSlot, bar, list);
  }

  /** Drag-and-drop reorder on a list of li[data-i]. */
  function dragSort(list, move) {
    let from = null;
    list.addEventListener("dragstart", (ev) => {
      const li = ev.target.closest("li"); if (!li) return;
      from = Number(li.dataset.i); li.classList.add("is-dragging");
      ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", li.dataset.i);
    });
    list.addEventListener("dragend", () => { list.querySelectorAll(".is-dragging, .is-drop-target").forEach((el) => el.classList.remove("is-dragging", "is-drop-target")); from = null; });
    list.addEventListener("dragover", (ev) => {
      const li = ev.target.closest("li"); if (!li || from === null) return;
      ev.preventDefault();
      list.querySelectorAll(".is-drop-target").forEach((el) => el !== li && el.classList.remove("is-drop-target"));
      li.classList.add("is-drop-target");
    });
    list.addEventListener("drop", (ev) => {
      const li = ev.target.closest("li"); if (!li || from === null) return;
      ev.preventDefault();
      const to = Number(li.dataset.i);
      if (to !== from) move(from, to);
      from = null;
    });
  }

  // ------------------------------------------------------------ finding songs
  const q = h("input.input.pl-find-q", { type: "search", placeholder: "Title, artist, album, file name…", "aria-label": "Search", autocomplete: "off" });
  const artistIn = h("input.input", { type: "text", placeholder: "Any artist", "aria-label": "Artist", list: "pl-artist-options", autocomplete: "off" });
  const artistList = h("datalist", { id: "pl-artist-options" });
  const genreIn = h("input.input", { type: "text", placeholder: "Any genre", "aria-label": "Genre", list: "pl-genre-options", autocomplete: "off" });
  const genreList = h("datalist", { id: "pl-genre-options" });
  const genreChips = h("div.pl-find-chips", { "aria-label": "Common genres" });
  const yearFrom = h("input.input.pl-find-year", { type: "number", min: "1900", max: "2100", placeholder: "from", "aria-label": "Year from" });
  const yearTo = h("input.input.pl-find-year", { type: "number", min: "1900", max: "2100", placeholder: "to", "aria-label": "Year to" });
  const resultsBar = h("div.pl-find-bar");
  const resultsSlot = h("div", h("p.pl-hint", "Type to search, or set a filter: every song that matches is listed."));
  const moreBtn = h("button.btn.btn-ghost.btn-small", { type: "button", hidden: true, onclick: () => search(state.page + 1) }, "Show more");

  facets().then((f) => {
    if (!f) return;
    mount(genreList, (f.genres || []).map((g) => h("option", { value: g.genre }, `${g.genre} (${num(g.tracks)})`)));
    // The most common genres as chips: one click sets (or clears) the genre.
    mount(genreChips, (f.genres || []).slice(0, 14).map((g) => h("button.chip.pl-find-chip", {
      type: "button", "aria-pressed": "false", title: plural(g.tracks, "song"),
      onclick: () => { genreIn.value = genreIn.value === g.genre ? "" : g.genre; paintChips(); search(1); },
    }, g.genre)));
    paintChips();
    if (f.years?.min) { yearFrom.placeholder = String(f.years.min); yearTo.placeholder = String(f.years.max); }
  });
  // The artist suggestions follow what is typed (the library has thousands).
  const suggestArtists = debounce(async () => {
    const text = artistIn.value.trim();
    try {
      const r = await api.get("artists", { q: text, size: 20 }, "pl-artists");
      mount(artistList, r.items.map((a) => h("option", { value: a.name }, plural(a.tracks, "song"))));
    } catch { /* suggestions only */ }
  }, 200);
  artistIn.addEventListener("input", suggestArtists);

  // Show as pressed the genre chip that equals the text in the genre field
  // (case-insensitive); all the others are released.
  const paintChips = () => {
    const cur = genreIn.value.trim().toLowerCase();
    genreChips.querySelectorAll(".pl-find-chip").forEach((b) => b.setAttribute("aria-pressed", String(b.textContent.toLowerCase() === cur)));
  };
  genreIn.addEventListener("input", paintChips);

  // Copy the form fields (text, artist, genre, year range) into `state`. The
  // starred and rating filters are not read here: their chips set them directly.
  const read = () => {
    state.q = q.value.trim();
    state.artist = artistIn.value.trim();
    state.genre = genreIn.value.trim();
    state.year_from = yearFrom.value.trim();
    state.year_to = yearTo.value.trim();
  };
  const hasFilter = () => !!(state.q || state.artist || state.genre || state.year_from || state.year_to || state.starred || state.min_rating);
  // "Starred" and "N+ stars" chips: the first is the favourite star, the rest the 1-5 rating.
  const mineChips = h("div.pl-find-chips.pl-find-mine",
    h("button.chip.pl-find-chip", { type: "button", "aria-pressed": "false", title: "Only my favourites",
      onclick: (ev) => { state.starred = !state.starred; ev.currentTarget.setAttribute("aria-pressed", String(state.starred)); search(1); } }, icon("star", "fill"), "Starred"),
    ...[5, 4, 3].map((n) => h("button.chip.pl-find-chip.pl-find-rating", { type: "button", "aria-pressed": "false", title: `Rated ${n} stars or more`,
      onclick: () => {
        state.min_rating = state.min_rating === n ? 0 : n;
        mineChips.querySelectorAll(".pl-find-rating").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.n) === state.min_rating)));
        search(1);
      }, dataset: { n: String(n) } }, n === 5 ? "5" : `${n}+`, icon("star", "fill"))));
  // Repaint the results when a star or rating changes anywhere (menu, player).
  onCleanup(onStarChange(() => paintResults()));
  onCleanup(onRatingChange(() => paintResults()));
  loadStars(); loadRatings();
  const sortParams = () => ({ sort: state.sort || (state.q ? "relevance" : "title"), dir: state.sort ? state.dir : "asc" });
  // A click on a column header: sort the results by `key` and search again
  // from page 1. A second click on the same column flips the direction.
  const setSort = (key) => {
    // Stars and ratings start with the best on top; the other columns ascending.
    const first = key === "starred" || key === "rating" ? "desc" : "asc";
    const flip = first === "asc" ? "desc" : "asc";
    state.dir = state.sort === key && state.dir === first ? flip : first;
    state.sort = key;
    search(1);
  };

  // Search with the form's filters and show `page` of the answer: page 1
  // replaces the results and clears the selection, a later page ("Show more")
  // is appended. With no filter set nothing is asked and the hint text is
  // shown. A newer search aborts the one in flight (api key "pl-find").
  async function search(page = 1) {
    read();
    if (!hasFilter()) {
      state.results = []; state.total = 0; state.selected.clear();
      mount(resultsBar); moreBtn.hidden = true;
      mount(resultsSlot, h("p.pl-hint", "Type to search, or set a filter: every song that matches is listed."));
      return;
    }
    if (page === 1) mount(resultsSlot, skeletonRows(5));
    let r;
    try {
      r = await api.get("search", {
        q: state.q, artist: state.artist, genre: state.genre, year_from: state.year_from, year_to: state.year_to,
        starred: state.starred, min_rating: state.min_rating || "", ...sortParams(), page, size: PAGE,
      }, "pl-find");
    } catch (err) {
      if (err.name === "AbortError") return;
      mount(resultsSlot, errorBox(err, () => search(page)));
      return;
    }
    if (!isActive(token)) return;
    state.page = page;
    state.total = r.total;
    state.results = page === 1 ? r.items : [...state.results, ...r.items];
    if (page === 1) { state.selected.clear(); state.lastPick = -1; }
    paintResults();
  }
  const searchSoon = debounce(() => search(1), 250);
  [q, artistIn, genreIn, yearFrom, yearTo].forEach((el) => {
    el.addEventListener("input", searchSoon);
    el.addEventListener("change", () => search(1));
  });

  // Add those of `paths` that are not in the playlist yet, toast the outcome
  // (`what`, e.g. "selected", is appended in brackets), clear the selection and
  // reload the list.
  async function add(paths, what) {
    const fresh = paths.filter((x) => !inList.has(x));
    if (!fresh.length) { toast("Already in the playlist"); return; }
    try {
      const r = await addPaths(id, fresh);
      toast(`${plural(r.added, "song")} added${r.skipped ? `, ${num(r.skipped)} already there` : ""}${what ? ` (${what})` : ""}`);
    } catch (err) {
      toast(err.message);
    }
    state.selected.clear();
    loadList();
  }
  // "Add all N": collect the paths of every result of the current filter by
  // fetching its pages again (at most ADD_ALL_MAX songs), then add them.
  async function addAll() {
    // Every page of the current filter, not only the ones shown.
    const paths = [];
    try {
      for (let page = 1; paths.length < state.total && page <= Math.ceil(ADD_ALL_MAX / PAGE); page++) {
        const r = await api.get("search", { q: state.q, artist: state.artist, genre: state.genre, year_from: state.year_from, year_to: state.year_to,
          starred: state.starred, min_rating: state.min_rating || "", ...sortParams(), page, size: PAGE }, "pl-find-all");
        paths.push(...r.items.map((t) => t.path));
        if (r.items.length < PAGE) break;
      }
    } catch (err) {
      if (err.name !== "AbortError") toast(err.message);   // nothing is added from a half-read result
      return;
    }
    add(paths, "all results");
  }

  // A click on result row `idx`: the same rules as pickCur (plain click, Ctrl
  // or pick mode, Shift range), but the selection holds file paths, so it
  // survives "Show more". Repaints the results.
  function pick(idx, ev) {
    const path = state.results[idx].path;
    if (ev.shiftKey && state.lastPick >= 0) {
      const [a, b] = [Math.min(state.lastPick, idx), Math.max(state.lastPick, idx)];
      if (!(ev.ctrlKey || ev.metaKey)) state.selected.clear();
      for (let i = a; i <= b; i++) state.selected.add(state.results[i].path);
    } else if (ev.ctrlKey || ev.metaKey || pickModes.find) {
      state.selected.has(path) ? state.selected.delete(path) : state.selected.add(path);
      state.lastPick = idx;
    } else {
      const only = state.selected.size === 1 && state.selected.has(path);
      state.selected.clear();
      if (!only) state.selected.add(path);
      state.lastPick = idx;
    }
    paintResults();
  }

  // Draw the results column from `state`: the bar (count, "Add N selected",
  // "Add all", pick-mode hint) and the table with sortable headers, one row
  // per song (star, rating, "+" or an "already in" mark, right-click menu) and
  // the "Show more" button. Does nothing while no filter is set.
  function paintResults() {
    if (!hasFilter()) return;
    const rows = state.results;
    const sel = [...state.selected].filter((x) => !inList.has(x));
    mount(resultsBar,
      h("span.pl-find-count", `${num(state.total)} ${state.total === 1 ? "song" : "songs"}`),
      sel.length ? h("button.btn.btn-primary.btn-small", { type: "button", onclick: () => add(sel, "selected") }, icon("plus"), `Add ${num(sel.length)} selected`) : null,
      state.total > 0 && state.total <= ADD_ALL_MAX && state.total > 1
        ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: addAll }, icon("list-plus"), `Add all ${num(state.total)}`) : null,
      pickModes.find ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => { pickModes.find = false; state.selected.clear(); paintResults(); } }, "Done picking") : null,
      h("span.pl-hint.pl-find-tip", pickModes.find ? "Tap rows to add them to the pick." : coarse() ? "Long-press a song for its menu and \"Pick more rows\"." : "Click selects, Shift a range, Ctrl adds. Double-click adds a song."));
    moreBtn.hidden = rows.length >= state.total;
    moreBtn.textContent = `Show more (${num(rows.length)} of ${num(state.total)})`;
    if (!rows.length) { mount(resultsSlot, emptyState("magnifying-glass", "No songs match", "Try fewer filters or another spelling.")); return; }
    // Sortable headers: a click sorts by that column, a second one flips the direction.
    const th = (label, key, cls = "") => {
      const active = state.sort === key;
      return h(`th${cls}`, active ? { "aria-sort": state.dir === "desc" ? "descending" : "ascending" } : {},
        h("button", { type: "button", title: `Sort by ${typeof label === "string" ? label.toLowerCase() : key}`, onclick: () => setSort(key) },
          label, active ? icon(state.dir === "desc" ? "caret-down" : "caret-up", "fill") : null));
    };
    const table = h("table.tracks.pl-find-table",
      h("thead", h("tr", h("th", h("span.visually-hidden", "Play")), th("Title", "title"), th("Album", "album", ".hide-sm.col-album"), th("Genre", "genre", ".hide-sm.col-tech"), th("Year", "year", ".hide-sm.col-tech"), th("Length", "length", ".r"), th(icon("star", "fill"), "starred", ".pl-find-star"), th("Rating", "rating", ".hide-sm.col-tech.pl-find-stars"), h("th", h("span.visually-hidden", "Add")))),
      h("tbody", rows.map((t, i) => {
        const has = inList.has(t.path);
        const tr = h(`tr${state.selected.has(t.path) ? ".is-selected" : ""}${has ? ".is-in" : ""}`, {
          onclick: (ev) => { if (ev.target.closest("button, a")) return; if (ev.shiftKey) window.getSelection()?.removeAllRanges(); pick(i, ev); },
          ondblclick: (ev) => { if (ev.target.closest("button, a")) return; if (!has) add([t.path]); },
        },
          h("td.t-thumb", h("button.thumb-btn", { type: "button", "aria-label": `Play ${t.title}`, onclick: () => playOrToggle(rows, i) },
            h("img", { src: coverUrl({ track: t.path }, 64), alt: "", loading: "lazy", decoding: "async", width: 40, height: 40 }))),
          h("td.t-main", h("span.t-title.ellipsis", t.title), h("span.t-sub.ellipsis", t.artist || "")),
          h("td.hide-sm.col-album", h("div.ellipsis", t.album || "")),
          h("td.hide-sm.col-tech.t-muted.pl-find-genre", h("div.ellipsis", { title: t.genre || "" }, t.genre || "")),
          h("td.hide-sm.col-tech.num.t-muted", t.year ? String(t.year) : ""),
          h("td.r.num.t-muted", clock(t.length_s || 0)),
          h("td.pl-find-star", isStarred("track", t.path) ? h("span.pl-starred", { title: "Favourite" }, icon("star", "fill")) : null),
          h("td.hide-sm.col-tech.pl-find-stars", stars(ratingOf(t.path))),
          h("td.pl-find-add", has
            ? h("span.pl-find-in", { title: "Already in the playlist" }, icon("check", "fill"))
            : h("button.pl-edit-btn.pl-find-plus", { type: "button", "aria-label": `Add ${t.title}`, title: "Add to the playlist", onclick: () => add([t.path]) }, icon("plus"))));
        attachMenu(tr, async () => [
          pickItem("find", paintResults), pickItem("find", paintResults) ? { sep: true } : null,
          has ? { label: "Already in the playlist", icon: "check", disabled: true } : { label: "Add to this playlist", icon: "plus", onclick: () => add([t.path]) },
          { sep: true },
          ...(await trackItems(rows, i, { selected: state.selected.size > 1 ? rows.filter((x) => state.selected.has(x.path)) : null })),
        ], { title: t.title });
        return tr;
      })));
    // Genre, year and rating (then the album) give way to the title in a narrow editor.
    fitColumns(table);
    mount(resultsSlot, table, moreBtn);
  }

  // Ctrl+A selects every result shown, Escape clears the selection.
  const onKey = (ev) => {
    if (ev.target instanceof Element && ev.target.closest("input, textarea, select")) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "a" && state.results.length) {
      ev.preventDefault(); state.results.forEach((t) => state.selected.add(t.path)); paintResults();
    } else if (ev.key === "Escape" && state.selected.size) {
      state.selected.clear(); paintResults();
    }
  };
  document.addEventListener("keydown", onKey);
  onCleanup(() => document.removeEventListener("keydown", onKey));

  // ------------------------------------------------------------ page
  const head = h("header.page-head.pl-head",
    h("p.pl-kicker", h("a.text-link", { href: "#/playlists" }, icon("arrow-left"), "Back to the playlist")),
    h("h1.page-title", "Playlist"),
    h("p.page-sub", "Find songs on the left and add them; the list on the right saves as you go."));
  mount(view, h("section.pl-page.pl-editor",
    head,
    h("div.pl-editor-cols",
      h("section.pl-find",
        h("h2.section-title", icon("magnifying-glass"), "Find songs"),
        h("form.pl-find-form", { onsubmit: (ev) => { ev.preventDefault(); search(1); } },
          q,
          h("div.pl-find-filters",
            h("label.pl-find-field", h("span", "Artist"), artistIn, artistList),
            h("label.pl-find-field", h("span", "Genre"), genreIn, genreList),
            h("div.pl-find-field", h("span", "Year"), h("div.pl-find-years", yearFrom, h("span.pl-hint", "–"), yearTo))),
          mineChips, genreChips),
        resultsBar, resultsSlot),
      h("section.pl-cur", curTitle, curSub, curSlot,
        h("p.pl-cur-done", h("a.btn.btn-primary", { href: href("playlist", [String(id)]) }, icon("check"), "Done"))))));
  q.focus();
  loadList();
});
