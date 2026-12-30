// Playlists: "#/playlists" lists them (create, rename, share, delete, iPod on/off);
// "#/playlist/<id>" shows one in order (play, shuffle, remove, reorder by drag
// or with the arrow buttons, M3U download). Lists shared with me show up here
// too, marked "Shared by"; on those I may change the songs and leave, but only
// the owner renames, shares or deletes them (playlistshare.js). A smart list
// fills itself from rules (smartlist.js): its owner changes the rules, nobody
// changes its songs by hand.

import { api } from "../api.js";
import { askText, confirmBox } from "../dialog.js";
import { emptyState, errorBox, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { bytes, duration, num, plural } from "../format.js";
import { playQueue } from "../player.js";
import * as devices from "../ipod/devices.js";
import { pickMenu } from "../ipod/pickmenu.js";
import { addPaths, changed, createPlaylist, loadPlaylists, onPlaylistsChange } from "../playlists.js";
import { attachMenu } from "../contextmenu.js";
import { rememberRemoval, undoOnKey } from "../plundo.js";
import { enqueue, playNext } from "../player.js";
import { href, isActive, onCleanup, route } from "../router.js";
import { trackTable } from "../tracktable.js";
import { isMember, isShared, leave, namesOf, shareBox, sharedLine } from "./playlistshare.js";
import { isSmart, rulesLine, smartBox } from "./smartlist.js";

const facts = (p) => [plural(p.tracks, "song"), p.seconds ? duration(p.seconds) : null].filter(Boolean).join(" · ");

/** A shuffled copy of the list (Fisher-Yates); the list itself is left as it is. */
function shuffle(list) {
  const a = list.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

/** Ask for a new name and save it. Resolves to true when the playlist was
 *  renamed, false when the box was cancelled, left empty or unchanged;
 *  a server error is thrown to the caller. */
async function rename(p) {
  const name = await askText({ title: "Rename the playlist", value: p.name, okLabel: "Rename" });
  if (!name || name === p.name) return false;
  await api.patch(`playlists/${p.id}`, { name });
  changed();
  return true;
}

/** Make "Name (copy)" with the same songs in the same order. */
async function duplicate(p) {
  const name = await askText({ title: "Copy the playlist", text: "Name of the copy:", value: `${p.name} (copy)`, okLabel: "Make the copy" });
  if (!name) return;
  const full = await api.get(`playlists/${p.id}`);
  const copy = await createPlaylist(name);
  const paths = full.tracks.map((t) => t.path);
  if (paths.length) await addPaths(copy.id, paths);
  toast(`${name}: ${plural(paths.length, "song")}`);
}

/** "Import M3U": a file picker; the server matches the entries to library songs. */
function importButton() {
  const file = h("input", { type: "file", accept: ".m3u,.m3u8,audio/x-mpegurl,audio/mpegurl", hidden: true });
  file.addEventListener("change", async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    try {
      const text = await f.text();
      const r = await api.post("playlists/import", { name: f.name.replace(/\.m3u8?$/i, ""), text });
      changed();
      toast(`${r.name}: ${plural(r.added, "song")} added` + (r.unknown_total ? `, ${num(r.unknown_total)} not in the library` : ""));
      if (r.unknown_total) console.info("Not in the library:", r.unknown.map((u) => u.label || u.path));
      location.hash = href("playlist", [String(r.id)]);
    } catch (err) {
      toast(err.message);
    }
  });
  return h("span", file, h("button.btn.btn-ghost", { type: "button", title: "Make a playlist from an .m3u file (songs matched by path, else by artist and title)",
    onclick: () => file.click() }, icon("upload-simple"), "Import M3U"));
}

/** Menu item "Which iPods" of a synced playlist, for a server that knows the
 *  iPods in `list`: a panel with "All iPods" and one row per iPod, ticked where
 *  the list goes now. A click switches that iPod on or off (or goes back to
 *  all) and saves it. */
function whichIpodsItem(p, list) {
  const chosen = p.devices || [];
  // Save the new choice (an empty one means every iPod) and say where the list goes now.
  const aim = async (next) => {
    try {
      const r = await api.patch(`playlists/${p.id}`, { devices: next });
      p.devices = r.devices || [];
      changed();
      toast(p.devices.length ? `${p.name} goes to ${p.devices.map((g) => devices.nameOf(g, list)).join(", ")}` : `${p.name} goes to every iPod`);
    } catch (err) {
      toast(err.message);
    }
  };
  return { label: "Which iPods", icon: "device-mobile-speaker",
    note: chosen.length ? chosen.map((g) => devices.nameOf(g, list)).join(", ") : "all",
    submenu: () => [
      { label: "All iPods", icon: chosen.length ? "device-mobile-speaker" : "check", disabled: !chosen.length || null, onclick: () => aim([]) },
      { sep: true },
      ...list.map((d) => {
        const on = chosen.includes(d.guid);
        return { label: d.name, note: d.user || "", icon: on ? "check" : "device-mobile-speaker",
          onclick: () => aim(on ? chosen.filter((g) => g !== d.guid) : [...chosen, d.guid]) };
      }),
    ] };
}

/** Right-click (long-press) menu of a playlist row: play, queue, edit, rename,
 *  share, duplicate, iPod sync (and, with several known iPods, which of them),
 *  download, delete (leave, for a list someone shared with me; no rename there). `reload` is called after a rename or a delete (pages
 *  that listen to onPlaylistsChange can leave it out). Also used for the
 *  playlist rows on the profile page. */
export async function rowMenu(p, reload = () => {}) {
  const tracks = async () => (await api.get(`playlists/${p.id}`)).tracks;
  const guard = (fn) => async () => { try { await fn(); } catch (err) { toast(err.message); } };
  const known = await devices.known().then((r) => r.devices || []).catch(() => []);
  return [
    { label: "Play", icon: "play", iconWeight: "fill", onclick: guard(async () => playQueue(await tracks(), 0)) },
    { label: "Shuffle", icon: "shuffle", onclick: guard(async () => playQueue(shuffle(await tracks()), 0)) },
    { label: "Play next", icon: "skip-forward", onclick: guard(async () => { const t = await tracks(); playNext(t); toast(`${plural(t.length, "song")} up next`); }) },
    { label: "Play later", icon: "list-plus", note: "end of the play queue", onclick: guard(async () => { const t = await tracks(); enqueue(t); toast(`${plural(t.length, "song")} added to the play queue`); }) },
    { sep: true },
    isSmart(p) ? (p.mine ? { label: "Edit rules", icon: "sliders-horizontal", note: "smart playlist", onclick: guard(async () => { if (await smartBox(p)) reload(); }) } : null)
      : p.can_edit ? { label: "Edit songs", icon: "list-plus", onclick: () => { location.hash = href("playlist-edit", [String(p.id)]); } } : null,
    p.mine ? { label: "Rename", icon: "pencil-simple", onclick: guard(async () => { if (await rename(p)) reload(); }) } : null,
    { label: "Share", icon: "share-network", note: sharedLine(p) || "", onclick: () => shareBox(p) },
    { label: "Duplicate", icon: "copy", onclick: guard(() => duplicate(p)) },
    !p.can_edit ? null : { label: p.ipod ? "Stop syncing to the iPod" : "Sync to the iPod", icon: "device-mobile-speaker", iconWeight: p.ipod ? "fill" : "light",
      onclick: guard(async () => { await api.patch(`playlists/${p.id}`, { ipod: !p.ipod }); changed(); toast(!p.ipod ? `${p.name} will be synced to the iPod` : `${p.name} is removed from the iPod on the next sync`); }) },
    p.can_edit && p.ipod && known.length > 1 ? whichIpodsItem(p, known) : null,
    { label: "Download M3U", icon: "download-simple", onclick: () => { location.href = `/api/playlists/${p.id}.m3u`; } },
    { sep: true },
    p.mine ? { label: "Delete", icon: "trash", onclick: guard(async () => { if (await remove(p)) reload(); }) }
      : !isMember(p) ? null : { label: "Leave", icon: "sign-out", note: `${p.owner} keeps it`, onclick: guard(async () => { if (await leave(p)) reload(); }) },
  ];
}

/** Delete the playlist after a confirm. Resolves to true when it was deleted,
 *  false when the user said no; a server error is thrown to the caller. */
async function remove(p) {
  const sure = await confirmBox({
    title: `Delete the playlist "${p.name}"?`,
    text: "The songs stay in the library." + (p.ipod ? " The list is removed from the iPod on the next sync." : "")
      + (p.members?.length ? ` It is gone for ${namesOf(p.members)} too.` : ""),
    okLabel: "Delete", danger: true,
  });
  if (!sure) return false;
  await api.del(`playlists/${p.id}`, {});
  changed();
  return true;
}

/**
 * "Sync to iPod" switch for one playlist. When this server knows several iPods,
 * a second control says which of them the list goes to (all, or a choice).
 */
function ipodToggle(p, after = () => {}) {
  const box = h("input.pl-ipod-check", { type: "checkbox", "aria-label": `Sync ${p.name} to the iPod` });
  box.checked = !!p.ipod;
  box.addEventListener("change", async () => {
    try {
      await api.patch(`playlists/${p.id}`, { ipod: box.checked });
      p.ipod = box.checked;
      changed();
      toast(box.checked ? `${p.name} will be synced to the iPod` : `${p.name} is removed from the iPod on the next sync`);
      after();
    } catch (err) {
      box.checked = !box.checked;
      toast(err.message);
    }
  });
  const wrap = h("span.pl-ipod-wrap",
    h("label.pl-ipod", { title: "Copy this playlist (and its songs) to the iPod on the next sync" },
      box, icon("device-mobile-speaker"), h("span", "iPod")));
  devices.known().then(({ devices: list }) => {
    if (list.length < 2) return;
    const btn = h("button.pl-ipod-target", { type: "button", title: "Which iPods this playlist goes to" });
    const paint = () => {
      btn.textContent = p.devices?.length ? `for ${p.devices.map((g) => devices.nameOf(g, list)).join(", ")}` : "for all iPods";
    };
    // The rows that carry a tick: the chosen iPods, or "All iPods" when none is chosen.
    const ticked = () => (p.devices?.length ? p.devices : ["all"]);
    // Save a pick (one iPod on or off, or back to all). The menu stays up with the
    // new ticks, so several iPods take one visit; "All iPods" or an error closes it.
    const pick = async (picked) => {
      const chosen = p.devices || [];
      const next = picked === "all" ? [] : chosen.includes(picked) ? chosen.filter((g) => g !== picked) : [...chosen, picked];
      try {
        const r = await api.patch(`playlists/${p.id}`, { devices: next });
        p.devices = r.devices || [];
        paint();
        changed();
        after();
      } catch (err) {
        toast(err.message);
        return null;
      }
      return picked === "all" ? null : ticked();
    };
    btn.onclick = () => {
      const on = ticked();
      pickMenu(btn, [
        { value: "all", label: "All iPods", checked: on.includes("all"), icon: "device-mobile-speaker" },
        ...list.map((d) => ({ value: d.guid, label: d.name, note: d.user || "", checked: on.includes(d.guid), icon: "device-mobile-speaker" })),
      ], { title: "Sync this playlist to", onPick: pick });
    };
    paint();
    wrap.append(btn);
  }).catch(() => {});
  return wrap;
}

// ---------------------------------------------------------------- all playlists

route("playlists", async (view, { token }) => {
  document.title = "Playlists · Music Dash";
  const head = h("header.page-head",
    h("h1.page-title", "Playlists"),
    h("p.page-sub", "Make lists from any song, album or artist with \"Add to playlist\". " +
      "Lists with iPod switched on are copied to the iPod as playlists on the next sync."));
  const slot = h("div", skeletonRows(5));
  const name = h("input.input.pl-new-name", { type: "text", placeholder: "New playlist name", "aria-label": "New playlist name", maxlength: 200 });
  const form = h("form.toolbar.pl-new", {
    onsubmit: async (ev) => {
      ev.preventDefault();
      const n = name.value.trim();
      if (!n) { name.focus(); return; }
      try {
        await api.post("playlists", { name: n });
        name.value = "";
        changed();
      } catch (err) {
        toast(err.message);
      }
    },
  }, name, h("button.btn.btn-primary", { type: "submit" }, icon("plus"), "New playlist"),
  h("button.btn.btn-ghost", { type: "button", title: "A list that fills itself: by genre, year, stars, what you play", onclick: async () => {
    try {
      const made = await smartBox();
      if (made) location.hash = href("playlist", [String(made.id)]);
    } catch (err) { toast(err.message); }
  } }, icon("sparkle"), "Smart playlist"), importButton());
  mount(view, h("section.pl-page", head, form, slot));

  // Fetch all playlists (never from the cache) and draw one row per list: link
  // to it, song count and length, iPod switch, edit / rename / delete buttons
  // and the right-click menu. Runs again whenever a playlist changes.
  async function load() {
    let lists;
    try {
      lists = await loadPlaylists({ force: true });
    } catch (err) {
      if (isActive(token)) mount(slot, errorBox(err, load));
      return;
    }
    if (!isActive(token)) return;
    if (!lists.length) {
      mount(slot, emptyState("playlist", "No playlists yet",
        "Give a new playlist a name above, or use \"Add to playlist\" on an album, an artist or a song."));
      return;
    }
    mount(slot, h("ul.pl-list", lists.map((p) => {
      const row = h("li.pl-row",
      h("a.pl-row-main", { href: href("playlist", [String(p.id)]) },
        h("span.pl-row-icon", icon(isSmart(p) ? "sparkle" : isShared(p) ? "users-three" : "playlist")),
        h("span.pl-row-text", h("span.pl-row-name.ellipsis", p.name),
          h("span.pl-row-meta.ellipsis", [isSmart(p) ? "Smart" : null, facts(p) || "Empty", p.items > p.tracks ? `${num(p.items - p.tracks)} missing` : null,
            p.mine ? sharedLine(p) || null : `by ${p.owner}`].filter(Boolean).join(" · ")))),
      p.can_edit ? ipodToggle(p) : null,
      isSmart(p) ? (!p.mine ? null : h("button.icon-btn.pl-row-edit", { type: "button", title: "Edit rules", "aria-label": `Edit the rules of ${p.name}`,
        onclick: () => smartBox(p).catch((err) => toast(err.message)) }, icon("sliders-horizontal")))
        : !p.can_edit ? null : h("a.icon-btn.pl-row-edit", { href: href("playlist-edit", [String(p.id)]), title: "Edit songs", "aria-label": `Edit the songs of ${p.name}` }, icon("list-plus")),
      h("button.icon-btn.pl-row-share", { type: "button", title: "Share", "aria-label": `Share ${p.name}`, onclick: () => shareBox(p) }, icon("share-network")),
      p.mine ? h("button.icon-btn", { type: "button", title: "Rename", "aria-label": `Rename ${p.name}`,
        onclick: () => rename(p).catch((err) => toast(err.message)) }, icon("pencil-simple")) : null,
      p.mine ? h("button.icon-btn", { type: "button", title: "Delete", "aria-label": `Delete ${p.name}`,
        onclick: () => remove(p).catch((err) => toast(err.message)) }, icon("trash"))
        : !isMember(p) ? null : h("button.icon-btn", { type: "button", title: `Leave (${p.owner} keeps it)`, "aria-label": `Leave ${p.name}`,
          onclick: () => leave(p).catch((err) => toast(err.message)) }, icon("sign-out")),
      );
      attachMenu(row, () => rowMenu(p, load), { title: p.name });
      return row;
    })));
  }

  onCleanup(onPlaylistsChange(load));
  load();
});

// ---------------------------------------------------------------- one playlist

/** Up/down/remove cell for row `i` of `count`: `move(from, to)` reorders,
 *  `drop([i])` removes. (Dragging the row is makeDraggable's part.) */
function editCell(i, count, move, drop) {
  return h("td.pl-edit",
    h("button.pl-edit-btn", { type: "button", "aria-label": "Move up", title: "Move up", disabled: i === 0 || null,
      onclick: (ev) => { ev.stopPropagation(); move(i, i - 1); } }, icon("arrow-up")),
    h("button.pl-edit-btn", { type: "button", "aria-label": "Move down", title: "Move down", disabled: i === count - 1 || null,
      onclick: (ev) => { ev.stopPropagation(); move(i, i + 1); } }, icon("arrow-down")),
    h("button.pl-edit-btn", { type: "button", "aria-label": "Remove from playlist", title: "Remove from playlist",
      onclick: (ev) => { ev.stopPropagation(); drop([i]); } }, icon("x")));
}

/** Make the rows of `tbody` draggable: dropping row `from` on row `to` calls
 *  `move(from, to)` with their indexes; the row under the pointer is highlighted. */
function makeDraggable(tbody, move) {
  let from = null;
  [...tbody.rows].forEach((tr, i) => {
    tr.draggable = true;
    tr.addEventListener("dragstart", (ev) => {
      from = i;
      tr.classList.add("is-dragging");
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", String(i));
    });
    tr.addEventListener("dragend", () => {
      tr.classList.remove("is-dragging");
      tbody.querySelectorAll(".is-drop-target").forEach((el) => el.classList.remove("is-drop-target"));
    });
    tr.addEventListener("dragover", (ev) => {
      if (from === null) return;
      ev.preventDefault();
      tbody.querySelectorAll(".is-drop-target").forEach((el) => el !== tr && el.classList.remove("is-drop-target"));
      tr.classList.add("is-drop-target");
    });
    tr.addEventListener("drop", (ev) => {
      ev.preventDefault();
      if (from !== null && from !== i) move(from, i);
      from = null;
    });
  });
}

route("playlist", async (view, { args, token }) => {
  const id = Number(args[0]);
  mount(view, h("section.pl-page", h("div.skeleton", { style: { height: "120px", borderRadius: "12px" } }), skeletonRows(8)));
  let busy = false;
  onCleanup(undoOnKey(id));   // Ctrl+Z puts the last removed songs back
  onCleanup(onPlaylistsChange(() => { if (!busy) load(); }));   // an undo (or the editor in another tab) changed the list

  // Fetch the playlist and redraw the whole page: heading with the actions
  // (play, shuffle, iPod switch, edit, share, rename, M3U, delete or leave), the songs in
  // order with reorder and remove controls, and the entries whose song is no
  // longer in the library. Called again after every change made here.
  async function load() {
    let p;
    try {
      p = await api.get(`playlists/${id}`, {}, "playlist");
    } catch (err) {
      if (err.name === "AbortError" || !isActive(token)) return;
      mount(view, h("section.pl-page", err.status === 404
        ? [h("header.page-head", h("h1.page-title", "Playlist")),
           emptyState("playlist", "Playlist not found", "It may have been deleted.",
             h("a.btn.btn-ghost.btn-small", { href: "#/playlists" }, "All playlists"))]
        : errorBox(err, load)));
      return;
    }
    if (!isActive(token)) return;
    document.title = `${p.name} · Music Dash`;
    const tracks = p.tracks;

    // Positions on the server: visible tracks in their order, then items whose song is gone.
    const save = async (order) => {
      if (busy) return;
      busy = true;
      try {
        await api.post(`playlists/${id}/order`, { positions: [...order, ...p.missing.map((m) => m.position)] });
        changed();
      } catch (err) {
        toast(err.message);
      }
      busy = false;
      load();
    };
    // Move the song at index `from` to index `to` and save the new order.
    const move = (from, to) => {
      const order = tracks.map((t) => t.position);
      const [it] = order.splice(from, 1);
      order.splice(to, 0, it);
      save(order);
    };
    // Remove the entries at these server positions from the playlist ("drop"
    // as in drop from the list, not drag-and-drop). The removed songs are
    // remembered for undo; then the page is loaded again. Ignored while
    // another change is being saved.
    const drop = async (positions) => {
      if (busy) return;
      busy = true;
      try {
        const gone = tracks.filter((t) => positions.includes(t.position));
        await api.del(`playlists/${id}/tracks`, { positions });
        rememberRemoval(id, gone);
        changed();
      } catch (err) {
        toast(err.message);
      }
      busy = false;
      load();
    };

    let table = null;
    const smart = isSmart(p);
    const edit = !!p.can_edit && !smart;   // someone else's public list, or a smart one: no changing songs by hand
    if (tracks.length && !edit) {
      table = trackTable(tracks, { columns: ["album", "format", "length"], caption: p.name });
    } else if (tracks.length) {
      table = trackTable(tracks, { columns: ["album", "format", "length"], caption: p.name,
        // Right-click: remove the selected rows (click, Ctrl, Shift pick them) from this list.
        extraItems: (chosen) => [{ label: chosen.length > 1 ? `Remove ${num(chosen.length)} from this playlist` : "Remove from this playlist",
          icon: "minus-circle", onclick: () => drop(chosen.map((t) => t.position)) }] });
      table.tHead.rows[0].append(h("th.pl-edit-head", h("span.visually-hidden", "Order")));
      [...table.tBodies[0].rows].forEach((tr, i) => tr.append(editCell(i, tracks.length, move, (idx) => drop(idx.map((n) => tracks[n].position)))));
      makeDraggable(table.tBodies[0], move);
    }

    const m3u = h("a.btn.btn-ghost", { href: `/api/playlists/${id}.m3u`, download: "" }, icon("download-simple"), "M3U");
    mount(view, h("section.pl-page",
      h("header.page-head.pl-head",
        h("p.pl-kicker", h("a.text-link", { href: "#/playlists" }, icon("arrow-left"), "Playlists")),
        h("h1.page-title", p.name),
        h("p.page-sub", [plural(tracks.length, "song"), tracks.length ? duration(p.seconds) : null,
          tracks.length ? bytes(p.bytes) : null].filter(Boolean).join(" · ")),
        smart ? h("p.pl-shared.pl-smart", icon("sparkle"), `Smart playlist: ${rulesLine(p.rules)}`) : null,
        sharedLine(p) ? h("p.pl-shared", icon("users-three"), sharedLine(p)) : null,
        h("div.hero-actions",
          h("button.btn.btn-primary", { type: "button", disabled: !tracks.length || null, onclick: () => playQueue(tracks, 0) },
            icon("play", "fill"), "Play"),
          h("button.btn.btn-ghost", { type: "button", disabled: tracks.length < 2 || null, onclick: () => playQueue(shuffle(tracks), 0) },
            icon("shuffle"), "Shuffle"),
          p.can_edit ? ipodToggle(p) : null,
          edit ? h("a.btn.btn-ghost", { href: href("playlist-edit", [String(id)]), title: "Find songs by text, artist, genre or year and add them" },
            icon("list-plus"), "Edit songs") : null,
          smart && p.mine ? h("button.btn.btn-ghost", { type: "button", onclick: async () => {
            try { if (await smartBox(p)) load(); } catch (err) { toast(err.message); }
          } }, icon("sliders-horizontal"), "Edit rules") : null,
          smart ? h("button.btn.btn-ghost", { type: "button", title: "Fill it again now (a new draw when the order is random)", onclick: async (ev) => {
            ev.currentTarget.disabled = true;
            try { await api.post(`playlists/${id}/refresh`, {}); changed(); toast(`${p.name} is up to date`); } catch (err) { toast(err.message); }
            load();
          } }, icon("arrows-clockwise"), "Refresh") : null,
          h("button.btn.btn-ghost", { type: "button", onclick: () => shareBox(p) }, icon("share-network"), "Share"),
          p.mine ? h("button.btn.btn-ghost", { type: "button", onclick: async () => {
            try { if (await rename(p)) load(); } catch (err) { toast(err.message); }
          } }, icon("pencil-simple"), "Rename") : null,
          tracks.length ? m3u : null,
          p.mine || isMember(p) ? h("button.btn.btn-ghost", { type: "button", title: p.mine ? null : `${p.owner} keeps it`, onclick: async () => {
            busy = true;   // no redraw of a list that is being deleted or left
            try { if (await (p.mine ? remove(p) : leave(p))) location.hash = "#/playlists"; } catch (err) { toast(err.message); }
            busy = false;
          } }, icon(p.mine ? "trash" : "sign-out"), p.mine ? "Delete" : "Leave") : null,
        ),
      ),
      table
        ? h("section.pl-tracks", edit ? h("p.pl-hint", "Drag songs, or use the arrows, to change the order.") : null, table)
        : smart ? emptyState("sparkle", "No songs match the rules yet", p.mine ? "Loosen the rules, or wait: the list fills itself as you play, rate and add music." : `It fills itself from ${p.owner}'s rules.`)
        : !edit ? emptyState("playlist", "This playlist is empty", `${p.owner} has not put any songs in it yet.`)
        : emptyState("playlist", "This playlist is empty",
            "Use \"Add to playlist\" on an album, an artist, a song or your favourites, or \"Edit songs\" above to search for them.",
            h("a.btn.btn-primary.btn-small", { href: href("playlist-edit", [String(id)]) }, icon("list-plus"), "Edit songs")),
      p.missing.length && edit ? h("section.pl-missing",
        h("h2.section-title", "No longer in the library", h("span.count", num(p.missing.length))),
        h("ul.pl-missing-list", p.missing.map((m) => h("li", h("span.ellipsis", m.ref)))),
        h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => drop(p.missing.map((m) => m.position)) },
          icon("trash"), "Remove these")) : null,
    ));
  }

  load();
});
