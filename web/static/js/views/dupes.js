// Duplicates: songs that exist more than once (same normalised artist + title).
// Copies are ranked by quality; the best one is marked as the one to keep.
// When an admin has switched deleting on (Server settings), the extra copies can be deleted,
// per song or all at once; the server re-ranks and always keeps the best copy.

import { api, isAbort } from "../api.js";
import { attachMenu } from "../contextmenu.js";
import { confirmBox } from "../dialog.js";
import { coverUrl, debounce, emptyState, errorBox, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { bytes, clock, num, plural, quality } from "../format.js";
import { albumHref, artistHref, current, isPlaying, onChange, playOrToggle } from "../player.js";
import { isActive, onCleanup, replaceParams, route } from "../router.js";
import { pager } from "../tiles.js";
import { formatBadge } from "../tracktable.js";

/**
 * One copy (`group.items[i]`) of a duplicated song as a list row: play button
 * with cover, where the file lives, format and quality, size and length, plus
 * a right-click menu. In "same song" mode the first copy is the best one and
 * is marked as the one to keep; in `versions` mode no copy is "best" and each
 * row gets its own delete button when the server allows deleting.
 */
function copyRow(group, i, { versions = false, canDelete = false } = {}) {
  const c = group.items[i];
  const best = i === 0 && !versions;
  const folder = c.album_dir === "Mix" ? "Singles" : c.album || c.album_dir;
  /** Delete this one copy; the server re-ranks and always keeps the best copy of a song. */
  const deleteThis = async (btn) => {
    if (!await confirmBox({ title: `Delete this copy of "${c.title}"?`, text: `${c.path}\n\nA deleted file cannot be restored.`,
      okLabel: "Delete", danger: true })) return;
    if (btn) btn.disabled = true;
    try {
      const r = await api.post("duplicates/delete", { paths: [c.path] });
      if (r.deleted) { li.classList.add("is-cleaned"); toast(`Deleted, freed ${bytes(r.freed_bytes)}`); }
      else { toast(r.errors[0] || "Not deleted"); if (btn) btn.disabled = false; }
    } catch (err) { toast(err.message); if (btn) btn.disabled = false; }
  };
  const li = h(`li.copy${best ? ".is-best" : ""}`, { dataset: { path: c.path } },
    h("button.copy-play", { type: "button", "aria-label": `Play copy ${i + 1} of ${c.title}`, onclick: () => playOrToggle(group.items, i) },
      h("img", { src: coverUrl({ track: c.path }, 64), alt: "", loading: "lazy", width: 40, height: 40 }),
      h("span.thumb-play", icon("play", "fill"))),
    h("div.copy-main",
      h("span.copy-where", h("a", { href: artistHref(c.folder_artist) }, c.folder_artist), " / ", folder),
      h("span.copy-file", { title: c.path }, c.filename),
    ),
    h("div.copy-tech", formatBadge(c), h("span.quality-tag", quality(c))),
    h("span.copy-size.num", bytes(c.size_bytes)),
    h("span.copy-len.num", clock(c.length_s)),
    versions && canDelete
      ? h("button.btn.btn-ghost.btn-small.copy-delete", {
          type: "button", title: "Delete this copy",
          onclick: (ev) => deleteThis(ev.currentTarget),
        }, icon("trash"))
      : best ? h("span.keep", icon("check-circle", "fill"), "Best copy") : h("span.keep.is-muted", ""),
  );
  // Right-click (long-press on touch): play, go to where it lives, delete this copy.
  return attachMenu(li, () => [
    { label: "Play", icon: "play", iconWeight: "fill", onclick: () => playOrToggle(group.items, i) },
    { sep: true },
    { label: "Go to artist", icon: "microphone-stage", note: c.folder_artist, onclick: () => { location.hash = artistHref(c.folder_artist); } },
    c.album_dir && c.album_dir !== "Mix" ? { label: "Go to album", icon: "vinyl-record", note: c.album || c.album_dir, onclick: () => { location.hash = albumHref(c); } } : null,
    navigator.clipboard ? { label: "Copy file path", icon: "copy", onclick: () => navigator.clipboard.writeText(c.path).then(() => toast("Path copied")) } : null,
    canDelete && !best ? { sep: true } : null,
    canDelete && !best ? { label: "Delete this copy", icon: "trash", note: bytes(c.size_bytes), onclick: () => deleteThis(null) } : null,
  ], { title: `${c.title} · ${c.filename}` });
}

/**
 * Confirm, then ask the server to delete extra copies: `body` says which
 * ({ all: true } or { groups: [...] }), `what` is the wording for the question.
 * Toasts the outcome and returns the server's answer, or null when the user
 * cancelled or the request failed.
 */
async function deleteExtras(body, what) {
  if (!await confirmBox({ title: `Delete ${what}?`, text: "The best copy of each song is kept. Deleted files cannot be restored.",
    okLabel: "Delete", danger: true })) return null;
  try {
    const r = await api.post("duplicates/delete", body);
    const msg = `Deleted ${plural(r.deleted, "file")}, freed ${bytes(r.freed_bytes)}` +
      (r.errors.length ? ` (${r.errors.length} failed)` : "");
    toast(msg);
    return r;
  } catch (err) {
    toast(err.message);
    return null;
  }
}

route("duplicates", async (view, { params, token }) => {
  const state = { q: params.get("q") || "", page: Number(params.get("page") || 1),
    mode: params.get("mode") === "versions" ? "versions" : "same" };
  const tabs = h("div.seg", { role: "tablist" },
    [["same", "Same song"], ["versions", "Other versions"]].map(([m, label]) =>
      h("button.seg-btn", { type: "button", role: "tab", dataset: { mode: m },
        onclick: () => { state.mode = m; state.page = 1; paintTabs(); load(); } }, label)));
  // Mark the tab of the current mode as selected; when `counts` ({ same,
  // versions }) is given, also put each mode's number of groups on its tab.
  const paintTabs = (counts) => tabs.querySelectorAll(".seg-btn").forEach((b) => {
    b.setAttribute("aria-selected", String(b.dataset.mode === state.mode));
    if (counts && counts[b.dataset.mode] !== undefined) b.dataset.count = num(counts[b.dataset.mode]);
  });
  paintTabs();

  const summary = h("p.page-sub", "\u00a0"); // a space holds the line until the count is in
  const input = h("input.input.filter-input", { type: "search", placeholder: "Filter by artist or title", value: state.q, "aria-label": "Filter duplicates", maxlength: 200 });
  const list = h("div.dupe-list", { "aria-live": "polite" });
  const pagerSlot = h("div");
  const allBtn = h("button.btn.btn-ghost.btn-small.dupe-delete-all", { type: "button", hidden: true },
    icon("trash"), "Delete all extra copies");

  mount(view, h("section.dupes-page",
    h("header.page-head", h("h1.page-title", "Duplicates"), summary),
    h("div.toolbar", tabs, h("div.filter-wrap", icon("magnifying-glass"), input), allBtn),
    list, pagerSlot,
  ));

  // Highlight the row of the track the player is on and show the equaliser
  // instead of the play icon while it plays. Runs on every player change.
  const mark = () => {
    const cur = current();
    list.querySelectorAll(".copy").forEach((li) => {
      const on = !!cur && li.dataset.path === cur.path;
      li.classList.toggle("is-current", on);
      li.querySelector(".thumb-play").replaceChildren(on && isPlaying() ? h("span.eq", h("span"), h("span"), h("span")) : icon("play", "fill"));
    });
  };
  onCleanup(onChange(mark));

  // Fetch the page of duplicate groups for the current mode, filter and page
  // (also written to the URL) and paint everything from the answer: tab
  // counts, summary line, the "Delete all extra copies" button, the groups and
  // the pager. A newer call aborts the one in flight (api key "dupes").
  async function load() {
    const usp = new URLSearchParams();
    if (state.q) usp.set("q", state.q);
    if (state.page > 1) usp.set("page", String(state.page));
    if (state.mode === "versions") usp.set("mode", "versions");
    replaceParams(usp);
    if (!list.firstChild) mount(list, skeletonRows(8));
    try {
      const data = await api.get("duplicates", { q: state.q, mode: state.mode, page: state.page, size: 30 }, "dupes");
      if (!isActive(token)) return;
      const s = data.summary;
      const versions = data.mode === "versions";
      paintTabs(versions ? { versions: s.groups, same: data.other_groups } : { same: s.groups, versions: data.other_groups });
      allBtn.hidden = versions || !(data.can_delete && s.extra_copies);
      allBtn.onclick = async () => {
        allBtn.disabled = true;
        const r = await deleteExtras({ all: true }, `all ${plural(s.extra_copies, "extra copy", "extra copies")} (${bytes(s.reclaimable_bytes)})`);
        allBtn.disabled = false;
        // The indexer drops deleted files from the catalogue a few seconds later.
        if (r) setTimeout(load, 8000);
      };
      summary.textContent = versions
        ? (s.groups ? `${plural(s.groups, "song has", "songs have")} versions of different length (remix, live, edit…). Delete only the copies you don't want.` : "No songs with several versions.")
        : s.groups
        ? `${plural(s.groups, "song exists", "songs exist")} more than once. Removing the ${plural(s.extra_copies, "extra copy", "extra copies")} would free ${bytes(s.reclaimable_bytes)}.`
        : data.other_groups
        ? `Every song exists only once. ${plural(data.other_groups, "song has", "songs have")} other versions (remix, live, edit…) under Other versions.`
        : "Every song exists only once.";

      if (!data.items.length) {
        mount(list, state.q
          ? emptyState("magnifying-glass", "No duplicates match", "Try another part of the artist or title.")
          : emptyState("check-circle", "No duplicates", "Every song in the library exists only once."));
        mount(pagerSlot);
        return;
      }
      mount(list, data.items.map((g) => h("section.dupe-group",
        h("header.dupe-head",
          h("h2.dupe-title", g.items[0]?.title || g.song_key),
          h("p.dupe-meta", g.items[0]?.artist || g.norm_artist, h("span.dupe-count", `${g.copies} ${versions ? "versions" : "copies"}`),
            g.reclaimable ? h("span.dupe-free", `${bytes(g.reclaimable)} to free`) : null,
            data.can_delete && !versions ? h("button.btn.btn-ghost.btn-small.dupe-delete", {
              type: "button",
              onclick: async (ev) => {
                const btn = ev.currentTarget;
                btn.disabled = true;
                const r = await deleteExtras({ groups: [[g.norm_artist, g.song_key]] },
                  `${g.copies - 1} extra ${g.copies - 1 === 1 ? "copy" : "copies"} of "${g.items[0]?.title || g.song_key}"`);
                if (r) btn.closest(".dupe-group")?.classList.add("is-cleaned");
                else btn.disabled = false;
              },
            }, icon("trash"), "Keep best, delete rest") : null),
        ),
        h("ol.copies", g.items.map((_, i) => copyRow(g, i, { versions, canDelete: data.can_delete }))),
      )));
      mark();
      mount(pagerSlot, pager({
        page: data.page, size: data.size, total: data.total, noun: "songs",
        onPage: (p) => { state.page = p; load(); [window, document.getElementById("view")].forEach((el) => el?.scrollTo({ top: 0, behavior: "smooth" })); },
      }));
    } catch (err) {
      if (!isAbort(err) && isActive(token)) mount(list, errorBox(err, load));
    }
  }

  input.addEventListener("input", debounce(() => { state.q = input.value.trim(); state.page = 1; load(); }, 220));
  load();
});
