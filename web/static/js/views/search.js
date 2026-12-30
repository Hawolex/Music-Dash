// Search: the big type-as-you-go field, filters, artist matches and results.
// All state lives in the URL query so a search can be bookmarked or shared.

import { api, isAbort } from "../api.js";
import { debounce, emptyLibrary, emptyState, errorBox, h, icon, longestFitting, mount, skeletonRows } from "../dom.js";
import { ago, khz, num, plural } from "../format.js";
import { isActive, onCleanup, replaceParams, route } from "../router.js";
import { albumTile, artistTile, pager } from "../tiles.js";
import { trackTable } from "../tracktable.js";
import { findCoversButton } from "../findcovers.js";
import { addToPlaylistButton } from "../playlists.js";

const FORMATS = ["mp3", "flac", "m4a"];
const KINDS = [["all", "Everything"], ["album", "Albums"], ["mix", "Singles"]];
const SORTS = [
  ["relevance", "Best match"], ["added", "Recently added"], ["artist", "Artist"],
  ["title", "Title"], ["album", "Album"], ["year", "Year"], ["length", "Length"],
  ["bitrate", "Bitrate"], ["quality", "Sample rate"], ["size", "File size"], ["rating", "Rating"],
];
const ALL_MAX = 1000;   // "Add all to playlist" takes at most this many results
const ALL_PAGE = 200;   // the largest page the search API gives
const ADVANCED = ["genre", "min_bitrate", "sample_rate", "artist", "album", "year_from", "year_to", "len_min", "len_max"];
// Filters that, when set from a link, open the "More filters" panel on arrival.
// Genre is left out: it already shows as a removable chip.
const OPENS_PANEL = ADVANCED.filter((k) => k !== "genre");

let facetsPromise = null;
const facets = () => (facetsPromise ||= api.get("facets").catch(() => null));

