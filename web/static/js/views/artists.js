// Artist index: every artist folder as a portrait grid, filterable and sortable.

import { api, isAbort } from "../api.js";
import { debounce, emptyLibrary, emptyState, errorBox, h, icon, mount } from "../dom.js";
import { num, plural } from "../format.js";
import { isActive, replaceParams, route } from "../router.js";
import { artistTile, pager } from "../tiles.js";

// [value, label, short label for a narrow screen or large text (views.css)]
const SORTS = [["tracks", "Most tracks", "Tracks"], ["gb", "Most space", "Space"], ["albums", "Most albums", "Albums"], ["name", "A to Z", "A–Z"]];

route("artists", async (view, { params, token }) => {
  const state = { q: params.get("q") || "", sort: params.get("sort") || "tracks", page: Number(params.get("page") || 1) };

  const input = h("input.input.filter-input", {
    type: "search", placeholder: "Filter artists", value: state.q, "aria-label": "Filter artists",
  });
  const sortGroup = h("div.segmented", { role: "group", "aria-label": "Sort artists" });
  // A blank line until the answer comes, so the toolbar and grid below keep their place.
  const count = h("p.page-sub", "\u00a0");
  const grid = h("div.artist-grid", { "aria-busy": "true" });
  const pagerSlot = h("div");

  mount(view, h("section.artists-page",
    h("header.page-head",
      h("h1.page-title", "Artists"),
      count,
    ),
    h("div.toolbar", h("div.filter-wrap", icon("magnifying-glass"), input), sortGroup),
    grid, pagerSlot,
  ));

  // Write filter, sort and page into the URL's query (defaults left out)
  // without re-rendering, so a reload or a shared link shows the same list.
  function sync() {
    const usp = new URLSearchParams();
    if (state.q) usp.set("q", state.q);
    if (state.sort !== "tracks") usp.set("sort", state.sort);
    if (state.page > 1) usp.set("page", String(state.page));
    replaceParams(usp);
  }

  // Draw the sort buttons with the active one pressed; picking another goes
  // back to page 1 and reloads the grid.
  function renderSort() {
    mount(sortGroup, SORTS.map(([v, l, short]) => h("button", {
      type: "button", "aria-pressed": String(state.sort === v),
      onclick: () => { state.sort = v; state.page = 1; renderSort(); load(); },
    }, h("span.seg-long", l), h("span.seg-short", short))));
  }

  // Fetch the page of artists for the current filter/sort and paint the count,
  // the grid and the pager. A newer call aborts the one in flight (api key
  // "artists"); an answer that arrives after the page was left is dropped.
  async function load() {
    sync();
    grid.setAttribute("aria-busy", "true");
    if (!grid.firstChild) mount(grid, Array.from({ length: 18 }, () => h("div.artist-skel", h("div.skeleton.round"), h("div.skeleton.line"))));
    try {
      const data = await api.get("artists", { q: state.q, sort: state.sort, page: state.page, size: 60 }, "artists");
      if (!isActive(token)) return;
      count.textContent = state.q ? `${num(data.total)} matching "${state.q}"` : `${plural(data.total, "artist folder")} in the library`;
      if (!data.items.length) {
        // Nothing typed and still nothing: the library itself is empty.
        mount(grid, state.q ? emptyState("microphone-stage", "No artist matches", "Try a shorter part of the name.") : emptyLibrary());
      } else {
        mount(grid, data.items.map((a) => artistTile(a)));
      }
      mount(pagerSlot, pager({
        page: data.page, size: data.size, total: data.total, noun: "artists",
        onPage: (p) => { state.page = p; load(); [window, document.getElementById("view")].forEach((el) => el?.scrollTo({ top: 0, behavior: "smooth" })); },
      }));
    } catch (err) {
      if (!isAbort(err) && isActive(token)) mount(grid, errorBox(err, load));
    } finally {
      grid.setAttribute("aria-busy", "false");
    }
  }

  input.addEventListener("input", debounce(() => { state.q = input.value.trim(); state.page = 1; load(); }, 220));
  renderSort();
  load();
});
