// Import: albums from folders outside the library (downloads, CD rips and
// zips uploaded here). Downloads are hard-linked (or copied) so torrents keep
// seeding; rips and uploads are moved. Each folder can be previewed (and its target corrected) before it is
// imported, or several can be imported at once. The server rebuilds every plan
// itself; the client only names the folders (and, for one folder, a target).

import { api, isAbort } from "../api.js";
import { attachMenu } from "../contextmenu.js";
import { confirmBox } from "../dialog.js";
import { debounce, emptyState, errorBox, fillList, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { ago, bytes, num, plural } from "../format.js";
import { isActive, replaceParams, route } from "../router.js";
import { pager } from "../tiles.js";

const STATUSES = [["new", "New"], ["imported", "Imported / in library"], ["skipped", "Skipped"], ["all", "All"]];
const UPLOAD_ACCEPT = ".zip,.mp3,.flac,.m4a,.ogg,.opus,.wav,.aiff,.aif,.wma,.ape,.wv";
const KIND_LABEL = { album: "Album", compilation: "Compilation", singles: "Singles" };
const HOW_LABEL = { tags: "from tags", "folder name": "from folder name", manual: "typed by hand" };
const CHUNK = 10;
// After this long on a cold list, the summary line says that a big folder takes a while.
const SLOW_SCAN_MS = 2500;

/** Send one file to /api/import/upload with upload progress (0..1); resolves to the server's answer. */
function uploadFile(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/import/upload?name=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("X-MD-Upload", "1");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onerror = () => reject(new Error("Upload failed: connection lost."));
    xhr.onload = () => {
      let body = {};
      try { body = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(new Error(typeof body.detail === "string" ? body.detail : `Upload failed (${xhr.status}).`));
    };
    xhr.send(file);
  });
}

/** Segmented control (as on Duplicates): options [[value, label]], calls onPick(value). */
function segmented(options, current, onPick) {
  const el = h("div.seg", { role: "tablist" }, options.map(([v, label]) =>
    h("button.seg-btn", { type: "button", role: "tab", dataset: { value: v }, onclick: () => onPick(v) }, label)));
  el.paint = (value, counts) => el.querySelectorAll(".seg-btn").forEach((b) => {
    b.setAttribute("aria-selected", String(b.dataset.value === value));
    if (counts && counts[b.dataset.value] !== undefined) b.dataset.count = num(counts[b.dataset.value]);
  });
  el.paint(current);
  return el;
}

/** Link to the album a target names; null for singles ("3 artists / Mix"). */
function targetHref(target) {
  if (!target || target.includes(" / ")) return null;
  const [a, ...rest] = target.split("/");
  return rest.length ? `#/album/${encodeURIComponent(a)}/${encodeURIComponent(rest.join("/"))}` : null;
}

/** The target as a link to the album when there is one, else as text. */
function targetLink(target) {
  const href = targetHref(target);
  return href ? h("a.import-link", { href, title: `Open ${target}` }, target) : target;
}

/** Some files of a failed folder did come in (it is then recorded as imported). */
const cameIn = (res) => (res.linked || 0) + (res.copied || 0) + (res.moved || 0) + (res.already || 0) > 0;

/** Why one folder failed, in one short line. */
function failureText(res) {
  return res.error || (res.errors || []).join("; ") || "Import failed.";
}

/** "Linked 12 files, 2 already there" from the counts of one or more imports. */
function describe(t) {
  const parts = [];
  if (t.linked) parts.push(`linked ${plural(t.linked, "file")}`);
  if (t.copied) parts.push(`copied ${plural(t.copied, "file")}`);
  if (t.moved) parts.push(`moved ${plural(t.moved, "file")}`);
  if (t.already) parts.push(`${num(t.already)} already in the library`);
  if (t.renamed) parts.push(`${plural(t.renamed, "other version")} kept as "(2)"`);
  if (t.failed) parts.push(`${plural(t.failed, "folder")} failed`);
  const s = parts.join(", ") || "nothing to do";
  return s[0].toUpperCase() + s.slice(1);
}

