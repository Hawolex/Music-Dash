// Sort: albums found inside download packs and other wrong places, with where
// they belong. Each folder can be moved on its own, or everything at once.
// The server rebuilds the plan itself; the client only names the folders.

import { api, isAbort } from "../api.js";
import { attachMenu } from "../contextmenu.js";
import { confirmBox } from "../dialog.js";
import { debounce, emptyState, errorBox, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { num, plural } from "../format.js";
import { artistHref } from "../player.js";
import { isActive, replaceParams, route } from "../router.js";
import { pager } from "../tiles.js";

const KINDS = [
  ["", "All"],
  ["album", "Albums"],
  ["compilation", "Compilations & mixes"],
  ["singles", "Playlists → singles"],
];
const KIND_LABEL = { album: "Album", compilation: "Compilation", singles: "Singles" };

// Confirm, then ask the server to move folders to where they belong: `body`
// names them ({ sources: [...] } or { all: true }), `what` is the wording for
// the question. Toasts what happened and returns the server's answer, or null
// when the user cancelled or the request failed.
async function applySort(body, what) {
  if (!await confirmBox({ title: `Move ${what}?`, text: "Files are moved, never overwritten; folders left empty are removed.",
    okLabel: "Move" })) return null;
  try {
    const r = await api.post("sort/apply", body);
    toast(`Moved ${plural(r.moved, "file")}` +
      (r.renamed ? ` (${plural(r.renamed, "other version")} kept as "(2)")` : "") +
      (r.removed_duplicates ? `, removed ${plural(r.removed_duplicates, "identical copy", "identical copies")}` : "") +
      (r.skipped ? `, ${num(r.skipped)} skipped (already there)` : "") +
      (r.errors.length ? `, ${r.errors.length} failed` : ""));
    return r;
  } catch (err) {
    toast(err.message);
    return null;
  }
}

// One misplaced folder as a list row: its kind, where it is and where it
// goes, the file count and, when the server allows moving, a Move button;
// plus a right-click menu. `onDone` is called after a successful move.
function row(item, canSort, onDone) {
  const btn = canSort ? h("button.btn.btn-ghost.btn-small", {
    type: "button",
    onclick: async () => {
      btn.disabled = true;
      const r = await applySort({ sources: [item.source] }, `"${item.title || item.source}" (${plural(item.tracks, "file")})`);
      if (r) { li.classList.add("is-done"); onDone(); } else btn.disabled = false;
    },
  }, icon("arrow-bend-down-right"), "Move") : null;
  const li = h("li.sort-row",
    h("span.sort-kind", { dataset: { kind: item.kind } }, KIND_LABEL[item.kind]),
    h("div.sort-paths",
      h("span.sort-from", { title: item.source }, item.source || "(library root)"),
      h("span.sort-to", icon("arrow-right"), " ", item.target),
      item.kind === "singles" && item.examples.length
        ? h("span.sort-ex", item.examples.slice(0, 2).join("  ·  ")) : null,
    ),
    h("span.sort-count.num", plural(item.tracks, "file")),
    btn,
  );
  // Right-click (long-press on touch): move, or look at where it comes from and goes.
  const fromArtist = (item.source || "").split("/")[0];
  const toArtist = (item.target || "").split("/")[0];
  return attachMenu(li, () => [
    btn ? { label: "Move", icon: "arrow-bend-down-right", note: item.target, disabled: btn.disabled || null, onclick: () => btn.click() } : null,
    btn ? { sep: true } : null,
    fromArtist ? { label: "Open the source artist", icon: "microphone-stage", note: fromArtist, onclick: () => { location.hash = artistHref(fromArtist); } } : null,
    toArtist && toArtist !== fromArtist ? { label: "Open the target artist", icon: "microphone-stage", note: toArtist, onclick: () => { location.hash = artistHref(toArtist); } } : null,
    navigator.clipboard ? { label: "Copy source path", icon: "copy", onclick: () => navigator.clipboard.writeText(item.source || "").then(() => toast("Path copied")) } : null,
  ], { title: item.title || item.source || "library root" });
}

route("sort", async (view, { params, token }) => {
  const state = { q: params.get("q") || "", kind: params.get("kind") || "", page: Number(params.get("page") || 1) };

  const summary = h("p.page-sub");
  const input = h("input.input.filter-input", { type: "search", placeholder: "Filter by folder", value: state.q, "aria-label": "Filter folders" });
  const kindSel = h("select.select", { "aria-label": "Kind" },
    KINDS.map(([v, label]) => h("option", { value: v, selected: v === state.kind || null }, label)));
  const allBtn = h("button.btn.btn-primary.btn-small", { type: "button", hidden: true }, icon("magic-wand"), "Sort everything");
  const list = h("ol.sort-list", { "aria-live": "polite" });
  const pagerSlot = h("div");

  mount(view, h("section.sort-page",
    h("header.page-head", h("h1.page-title", "Sort library"), summary),
    h("div.toolbar", h("div.filter-wrap", icon("magnifying-glass"), input), kindSel, allBtn),
    list, pagerSlot,
  ));

  // The indexer picks the moves up a few seconds later; reload after that.
  const reloadSoon = debounce(() => load(), 6000);

  // Fetch the page of the sort plan for the current filter, kind and page
  // (also written to the URL) and paint the summary, the "Sort everything"
  // button, the rows and the pager. A newer call aborts the one in flight
  // (api key "sort").
  async function load() {
    const usp = new URLSearchParams();
    if (state.q) usp.set("q", state.q);
    if (state.kind) usp.set("kind", state.kind);
    if (state.page > 1) usp.set("page", String(state.page));
    replaceParams(usp);
    if (!list.firstChild) mount(list, skeletonRows(8));
    try {
      const data = await api.get("sort/plan", { q: state.q, kind: state.kind, page: state.page, size: 50 }, "sort");
      if (!isActive(token)) return;
      const s = data.summary;
      summary.textContent = s.units
        ? `${plural(s.units, "folder is", "folders are")} not in Artist/Album: ${plural(s.albums, "album")}, ` +
          `${plural(s.compilations, "compilation or mix", "compilations and mixes")} (kept together under Various Artists), ` +
          `${plural(s.singles, "playlist", "playlists")} of singles (to each artist's Mix folder). ${plural(s.files, "file")} in all.` +
          (data.can_sort ? "" : " Moving is off on this server: it needs WEB_MUSIC_MODE=rw and ALLOW_SORT=true in .env.")
        : "Everything is already sorted into Artist/Album.";
      allBtn.hidden = !(data.can_sort && s.units);
      allBtn.onclick = async () => {
        allBtn.disabled = true;
        const r = await applySort({ all: true }, `all ${plural(s.units, "folder")} (${plural(s.files, "file")})`);
        allBtn.disabled = false;
        if (r) reloadSoon();
      };
      if (!data.items.length) {
        mount(list, emptyState("check-circle", state.q || state.kind ? "Nothing matches" : "All sorted",
          state.q || state.kind ? "Try another filter." : "Every album is in its artist's folder."));
        mount(pagerSlot);
        return;
      }
      mount(list, data.items.map((it) => row(it, data.can_sort, reloadSoon)));
      mount(pagerSlot, pager({
        page: data.page, size: data.size, total: data.total, noun: "folders",
        onPage: (p) => { state.page = p; load(); [window, document.getElementById("view")].forEach((el) => el?.scrollTo({ top: 0, behavior: "smooth" })); },
      }));
    } catch (err) {
      if (!isAbort(err) && isActive(token)) mount(list, errorBox(err.message, load));
    }
  }

  input.addEventListener("input", debounce(() => { state.q = input.value.trim(); state.page = 1; load(); }, 220));
  kindSel.addEventListener("change", () => { state.kind = kindSel.value; state.page = 1; load(); });
  load();
});