route("search", async (view, { params, token }) => {
  const state = Object.fromEntries(params.entries());
  state.page = Number(state.page || 1);

  // ---------------------------------------------------------------- hero field
  const input = h("input.search-input", {
    id: "q", type: "search", autocomplete: "off", spellcheck: "false",
    placeholder: "Search the library", value: state.q || "",
    "aria-describedby": "search-hint",
  });
  const clear = h("button.icon-btn.search-clear", {
    type: "button", "aria-label": "Clear search", hidden: !state.q,
    onclick: () => { input.value = ""; clear.hidden = true; update({ q: "" }); input.focus(); },
  }, icon("x"));

  const field = h("div.search-field",
    h("label.visually-hidden", { for: "q" }, "Search artists, titles and albums"),
    input, clear,
  );
  const hint = h("p.search-hint", { id: "search-hint" }, "Artists, titles and albums. Press / anywhere to jump here.");

  // ---------------------------------------------------------------- filters
  const kindControl = h("div.segmented", { role: "group", "aria-label": "Show" });
  const formatChips = h("div.chip-row", { role: "group", "aria-label": "Formats" });
  const qualityChips = h("div.chip-row", { role: "group", "aria-label": "Quality" });
  const moreBtn = h("button.chip", { type: "button", "aria-expanded": "false", "aria-controls": "filter-panel" });
  const panel = h("div.filter-panel", { id: "filter-panel", hidden: true });
  const activeRow = h("div.active-filters", { "aria-live": "polite" });

  const filterbar = h("div.filterbar", kindControl, h("span.filter-sep", { "aria-hidden": "true" }), formatChips, qualityChips, moreBtn);

  // ---------------------------------------------------------------- results
  const artistStrip = h("section.artist-strip", { "aria-label": "Matching artists" });
  const recentStrip = h("section.recent-strip", { "aria-label": "Recently added" });
  // The first load's placeholder rows sit here, between the strips and the results
  // (which stay empty meanwhile): when the answer comes they go and the strips,
  // heading and rows appear in their place, so nothing on screen is pushed down.
  const loading = h("div.results-loading");
  const resultsHead = h("div.results-head");
  const results = h("div.results", { "aria-live": "polite", "aria-busy": "false" });
  let libraryEmpty = false;   // set once the summary says the library has no tracks
  const pagerSlot = h("div");

  mount(view, h("section.search",
    h("header.search-hero", field, hint, filterbar, panel, activeRow),
    recentStrip, artistStrip, loading, resultsHead, results, pagerSlot,
  ));

  // "/" focuses the field from anywhere.
  const slash = (e) => {
    if (e.key === "/" && !(e.target instanceof Element && e.target.closest("input, textarea, select"))) { e.preventDefault(); input.focus(); input.select(); }
  };
  document.addEventListener("keydown", slash);
  onCleanup(() => document.removeEventListener("keydown", slash));

  // "Did you mean": artists spelt nearly like a search that found nothing; a
  // click searches for that name instead.
  function didYouMean(names) {
    if (!names?.length) return null;
    return h("p.search-suggest", "Did you mean ", ...names.flatMap((name, i) => [
      i ? (i === names.length - 1 ? " or " : ", ") : null,
      h("button.link-btn", { type: "button", onclick: () => { input.value = name; update({ q: name }); } }, name),
    ]), "?");
  }

  // ---------------------------------------------------------------- state
  // True when anything besides the search text narrows the list: a format,
  // lossless, hi-res, a kind other than "all", or one of the advanced filters.
  function hasFilters() {
    return ["ext", "lossless", "hires", "kind", ...ADVANCED].some((k) => state[k] && state[k] !== "all");
  }

  // Apply a change to the search state, write the state to the URL (empty
  // values, page 1 and kind "all" are left out), repaint the filters and
  // search again. Any change goes back to page 1, unless it sets the page
  // itself or `resetPage` is false.
  function update(patch, { resetPage = true } = {}) {
    Object.assign(state, patch);
    if (resetPage && !("page" in patch)) state.page = 1;
    const usp = new URLSearchParams();
    for (const [k, v] of Object.entries(state)) {
      if (v === "" || v === null || v === undefined || v === false) continue;
      if ((k === "page" && Number(v) === 1) || (k === "kind" && v === "all")) continue;
      usp.set(k, String(v));
    }
    replaceParams(usp);
    renderFilters();
    load();
  }

  // Take filters away from outside the "More filters" panel: the open panel
  // is refilled, since its fields would otherwise keep the old values.
  const clearing = (patch) => () => { update(patch); if (!panel.hidden) renderPanel(); };

  // ---------------------------------------------------------------- filter UI
  // Draw the filter bar from the state: the kind buttons, the format and
  // quality chips, the "More filters" button with its count, and the row of
  // removable chips for the active advanced filters with "Clear filters".
  function renderFilters() {
    const kind = state.kind || "all";
    mount(kindControl, KINDS.map(([value, label]) =>
      h("button", { type: "button", "aria-pressed": String(kind === value), onclick: () => update({ kind: value }) }, label)));

    const exts = (state.ext || "").split(",").filter(Boolean);
    mount(formatChips, FORMATS.map((f) => h("button.chip", {
      type: "button", "aria-pressed": String(exts.includes(f)),
      onclick: () => {
        const next = exts.includes(f) ? exts.filter((e) => e !== f) : [...exts, f];
        update({ ext: next.join(",") });
      },
    }, f.toUpperCase())));

    mount(qualityChips,
      h("button.chip", { type: "button", "aria-pressed": String(!!state.lossless), onclick: () => update({ lossless: state.lossless ? "" : "true" }) },
        icon("waveform"), "Lossless"),
      h("button.chip", { type: "button", "aria-pressed": String(!!state.hires), onclick: () => update({ hires: state.hires ? "" : "true" }) },
        icon("sparkle"), "Hi-res"),
    );

    const advancedCount = ADVANCED.filter((k) => state[k]).length;
    mount(moreBtn, icon("sliders-horizontal"), advancedCount ? `More filters (${advancedCount})` : "More filters");
    moreBtn.setAttribute("aria-pressed", String(advancedCount > 0));

    // Removable summary of everything active.
    const chips = [];
    const remove = (patch, label) => chips.push(h("button.chip.chip-remove", {
      type: "button", "aria-label": `Remove filter ${label}`, onclick: clearing(patch),
    }, label, icon("x")));
    if (state.genre) remove({ genre: "" }, `Genre: ${state.genre}`);
    if (state.min_bitrate) remove({ min_bitrate: "" }, `${state.min_bitrate}+ kbps`);
    if (state.sample_rate) remove({ sample_rate: "" }, khz(Number(state.sample_rate)));
    if (state.artist) remove({ artist: "" }, `Artist: ${state.artist}`);
    if (state.album) remove({ album: "" }, `Album: ${state.album}`);
    if (state.year_from || state.year_to) remove({ year_from: "", year_to: "" }, `${state.year_from || "…"}-${state.year_to || "…"}`);
    if (state.len_min || state.len_max) remove({ len_min: "", len_max: "" }, `${state.len_min || 0}-${state.len_max || "∞"} min`);
    if (hasFilters()) {
      chips.push(h("button.text-link.reset-link", {
        type: "button",
        onclick: clearing(Object.fromEntries(["ext", "lossless", "hires", "kind", ...ADVANCED].map((k) => [k, ""]))),
      }, "Clear filters"));
    }
    mount(activeRow, chips);
    activeRow.hidden = !chips.length;
  }

  // Fill the "More filters" panel (genre, minimum bitrate, sample rate, artist
  // folder, album, year and length ranges) with the values in the state. The
  // genre and sample-rate choices and the year hints come from the facets.
  // Called when the panel is opened; a change in a field updates the search.
  async function renderPanel() {
    const f = await facets();
    const rates = f?.sample_rates || [];
    const genres = f?.genres || [];
    const field = (label, control) => h("label.field", h("span", label), control);
    // A number field for state[key]; changing it updates the search.
    const numberInput = (key, attrs) => h("input.input", {
      type: "number", inputmode: "numeric", value: state[key] || "", ...attrs,
      onchange: (e) => update({ [key]: e.target.value }),
    });
    mount(panel,
      h("div.filter-grid",
        field("Genre", h("input.input", {
          type: "text", value: state.genre || "", placeholder: "Any genre", list: "genre-options",
          onchange: (e) => update({ genre: e.target.value.trim() }),
        })),
        h("datalist", { id: "genre-options" },
          genres.map((g) => h("option", { value: g.genre }, `${g.genre} (${num(g.tracks)})`))),
        field("Minimum bitrate", h("select.select", { onchange: (e) => update({ min_bitrate: e.target.value }) },
          [["", "Any"], ["128", "128 kbps"], ["192", "192 kbps"], ["256", "256 kbps"], ["320", "320 kbps"], ["500", "500 kbps (lossless)"], ["1000", "1,000 kbps"]]
            .map(([v, l]) => h("option", { value: v, selected: String(state.min_bitrate || "") === v }, l)))),
        field("Sample rate", h("select.select", { onchange: (e) => update({ sample_rate: e.target.value }) },
          h("option", { value: "" }, "Any"),
          rates.map((r) => h("option", { value: r.value, selected: String(state.sample_rate) === String(r.value) }, `${khz(r.value)} (${num(r.n)})`)))),
        field("Artist folder", h("input.input", {
          type: "text", value: state.artist || "", placeholder: "Exact folder name",
          onchange: (e) => update({ artist: e.target.value.trim() }),
        })),
        field("Album contains", h("input.input", {
          type: "text", value: state.album || "", placeholder: "Part of the album title",
          onchange: (e) => update({ album: e.target.value.trim() }),
        })),
        h("div.field-pair",
          field("Year from", numberInput("year_from", { min: f?.years?.min || 1900, max: 2100, placeholder: String(f?.years?.min || "") })),
          field("to", numberInput("year_to", { min: 1900, max: 2100, placeholder: String(f?.years?.max || "") })),
        ),
        h("div.field-pair",
          field("Length from (min)", numberInput("len_min", { min: 0, step: "0.5", placeholder: "0" })),
          field("to (min)", numberInput("len_max", { min: 0, step: "0.5", placeholder: "Any" })),
        ),
      ),
    );
  }

  moreBtn.addEventListener("click", () => {
    const open = panel.hidden;
    panel.hidden = !open;
    moreBtn.setAttribute("aria-expanded", String(open));
    if (open) renderPanel();
  });
  if (OPENS_PANEL.some((k) => state[k])) { panel.hidden = false; moreBtn.setAttribute("aria-expanded", "true"); renderPanel(); }

  // ---------------------------------------------------------------- loading
  // The state as parameters for the search request: 50 per page, lengths
  // turned from minutes into seconds, and defaults for the sort ("relevance"
  // with search text, else "added") and its direction (descending for dates
  // and numbers, else ascending).
  function requestParams() {
    const p = { ...state, size: 50 };
    if (p.len_min) p.len_min = Number(p.len_min) * 60;
    if (p.len_max) p.len_max = Number(p.len_max) * 60;
    if (!p.sort) p.sort = state.q ? "relevance" : "added";
    if (p.sort === "relevance" && !state.q) p.sort = "added";
    if (!p.dir) p.dir = ["added", "year", "length", "bitrate", "quality", "size", "rating"].includes(p.sort) ? "desc" : "asc";
    return p;
  }

  let loads = 0;   // numbers each load(), so only the latest one clears the placeholders

  // Run the search for the current state and show the result; the artist
  // strip and the "recently added" strip are refreshed alongside. Skeleton
  // rows show when there is no list yet, otherwise the old list is dimmed
  // while loading. A newer search aborts the one in flight (api key "search").
  async function load() {
    const seq = ++loads;
    const p = requestParams();
    showLoading();
    // The artist strip sits above the results: drawn in the same moment as they
    // are, so the list does not jump down when the strip arrives after it.
    const artistsReady = loadArtists();
    loadRecent();

    try {
      const data = await api.get("search", p, "search");
      const drawArtists = await artistsReady;
      if (!isActive(token) || seq !== loads) return;   // a newer search took over meanwhile
      drawArtists?.();
      renderResults(data, p);
    } catch (err) {
      if (isAbort(err) || !isActive(token) || seq !== loads) return;
      mount(artistStrip); artistStrip.hidden = true;
      mount(results, errorBox(err, load));
      mount(resultsHead);
      mount(pagerSlot);
    } finally {
      if (seq === loads) {
        mount(loading);
        results.classList.remove("is-refreshing");
        results.setAttribute("aria-busy", "false");
      }
    }
  }

  // Placeholder rows when there is no list yet (in their own slot, see `loading`),
  // otherwise the old list dimmed until the new one comes.
  function showLoading() {
    results.setAttribute("aria-busy", "true");
    if (!results.firstChild || results.querySelector(".empty, .error-box")) {
      mount(resultsHead); mount(results); mount(pagerSlot);
      mount(loading, skeletonRows(10));
    } else results.classList.add("is-refreshing");
  }

  // Every result of the search that was just shown (its request `p`), read
  // page by page and at most ALL_MAX songs: for "Add all to playlist".
  async function allResults(p, total) {
    const tracks = [];
    for (let page = 1; tracks.length < Math.min(total, ALL_MAX); page++) {
      const r = await api.get("search", { ...p, page, size: ALL_PAGE }, "search-all");
      tracks.push(...r.items);
      if (r.items.length < ALL_PAGE) break;
    }
    return tracks.slice(0, ALL_MAX);
  }

  // Draw the answer: the heading (the count, or "Recently added tracks" when
  // nothing is searched or filtered), the sort select, "Add all to playlist", the find-covers button,
  // the track table and the pager; with no hits, the empty state. `p` is the
  // request that was sent, for the sort that is in effect.
  function renderResults(data, p) {
    const browsing = !state.q && !hasFilters();
    const label = browsing ? "Recently added tracks" : `${num(data.total)} ${data.total === 1 ? "track" : "tracks"}`;

    mount(resultsHead,
      h("h2.results-title", label),
      h("label.sort-control",
        h("span", "Sort by"),
        h("select.select", {
          onchange: (e) => update({ sort: e.target.value, dir: "" }),
        }, SORTS.filter(([v]) => v !== "relevance" || state.q).map(([v, l]) =>
          h("option", { value: v, selected: p.sort === v }, l))),
      ),
    );

    if (!data.items.length) {
      mount(results, libraryEmpty ? emptyLibrary() : emptyState("vinyl-record", "No tracks match",
        hasFilters()
          ? "Try removing a filter, or search for part of a word."
          : "Check the spelling, or search for part of the artist or title.",
        [didYouMean(data.suggest), hasFilters() ? h("button.btn.btn-ghost.btn-small", {
          type: "button",
          onclick: clearing(Object.fromEntries(["ext", "lossless", "hires", "kind", ...ADVANCED].map((k) => [k, ""]))),
        }, "Clear filters") : null]));
      mount(pagerSlot);
      return;
    }

    // A search or a filter is a playlist in the making: all of it in one go
    // (the list's name starts as the search text or the genre).
    if (!browsing) {
      resultsHead.append(addToPlaylistButton(() => allResults(p, data.total), {
        small: true, suggest: state.q || state.genre || state.artist || state.album || "",
        label: data.total > ALL_MAX ? `Add first ${num(ALL_MAX)} to playlist` : "Add all to playlist",
        title: data.total > ALL_MAX
          ? `The first ${num(ALL_MAX)} of these ${num(data.total)} songs, in this order, to a playlist`
          : `All ${num(data.total)} of these songs, on every page, to a playlist`,
      }));
    }
    // Null for non-admins; append() would print that as the word "null".
    const findCovers = findCoversButton(() => data.items.map((t) => t.path), () => results);
    if (findCovers) resultsHead.append(findCovers);
    mount(results, trackTable(data.items, {
      columns: browsing ? ["album", "format", "quality", "added", "length"] : ["album", "year", "format", "quality", "length"],
      sort: p.sort, dir: p.dir,
      onSort: (sort, dir) => update({ sort, dir }),
      caption: label,
    }));
    mount(pagerSlot, pager({
      page: data.page, size: data.size, total: data.total,
      onPage: (page) => { update({ page }, { resetPage: false }); [window, document.getElementById("view")].forEach((el) => el?.scrollTo({ top: 0, behavior: "smooth" })); },
    }));
  }

  // The strip of artists whose name matches the search text (up to 10). Only
  // with two or more characters and no artist filter; otherwise, and when
  // nothing matches or the request fails, the strip is hidden. Fetches only:
  // resolves to the function that draws the strip (null when a newer search
  // took over), which load() calls together with the results.
  async function loadArtists() {
    const hide = () => { mount(artistStrip); artistStrip.hidden = true; };
    const q = (state.q || "").trim();
    if (q.length < 2 || state.artist) return hide;
    try {
      const data = await api.get("artists", { q, size: 10, sort: "tracks" }, "artist-strip");
      return () => {
        artistStrip.hidden = !data.items.length;
        mount(artistStrip,
          h("h2.strip-title", data.total > 10 ? `Artists (${num(data.total)})` : "Artists"),
          h("div.strip-scroll", data.items.map((a) => artistTile(a, { compact: true }))),
        );
      };
    } catch (err) {
      return isAbort(err) ? null : hide;
    }
  }

  let recentLoaded = false;
  // The "New in the crate" strip with the 12 latest additions. Shown only
  // while browsing (no text, no filters, page 1) and fetched once per visit.
  async function loadRecent() {
    const browsing = !state.q && !hasFilters() && state.page === 1;
    recentStrip.hidden = !browsing;
    if (!browsing || recentLoaded) return;
    recentLoaded = true;
    // Hold the strip's place with empty tiles, so the results below do not jump
    // down when the covers arrive.
    mount(recentStrip,
      h("h2.strip-title", "New in the crate"),
      h("div.crate", { "aria-hidden": "true" }, Array.from({ length: 8 }, () => h("div.album-tile",
        h("div.cover.skeleton"), h("span.album-title", "\u00a0", h("br"), "\u00a0"), h("span.album-meta", "\u00a0")))),
    );
    try {
      const items = await api.get("recent", { n: 12 });
      if (!isActive(token)) return;
      mount(recentStrip,
        h("h2.strip-title", "New in the crate"),
        h("div.crate", items.map((r) => albumTile({
          artist: r.artist, dir: r.dir,
          title: r.dir === "Mix" ? r.artist : (r.album || r.dir),
          meta: r.dir === "Mix" ? `${plural(r.tracks, "single")}, ${ago(r.added)}` : `${r.artist}, ${ago(r.added)}`,
          coverSource: r.dir === "Mix" ? { track: r.first_path } : null,
        }))),
      );
    } catch {
      // Fetched again next time: no placeholder tiles left behind.
      mount(recentStrip); recentStrip.hidden = true; recentLoaded = false;
    }
  }

  // ---------------------------------------------------------------- live typing
  const onType = debounce(() => {
    const q = input.value.trim();
    if (q === (state.q || "")) return;
    update({ q });
  }, 220);
  input.addEventListener("input", () => { clear.hidden = !input.value; onType(); });
  input.addEventListener("keydown", (e) => { if (e.key === "Escape" && input.value) { input.value = ""; clear.hidden = true; update({ q: "" }); } });

  // Show the library size in the placeholder once known. A library without
  // tracks turns "No tracks match" into the "No music yet" help (also when
  // that empty result is already on the page).
  api.get("summary").then((s) => {
    if (!s) return;
    // The longest that fits: a small phone with large text gets just "Search".
    input.placeholder = longestFitting(input, [`Search ${num(s.tracks)} tracks`, "Search the library", "Search"]);
    libraryEmpty = s.tracks === 0;
    if (libraryEmpty && results.querySelector(".empty")) mount(results, emptyLibrary());
  }).catch(() => {});

  renderFilters();
  load();
  if (!state.q) requestAnimationFrame(() => input.focus({ preventScroll: true }));
});