/** Ask before an import of `what`; the box spells out what happens to the
 *  files: moved for a "move" source (rips), otherwise hard-linked or copied.
 *  Resolves with true when the user says Import. */
function confirmImport(mode, what) {
  return confirmBox({
    title: `Import ${what}?`,
    text: mode === "move"
      ? "Files are moved into the library (never overwriting); the emptied rip folders are removed."
      : "Files are hard-linked into the library (copied when that is impossible); the downloads stay as they are.",
    okLabel: "Import",
  });
}

/** POST `body` to import/run and return the server's answer ({ results, totals }).
 *  A failed request is toasted and gives null, which callers read as "no answer". */
async function runImport(body) {
  try {
    return await api.post("import/run", body);
  } catch (err) {
    toast(err.message);
    return null;
  }
}

/** Warnings about files an import leaves behind (still downloading, odd extensions). */
function leftoverNotes(p) {
  const out = [];
  if (p.partial) out.push(h("span.import-warn", icon("warning-circle"), ` ${plural(p.partial, "file")} still downloading: wait until the download is finished.`));
  if (p.skipped_count) {
    out.push(h("span.import-warn", icon("warning-circle"),
      ` ${plural(p.skipped_count, "file")} not imported (not recognised as audio): ${p.skipped.join(", ")}${p.skipped_count > p.skipped.length ? ", …" : ""}`));
  }
  return out;
}

/** The lazily loaded preview of one folder, with an editable target. */
function previewBox(source, unit) {
  const box = h("div.import-preview", { hidden: true });
  const input = h("input.input.import-target", { type: "text", placeholder: "Artist/Album", "aria-label": "Target folder" });
  let planned = null;
  let loaded = false;

  box.load = async () => {
    box.hidden = false;
    if (loaded) return;
    mount(box, h("span.import-hint", "Working out where it goes…"));
    try {
      const p = await api.get("import/preview", { source, folder: unit.folder });
      loaded = true;
      const notes = leftoverNotes(p);
      if (!p.target) {
        mount(box, h("span.import-hint", `${p.error || "Could not work out where this goes."} Type it as Artist/Album, then press Import:`),
          input, ...notes);
        return;
      }
      if (p.kind === "singles") {
        mount(box,
          h("span.import-line", h("span.sort-kind", { dataset: { kind: p.kind } }, KIND_LABEL[p.kind]),
            icon("arrow-right"), " ", p.target, h("span.import-hint", ` (${HOW_LABEL[p.how] || p.how})`)),
          p.examples.length ? h("span.sort-ex", p.examples.join("  ·  ")) : null,
          h("span.import-hint", "Or keep it together as one album:"), input, ...notes);
        return;
      }
      planned = p.target;
      input.value = p.target;
      mount(box,
        h("span.import-line", h("span.sort-kind", { dataset: { kind: p.kind } }, KIND_LABEL[p.kind] || p.kind),
          h("span.import-hint", `${plural(p.tracks, "file")}, ${HOW_LABEL[p.how] || p.how}`)),
        input,
        p.examples.length ? h("span.sort-ex", p.examples.join("  ·  ")) : null, ...notes);
    } catch (err) {
      mount(box, h("span.import-hint", err.message));
    }
  };
  /** Open the preview and put the cursor in the target field. */
  box.focusTarget = async () => {
    await box.load();
    input.focus();
  };
  /** A target to send: only when the user typed one that differs from the plan. */
  box.target = () => {
    const v = input.value.trim();
    return loaded && v && v !== planned ? v : null;
  };
  return box;
}

// Selecting: a click anywhere on a row (not on its buttons or preview) toggles it;
// shift-click sets every row between the last clicked one and this one the same way.
function pick(ctx, i, on, shift) {
  const from = shift && ctx.last != null ? Math.min(ctx.last, i) : i;
  const to = shift && ctx.last != null ? Math.max(ctx.last, i) : i;
  for (let k = from; k <= to; k++) {
    const r = ctx.rows[k];
    if (!r || r.check.disabled || r.li?.classList.contains("is-done")) continue;   // just imported: skip
    r.check.checked = on;
    on ? ctx.selected.add(r.unit.folder) : ctx.selected.delete(r.unit.folder);
  }
  ctx.last = i;
  ctx.onSelect();
}

/** The status badge of a row: the outcome of an import this session, else the list status. */
function badgeFor(unit, outcome) {
  if (outcome && !outcome.ok) {
    return h("span.import-badge", { dataset: { status: "failed" }, title: failureText(outcome) }, icon("warning-circle"), " Failed");
  }
  const target = outcome ? outcome.target : unit.status === "imported" ? unit.target : null;
  if (target) {
    const href = targetHref(target);
    return h(href ? "a.import-badge" : "span.import-badge", { href, dataset: { status: "imported" }, title: target },
      icon("check"), " ", target);
  }
  if (unit.status === "library") {
    return unit.library_how === "name"
      ? h("span.import-badge", { dataset: { status: "imported" },
          title: "The library already has an album with this artist and name (another rip); import it anyway if it is a different edition" },
          icon("check"), " Album in library")
      : h("span.import-badge", { dataset: { status: "imported" }, title: "The same files (same size) are already in the library" }, icon("check"), " In library");
  }
  if (unit.status === "skipped") {
    return h("span.import-badge", { dataset: { status: "skipped" }, title: "Hidden from the import list; the files are untouched" }, icon("prohibit"), " Skipped");
  }
  if (unit.linked > 0) {
    return h("span.import-badge", { dataset: { status: "linked" }, title: "Some files have other hard links: maybe already in the library" }, "already linked?");
  }
  return h("span.import-badge", { dataset: { status: "new" } }, "New");
}

/** The line under a folder that says why its import failed, with a way to fix it. */
function failureNote(outcome, box) {
  if (!outcome) return null;
  // Done without copying: the release was in the library already (other tags).
  if (outcome.ok) return outcome.note ? h("span.import-hint", { role: "status" }, icon("check-circle"), " ", outcome.note) : null;
  return h("span.import-error", { role: "status" }, icon("warning-circle"), " ", failureText(outcome), " ",
    outcome.need_target
      ? h("button.text-link", { type: "button", onclick: () => box.focusTarget() }, "Give the target")
      : cameIn(outcome) ? ["Partly imported to ", targetLink(outcome.target), "; press Import again for the rest."] : null);
}

/**
 * One folder of the import list as an <li>: checkbox, name and size line, the
 * note about an earlier outcome, the lazy preview box, the status badge and
 * the Preview and Import buttons (Import only when the server allows it), plus
 * a right-click menu. Import here sends this one folder, with the target typed
 * in the preview when it differs from the plan. The row registers itself in
 * `ctx.rows[i]` and `ctx.byFolder` and gets a `showOutcome(res)` method, so
 * "Import selected" can update it in place.
 */
function row(unit, ctx, i) {
  const done = unit.status === "imported";
  const box = previewBox(ctx.source, unit);
  const check = h("input.import-check", {
    type: "checkbox", "aria-label": `Select ${unit.folder || "loose files"}`,
    checked: ctx.selected.has(unit.folder) || null, disabled: !ctx.canImport || null,
    // The box has already toggled when click fires.
    onclick: (e) => { e.stopPropagation(); pick(ctx, i, check.checked, e.shiftKey); },
  });
  let badge = badgeFor(unit, ctx.outcomes.get(unit.folder));
  let note = failureNote(ctx.outcomes.get(unit.folder), box) || h("span", { hidden: true });
  const previewBtn = h("button.btn.btn-ghost.btn-small", {
    type: "button", onclick: () => (box.hidden || !box.firstChild ? box.load() : (box.hidden = true)),
  }, icon("eye"), "Preview");
  const importBtn = ctx.canImport ? h("button.btn.btn-primary.btn-small", {
    type: "button",
    onclick: async () => {
      const target = box.target();
      const what = `"${unit.folder || "loose files"}" (${plural(unit.files, "file")})` + (target ? ` to ${target}` : "");
      if (!await confirmImport(ctx.mode, what)) return;
      importBtn.disabled = true;
      const r = await runImport({ source: ctx.source, folders: [unit.folder], target });
      importBtn.disabled = false;
      if (!r) return;
      const res = r.results[0];
      li.showOutcome(res);
      ctx.onSelect();
      toast(res.ok ? `${describe(r.totals)} → ${res.target}` : "Import failed: the reason is on the row");
      if (res.ok) ctx.onDone();
      else if (res.need_target) box.focusTarget();
    },
  }, icon("download-simple"), done ? "Again" : "Import") : null;

  // Skip hides a folder from the import list without touching its files (handy for
  // downloads that are already in the library as another edition); Restore undoes it.
  const isSkipped = unit.status === "skipped";
  const canSkip = unit.status !== "imported" && !isSkipped;
  const skipBtn = ctx.canImport && (canSkip || isSkipped) ? h("button.btn.btn-ghost.btn-small", {
    type: "button",
    title: isSkipped ? "Show this folder in the import list again"
      : "Hide this folder from the import list (the files are kept, nothing is deleted)",
    onclick: async () => {
      skipBtn.disabled = true;
      try {
        await api.post(isSkipped ? "import/unskip" : "import/skip", { source: ctx.source, folders: [unit.folder] });
        toast(isSkipped ? "Shown in the import list again" : "Skipped: hidden from the list, files kept");
        ctx.reloadNow();
      } catch (err) {
        toast(err.message);
        skipBtn.disabled = false;
      }
    },
  }, icon(isSkipped ? "arrow-counter-clockwise" : "prohibit"), isSkipped ? "Restore" : "Skip") : null;

  const li = h("li.import-row", {
    onclick: (e) => {
      if (check.disabled || e.target.closest("button, a, input, .import-preview")) return;
      if (e.shiftKey) window.getSelection()?.removeAllRanges();
      pick(ctx, i, !check.checked, e.shiftKey);
    },
  },
    check,
    h("div.import-main",
      h("span.import-folder", { title: unit.folder }, unit.folder || "(loose files)"),
      h("span.import-meta", `${plural(unit.files, "file")} · ${bytes(unit.bytes)} · ${ago(unit.modified)}`),
      note,
      box),
    badge,
    h("div.import-actions", previewBtn, importBtn, skipBtn),
  );
  // Right-click (long-press on touch): the row's buttons plus select and copy.
  attachMenu(li, () => [
    { label: box.hidden || !box.firstChild ? "Preview" : "Hide preview", icon: "eye", onclick: () => previewBtn.click() },
    importBtn ? { label: done ? "Import again" : "Import", icon: "download-simple", note: ctx.mode === "move" ? "moves the files" : "links or copies", onclick: () => importBtn.click() } : null,
    skipBtn ? { label: isSkipped ? "Restore to list" : "Skip", icon: isSkipped ? "arrow-counter-clockwise" : "prohibit", note: isSkipped ? "show it again" : "hide it, keep files", onclick: () => skipBtn.click() } : null,
    { sep: true },
    check.disabled ? null : { label: check.checked ? "Unselect" : "Select", icon: check.checked ? "square" : "check-square", onclick: () => pick(ctx, i, !check.checked, false) },
    navigator.clipboard ? { label: "Copy folder name", icon: "copy", onclick: () => navigator.clipboard.writeText(unit.folder || "").then(() => toast("Folder name copied")) } : null,
  ], { title: unit.folder || "loose files" });
  /** Show the result of an import of this folder (also used by "Import selected"). */
  li.showOutcome = (res) => {
    ctx.outcomes.set(unit.folder, res);
    const nextBadge = badgeFor(unit, res);
    badge.replaceWith(nextBadge);
    badge = nextBadge;
    const nextNote = failureNote(res, box) || h("span", { hidden: true });
    note.replaceWith(nextNote);
    note = nextNote;
    li.classList.toggle("is-done", res.ok);
    li.classList.toggle("is-failed", !res.ok);
    check.checked = false;
    ctx.selected.delete(unit.folder);
  };
  if (ctx.outcomes.get(unit.folder)?.ok === false) li.classList.add("is-failed");
  ctx.rows[i] = { unit, check, li };
  ctx.byFolder.set(unit.folder, li);
  return li;
}

/** The line under the toolbar after "Import selected": short, the details are on the rows. */
function bulkSummary(totals, unanswered, partly) {
  const parts = [`Done: ${plural(totals.imported, "folder")} imported`];
  const files = describe({ ...totals, failed: 0 });
  if (files !== "Nothing to do") parts.push(files.toLowerCase());
  let s = parts.join(", ") + ".";
  if (totals.failed) {
    s += ` ${plural(totals.failed, "folder")} failed`;
    s += unanswered ? ` (${num(unanswered)} got no answer from the server and are still selected).` : ".";
    s += " The reason is shown on each marked row";
    s += partly ? `; ${plural(partly, "folder")} came in partly and moved to Imported / in library.` : ".";
  }
  return s;
}

route("import", async (view, { params, token }) => {
  const state = { source: params.get("source") || "", status: params.get("status") || "new",
    q: params.get("q") || "", page: Number(params.get("page") || 1) };
  if (!STATUSES.some(([v]) => v === state.status)) state.status = "new";
  const selected = new Set();
  // Results of imports made on this page, by folder: rows show them until the page is left.
  const outcomes = new Map();
  // The rows on screen, by folder (replaced by every load).
  let byFolder = new Map();

  const summary = h("p.page-sub", "\u00a0"); // a space holds the line until the count is in
  const progress = h("p.import-progress", { hidden: true, "aria-live": "polite" });
  const list = h("ol.import-list", { "aria-live": "polite" });
  const pagerSlot = h("div");
  // Skeletons and a line of text from the first paint: both requests below can
  // take a while (the list scans the whole downloads folder on the server).
  summary.textContent = "Looking up the import folders…";
  fillList(list, skeletonRows(8));
  mount(view, h("section.import-page",
    h("header.page-head", h("h1.page-title", "Import"), summary), list));

  let info;
  try {
    info = await api.get("import/sources");
  } catch (err) {
    if (!isAbort(err) && isActive(token)) {
      summary.textContent = "";
      fillList(list, errorBox(err, () => location.reload()));
    }
    return;
  }
  if (!isActive(token)) return;
  if (!info.sources.length) {
    summary.textContent = "Bring new albums into the library from a downloads folder or from CD rips.";
    fillList(list, emptyState("download-simple", "No import folders configured",
      "Switch on \"Sort and import\" in Server settings for uploads. For folders, set IMPORT_DIR (finished downloads; files are " +
      "hard-linked so they keep seeding) and/or RIPS_DIR (CD rips; files are moved) in .env, then run docker compose up -d."));
    return;
  }
  if (!info.sources.some((s) => s.key === state.source)) state.source = info.sources[0].key;
  const canImport = info.can_import;

  const sourceTabs = segmented(info.sources.map((s) => [s.key, s.label]), state.source, (v) => {
    state.source = v; state.page = 1; selected.clear(); outcomes.clear(); sourceTabs.paint(v); load();
  });
  const statusTabs = segmented(STATUSES, state.status, (v) => {
    state.status = v; state.page = 1; statusTabs.paint(v); load();
  });
  const input = h("input.input.filter-input", { type: "search", placeholder: "Filter by folder", value: state.q, "aria-label": "Filter folders" });
  const selBtn = h("button.btn.btn-primary.btn-small", { type: "button", hidden: true }, icon("download-simple"), "Import selected");
  const clearBtn = h("button.btn.btn-ghost.btn-small", {
    type: "button", hidden: true, title: "Unselect every folder, also those on other pages",
    onclick: () => { selected.clear(); byFolder.forEach((li) => { li.querySelector(".import-check").checked = false; }); onSelect(); },
  }, "Clear");
  const rescanBtn = h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => load(true) }, icon("arrows-clockwise"), "Rescan");
  // Upload: a zip of an album (or loose audio files) lands in the Uploads source.
  const hasUploads = info.sources.some((s) => s.key === "uploads");
  const picker = h("input", { type: "file", accept: UPLOAD_ACCEPT, multiple: true, hidden: true,
    onchange: () => { const files = [...picker.files]; picker.value = ""; if (files.length) uploadAll(files); } });
  const uploadBtn = hasUploads ? h("button.btn.btn-ghost.btn-small", {
    type: "button", title: "Upload a zip of an album, or audio files; they show up under Uploads and are imported from there",
    onclick: () => picker.click(),
  }, icon("upload-simple"), "Upload") : null;
  /** Bring "Import selected (n)" and Clear in line with the selection: hidden when
   *  it is empty; the tooltip says how many selected folders are not on screen. */
  const onSelect = () => {
    selBtn.hidden = clearBtn.hidden = !selected.size;
    selBtn.lastChild.textContent = `Import selected (${num(selected.size)})`;
    const elsewhere = [...selected].filter((f) => !byFolder.has(f)).length;
    selBtn.title = elsewhere ? `${plural(elsewhere, "selected folder")} not shown here (other page or filter)` : "";
  };

  mount(view, h("section.import-page",
    h("header.page-head", h("h1.page-title", "Import"), summary),
    h("div.toolbar", info.sources.length > 1 ? sourceTabs : null, statusTabs,
      h("div.filter-wrap", icon("magnifying-glass"), input), selBtn, clearBtn, rescanBtn, uploadBtn, picker),
    progress, list, pagerSlot,
  ));

  // The indexer picks new files up a few seconds later; reload after that.
  const reloadSoon = debounce(() => load(), 4000);

  /** Upload the picked files one by one, then show the Uploads source. */
  async function uploadAll(files) {
    const label = uploadBtn.lastChild;
    uploadBtn.disabled = true;
    let folders = 0;
    try {
      for (let i = 0; i < files.length; i++) {
        const f = files[i];
        const prefix = files.length > 1 ? `${i + 1}/${files.length} ` : "";
        label.textContent = `${prefix}Uploading ${f.name}…`;
        try {
          const r = await uploadFile(f, (p) => { label.textContent = `${prefix}${Math.round(p * 100)} % of ${f.name}`; });
          folders++;
          toast(`${f.name}: ${plural(r.files, "file")} in Uploads/${r.folder}` + (r.skipped ? ` (${num(r.skipped)} skipped)` : ""));
        } catch (err) {
          toast(`${f.name}: ${err.message}`);
        }
      }
    } finally {
      label.textContent = "Upload";
      uploadBtn.disabled = false;
    }
    if (!folders || !isActive(token)) return;
    state.source = "uploads"; state.status = "new"; state.page = 1;
    selected.clear(); outcomes.clear();
    sourceTabs.paint("uploads"); statusTabs.paint("new");
    load(true);
  }
  const current = () => info.sources.find((s) => s.key === state.source);

  // Folders go in chunks so the progress line moves; each result is shown on its
  // row at once, and every handled folder is unselected (failed ones are marked).
  selBtn.onclick = async () => {
    const folders = [...selected];
    if (!await confirmImport(current().mode, plural(folders.length, "folder"))) return;
    selBtn.disabled = rescanBtn.disabled = clearBtn.disabled = true;
    progress.hidden = false;
    const totals = { linked: 0, copied: 0, moved: 0, already: 0, renamed: 0, failed: 0, imported: 0 };
    let unanswered = 0;
    let partly = 0;
    for (let i = 0; i < folders.length; i += CHUNK) {
      progress.textContent = `Importing… ${num(i)} of ${plural(folders.length, "folder")} done`;
      const chunk = folders.slice(i, i + CHUNK);
      const r = await runImport({ source: state.source, folders: chunk });
      if (!r) { unanswered += chunk.length; continue; }   // left selected, to try again
      for (const k of Object.keys(totals)) totals[k] += r.totals[k] || 0;
      for (const res of r.results) {
        selected.delete(res.folder);
        outcomes.set(res.folder, res);
        byFolder.get(res.folder)?.showOutcome(res);
        if (!res.ok && cameIn(res)) partly += 1;
      }
      onSelect();
    }
    totals.failed += unanswered;
    progress.textContent = bulkSummary(totals, unanswered, partly);
    toast(totals.failed ? `${plural(totals.failed, "folder")} failed` : describe(totals));
    selBtn.disabled = rescanBtn.disabled = clearBtn.disabled = false;
    onSelect();
    reloadSoon();
  };

  /**
   * Fetch the page of folders for the current source, status, filter and page
   * (also written to the URL) and paint the summary line, the tab counts, the
   * rows and the pager. `fresh` is passed on to the server, which then scans
   * the source again instead of answering from its cache (Rescan, after an
   * upload). A newer call aborts the one in flight (api key "import").
   */
  async function load(fresh = false) {
    const usp = new URLSearchParams();
    if (state.source !== info.sources[0].key) usp.set("source", state.source);
    if (state.status !== "new") usp.set("status", state.status);
    if (state.q) usp.set("q", state.q);
    if (state.page > 1) usp.set("page", String(state.page));
    replaceParams(usp);
    // A cold list (first visit, Rescan, or the server's one-minute cache gone)
    // scans every folder of the source: show skeletons and say what is going on,
    // with a second line when it takes long, so it does not look stuck.
    const cold = !list.querySelector(".import-row, .empty, .error-box") || fresh;
    let slowTimer = null;
    if (cold) {
      fillList(list, skeletonRows(8));
      summary.textContent = `Scanning ${current().host_dir} for folders with music…`;
      slowTimer = setTimeout(() => {
        if (isActive(token)) summary.textContent += " A large downloads folder takes a while; the result is kept for a minute.";
      }, SLOW_SCAN_MS);
    }
    try {
      const data = await api.get("import/list",
        { source: state.source, status: state.status, q: state.q, page: state.page, size: 50, fresh }, "import");
      clearTimeout(slowTimer);
      if (!isActive(token)) return;
      const s = data.summary, src = current();
      statusTabs.paint(state.status, { new: s.new, imported: s.imported, skipped: s.skipped, all: s.total });
      summary.textContent = `${src.host_dir}: ${plural(s.total, "folder")} with music, ${num(s.new)} not imported yet. ` +
        (src.mode === "move" ? "Rips are moved into the library."
          : src.can_link === false ? "Downloads are copied (they keep seeding): hard links are impossible between the import folder and the library as they are mounted, so every import takes extra disk space."
          : "Downloads are hard-linked (or copied), so they keep seeding.") +
        (canImport ? "" : " Importing is switched off: an admin can switch on \"Sort and import\" in Server settings.");
      if (!data.items.length) {
        byFolder = new Map();
        onSelect();
        const filtered = state.q || state.status !== "new";
        fillList(list, state.status === "skipped" && !state.q
          ? emptyState("prohibit", "Nothing skipped", "Use Skip on a folder to hide it from the list without deleting it.")
          : emptyState("check-circle", filtered ? "Nothing matches" : "Nothing new",
            filtered ? "Try another filter." : `Every folder in ${src.host_dir} has been imported.`));
        mount(pagerSlot);
        return;
      }
      byFolder = new Map();
      const ctx = { source: state.source, mode: src.mode, canImport, selected, outcomes, byFolder,
        onSelect, onDone: reloadSoon, reloadNow: () => load(), rows: [], last: null };
      fillList(list, data.items.map((u, i) => row(u, ctx, i)));
      onSelect();
      mount(pagerSlot, pager({
        page: data.page, size: data.size, total: data.total, noun: "folders",
        onPage: (p) => { state.page = p; load(); [window, document.getElementById("view")].forEach((el) => el?.scrollTo({ top: 0, behavior: "smooth" })); },
      }));
    } catch (err) {
      clearTimeout(slowTimer);
      if (!isAbort(err) && isActive(token)) {
        if (cold) summary.textContent = "";
        fillList(list, errorBox(err, () => load(fresh)));
      }
    }
  }

  input.addEventListener("input", debounce(() => { state.q = input.value.trim(); state.page = 1; load(); }, 220));
  load();
});
