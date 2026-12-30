// The play queue panel: a button in the player bar shows how many tracks are
// waiting and opens a panel from the right with what is playing, what comes
// next (drag to reorder, remove, play now, play next, move to the end) and
// the queue actions (clear, shuffle, repeat). Rows can be picked together
// (click, Ctrl+click, Shift+click) and then moved, removed, rated or put in
// a playlist in one go. It reads and edits the queue in player.js, so it is
// the same queue everywhere in the app.

import { coverUrl, h, icon, mount, toast } from "./dom.js";
import { clock, fmtSpeed, plural } from "./format.js";
import { confirmBox } from "./dialog.js";
import { attachMenu, closeContextMenu, ipodItem, playlistItems } from "./contextmenu.js";
import { isStarred, setStar } from "./favorites.js";
import { rateItems } from "./ratings.js";
import { wireNowPlayingRating } from "./playerstar.js";
import { openPlaylistMenu } from "./playlists.js";
import { onSleepChange, openSleepMenu, openSpeedMenu, sleepOn, sleepText } from "./sleeptimer.js";
import {
  albumHref, artistHref, clearQueue, clearUpcoming, cycleRepeat, moveItem, moveMany, moveToEnd, onChange,
  onQueueChange, onTime, playAt, podcastSpeed, progress, queueState, removeAt, removeMany, shuffleUpcoming,
} from "./player.js";

const REPEAT_LABEL = { off: "Repeat off", all: "Repeat all", one: "Repeat one" };
const REPEAT_ICON = { off: "repeat", all: "repeat", one: "repeat-once" };

/** Build the queue panel and wire it up (once, at startup): `button` opens and
 *  closes it, and `countEl` is the badge with the number of tracks up next.
 *  Does nothing without a button. */
export function bindQueuePanel(button, countEl) {
  if (!button) return;
  const scrim = h("div.queue-scrim", { hidden: true, onclick: close });
  const nowBox = h("div");
  // One element for the whole life of the panel: paint() re-mounts nowBox on
  // every change, and wiring a new set of stars each time would leak listeners.
  const nowRate = h("span.stars.now-rating.queue-now-rate", { role: "group" });
  wireNowPlayingRating(nowRate);
  const list = h("ol.queue-list", { "aria-label": "Up next" });
  const upLabel = h("div.queue-label", "Up next");
  const actions = h("div.queue-actions");
  const panel = h("aside.queue-panel", { id: "queue-panel", hidden: true, "aria-label": "Play queue" },
    h("div.queue-head", icon("queue"), h("h2", "Play queue"),
      h("button.icon-btn", { type: "button", "aria-label": "Close the queue", onclick: close }, icon("x"))),
    nowBox, upLabel, list, actions);
  document.body.append(scrim, panel);

  let open = false;
  /** Slide the panel in, paint it and start listening for Escape. */
  function openPanel() {
    open = true;
    scrim.hidden = false; panel.hidden = false;
    requestAnimationFrame(() => { scrim.classList.add("is-open"); panel.classList.add("is-open"); });
    button.setAttribute("aria-expanded", "true");
    paint();
    document.addEventListener("keydown", onKey);
  }
  /** Slide the panel out and close any context menu. The elements are hidden
   *  350 ms later (after the slide), unless the panel was opened again by then. */
  function close() {
    if (!open) return;
    open = false;
    closeContextMenu();
    scrim.classList.remove("is-open"); panel.classList.remove("is-open");
    button.setAttribute("aria-expanded", "false");
    document.removeEventListener("keydown", onKey);
    setTimeout(() => { if (!open) { scrim.hidden = true; panel.hidden = true; } }, 350);
  }
  const onKey = (ev) => { if (ev.key === "Escape" && !document.querySelector(".cmenu")) close(); };
  button.addEventListener("click", () => (open ? close() : openPanel()));
  window.addEventListener("hashchange", close);

  // ---------------------------------------------------------------- painting
  let bar = null, times = null;

  /** Update the badge and the button's label with the number of tracks after
   *  the current one (the whole queue when none is current): "99+" above 99,
   *  hidden at 0. */
  function paintCount() {
    const { items, index } = queueState();
    const n = index >= 0 ? items.length - index - 1 : items.length;
    countEl.textContent = n > 99 ? "99+" : String(n);
    countEl.hidden = !n;
    button.setAttribute("aria-label", n ? `Play queue, ${plural(n, "track")} up next` : "Play queue");
  }

  // Picked rows (queue positions). Positions shift on every change, so the
  // pick is dropped whenever the queue is repainted after an edit.
  const picked = new Set();
  let anchor = -1;
  // Touch screens have no Ctrl: pick mode (from the long-press menu) makes every tap toggle a row.
  let pickMode = false;
  const coarse = () => window.matchMedia("(pointer: coarse)").matches;
  // The menu item that turns pick mode on or off. Offered on touch screens and
  // whenever pick mode is on; null otherwise.
  const pickItem = () => (coarse() || pickMode
    ? { label: pickMode ? "Stop picking rows" : "Pick more rows", icon: pickMode ? "x-square" : "check-square",
        note: pickMode ? null : "then tap rows to add them", onclick: () => { pickMode = !pickMode; paintPicked(); } }
    : null);
  const pickedPositions = () => [...picked].sort((a, b) => a - b);
  const pickedTracks = () => pickedPositions().map((i) => queueState().items[i]).filter(Boolean);
  /** Row i was clicked (or Space pressed on it). Shift picks the range from the
   *  anchor row to this one, Ctrl/Cmd or pick mode toggles this row, and a
   *  plain click picks this row alone (or unpicks it when it was the only one). */
  function pick(i, ev) {
    const { items, index } = queueState();
    if (ev.shiftKey && anchor > index) {
      const [a, b] = [Math.min(anchor, i), Math.max(anchor, i)];
      if (!ev.ctrlKey && !ev.metaKey) picked.clear();
      for (let k = a; k <= b; k++) if (k < items.length) picked.add(k);
    } else if (ev.ctrlKey || ev.metaKey || pickMode) {
      picked.has(i) ? picked.delete(i) : picked.add(i);
      anchor = i;
    } else {
      const only = picked.size === 1 && picked.has(i);
      picked.clear();
      if (!only) picked.add(i);
      anchor = i;
    }
    paintPicked();
  }
  /** Mark the picked rows and update the pick bar (count and bulk actions),
   *  which shows when two or more rows are picked or pick mode is on. */
  function paintPicked() {
    list.querySelectorAll(".queue-item").forEach((li) => li.classList.toggle("is-selected", picked.has(Number(li.dataset.i))));
    const n = picked.size;
    list.classList.toggle("is-picking", pickMode);
    pickBar.hidden = n < 2 && !pickMode;
    pickBar.firstChild.textContent = `${plural(n, "track")} picked` + (pickMode ? " · tap rows to add" : "");
    pickBar.lastChild.lastChild.textContent = pickMode ? "Done" : "Clear pick";
  }
  const pickBar = h("div.queue-pick-bar", { hidden: true },
    h("span"),
    h("button.btn.btn-ghost.btn-small", { type: "button", title: "Play the picked tracks right after this one",
      onclick: () => moveMany(pickedPositions(), queueState().index + 1) }, icon("skip-forward"), "Play next"),
    h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => moveMany(pickedPositions(), queueState().items.length) }, icon("arrow-line-down"), "To the end"),
    h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => removeMany(pickedPositions()) }, icon("x"), "Remove"),
    h("button.btn.btn-ghost.btn-small", { type: "button", "aria-haspopup": "menu", title: "Put the picked tracks into a playlist",
      onclick: (ev) => openPlaylistMenu(ev.currentTarget, () => pickedTracks().filter((t) => t.path && !t.url)) }, icon("playlist"), "Playlist"),
    h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => { picked.clear(); pickMode = false; paintPicked(); } }, "Clear pick"),
  );

  /** Redraw the badge and, when the panel is open, all of it: the playing
   *  track, the rows up next and the action buttons. The pick is dropped,
   *  because queue positions may have changed. */
  function paint() {
    paintCount();
    if (!open) return;
    const { items, index, repeat } = queueState();
    const now = items[index];
    picked.clear(); anchor = -1; pickBar.hidden = !pickMode;
    // Now playing
    if (now) {
      bar = h("span"); times = h("div.queue-now-times", h("span", "0:00"), h("span", "0:00"));
      mount(nowBox,
        h("div.queue-label", "Now playing"),
        h("div.queue-now",
          h("div.queue-now-cover", h("img", { src: now.cover || coverUrl({ track: now.path }, 160), alt: "" })),
          h("div.queue-now-text",
            h("a.queue-now-title.ellipsis", { href: now.href || hrefOf(now) }, now.title),
            h("a.queue-now-artist.ellipsis", { href: now.href || artistHref(now.folder_artist) }, now.artist),
            nowRate),
          h("div.queue-now-bar", bar), times));
      paintTime(progress().cur, progress().dur);
    } else {
      bar = times = null;
      mount(nowBox, h("p.queue-empty", "Nothing playing. Pick a song, or use \"Play next\" / \"Play later\" in a song's menu."));
    }
    // Up next
    const upcoming = items.map((t, i) => [t, i]).filter(([, i]) => i > index);
    upLabel.textContent = upcoming.length ? `Up next · ${plural(upcoming.length, "track")}` : "Up next";
    mount(list, upcoming.length
      ? upcoming.map(([t, i], k) => row(t, i, k === 0))
      : h("li.queue-empty", now ? "Nothing after this one." : ""));
    upLabel.after(pickBar);
    // Actions
    mount(actions,
      h("button.btn.btn-ghost.btn-small", { type: "button", disabled: upcoming.length < 2 || null, onclick: shuffleUpcoming }, icon("shuffle"), "Shuffle"),
      h("button.btn.btn-ghost.btn-small", { type: "button", "aria-pressed": String(repeat !== "off"), title: REPEAT_LABEL[repeat],
        onclick: () => toast(REPEAT_LABEL[cycleRepeat()]) }, icon(REPEAT_ICON[repeat]), repeat === "one" ? "Repeat one" : repeat === "all" ? "Repeat all" : "Repeat"),
      h("button.btn.btn-ghost.btn-small", { type: "button", disabled: !upcoming.length || null,
        onclick: async () => {
          if (await confirmBox({ title: `Remove ${plural(upcoming.length, "track")} waiting in the queue?`, text: "The track that is playing stays.", okLabel: "Clear up next" })) clearUpcoming();
        } }, icon("broom"), "Clear up next"),
      h("button.btn.btn-ghost.btn-small", { type: "button", disabled: !items.length || null,
        onclick: async () => {
          if (await confirmBox({ title: "Empty the whole queue and stop playing?", okLabel: "Clear all", danger: true })) clearQueue();
        } }, icon("trash"), "Clear all"),
      // The whole queue (playing track first) into a playlist: pick one, or type a name for a new one.
      h("button.btn.btn-ghost.btn-small", { type: "button", disabled: !items.length || null, "aria-haspopup": "menu", title: "Put the queue into a playlist (new or existing)",
        onclick: (ev) => openPlaylistMenu(ev.currentTarget, () => items.filter((t) => t.path && !t.url)) }, icon("playlist"), "Save as playlist"),
      // Sleep timer (and, for a podcast episode, its speed): the player bar's buttons
      // for these are hidden on phones, so they are here as well.
      h("button.btn.btn-ghost.btn-small", { type: "button", "aria-haspopup": "menu", "aria-pressed": String(sleepOn()), title: sleepText() || "Stop playing after a while",
        onclick: (ev) => openSleepMenu(ev.currentTarget, { above: true }) }, icon("moon-stars"), sleepOn() ? sleepText() : "Sleep timer"),
      now?.episode_id ? h("button.btn.btn-ghost.btn-small", { type: "button", "aria-haspopup": "menu", title: "Podcast speed",
        onclick: (ev) => openSpeedMenu(ev.currentTarget, { above: true }) }, icon("gauge"), `Speed ${fmtSpeed(podcastSpeed())}`) : null,
    );
  }

  /** Update the progress bar and the two clocks of the "Now playing" block (seconds played, length). */
  function paintTime(cur, dur) {
    if (!bar || !times) return;
    bar.style.width = dur ? `${(cur / dur) * 100}%` : "0%";
    times.firstChild.textContent = clock(cur);
    times.lastChild.textContent = clock(dur);
  }

  const hrefOf = (t) => (t.album_dir && t.album_dir !== "Mix" ? albumHref(t) : artistHref(t.folder_artist));

  /** One "Up next" row for track t at queue position i (isNext marks the first
   *  one), with its play and remove buttons, picking, keyboard shortcuts,
   *  context menu and drag-and-drop reordering. */
  function row(t, i, isNext) {
    const li = h(`li.queue-item${isNext ? ".is-next" : ""}`, { draggable: "true", dataset: { i: String(i) }, tabindex: "0" },
      h("span.queue-grip", { "aria-hidden": "true" }, icon("dots-six-vertical")),
      h("img", { src: t.cover || coverUrl({ track: t.path }, 64), alt: "", loading: "lazy" }),
      h("div.queue-item-text",
        h("span.queue-item-title.ellipsis", { title: t.title }, t.title),
        h("span.queue-item-artist.ellipsis", t.artist || "")),
      h("span.queue-item-len", t.length_s ? clock(t.length_s) : t.length_ms ? clock(t.length_ms / 1000) : ""),
      h("span", { style: "display: inline-flex" },
        h("button.icon-btn", { type: "button", "aria-label": `Play ${t.title} now`, title: "Play now", onclick: (ev) => { ev.stopPropagation(); playAt(i); } }, icon("play", "fill")),
        h("button.icon-btn", { type: "button", "aria-label": `Remove ${t.title} from the queue`, title: "Remove", onclick: (ev) => { ev.stopPropagation(); removeAt(i); } }, icon("x"))),
    );
    li.addEventListener("click", (ev) => { if (!ev.target.closest("button")) pick(i, ev); });
    li.addEventListener("dblclick", () => playAt(i));
    li.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") playAt(i);
      else if (ev.key === "Delete" || ev.key === "Backspace") picked.size > 1 && picked.has(i) ? removeMany(pickedPositions()) : removeAt(i);
      else if (ev.key === " ") pick(i, ev);
      else if (ev.key === "a" && (ev.ctrlKey || ev.metaKey)) { queueState().items.forEach((_, k) => { if (k > queueState().index) picked.add(k); }); paintPicked(); }
      else if (ev.altKey && ev.key === "ArrowUp") moveItem(i, Math.max(queueState().index + 1, i - 1));
      else if (ev.altKey && ev.key === "ArrowDown") moveItem(i, Math.min(queueState().items.length - 1, i + 1));
      else return;
      ev.preventDefault();
    });
    // Right-click, long-press (touch) or the Menu key: this row, or the whole pick when it is in it.
    attachMenu(li, async () => {
      if (!picked.has(i)) { picked.clear(); picked.add(i); anchor = i; paintPicked(); }
      const pm = pickItem();
      const head = pm ? [pm, { sep: true }] : [];
      return [...head, ...(picked.size > 1 ? await itemsForMany() : await itemsFor(t, i))];
    }, { title: () => (picked.size > 1 ? `${plural(picked.size, "track")} picked` : t.title) });
    // Drag and drop: the row is dropped before or after the one under the pointer.
    li.addEventListener("dragstart", (ev) => {
      ev.dataTransfer.effectAllowed = "move";
      // A picked row drags the whole pick along.
      const block = picked.has(i) && picked.size > 1 ? pickedPositions() : [i];
      ev.dataTransfer.setData("text/plain", block.join(","));
      block.forEach((k) => list.querySelector(`.queue-item[data-i="${k}"]`)?.classList.add("is-dragging"));
    });
    li.addEventListener("dragend", () => { list.querySelectorAll(".is-dragging").forEach((el) => el.classList.remove("is-dragging")); clearOver(); });
    li.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      ev.dataTransfer.dropEffect = "move";
      const after = ev.clientY > li.getBoundingClientRect().top + li.offsetHeight / 2;
      clearOver();
      li.classList.add(after ? "is-over-after" : "is-over");
    });
    li.addEventListener("dragleave", () => li.classList.remove("is-over", "is-over-after"));
    li.addEventListener("drop", (ev) => {
      ev.preventDefault();
      const block = ev.dataTransfer.getData("text/plain").split(",").map(Number).filter((n) => !Number.isNaN(n));
      const after = li.classList.contains("is-over-after");
      clearOver();
      if (!block.length || block.includes(i)) return;
      if (block.length > 1) { moveMany(block, after ? i + 1 : i); return; }
      const from = block[0];
      let to = after ? i + 1 : i;
      if (from < to) to -= 1;
      moveItem(from, to);
    });
    return li;
  }
  const clearOver = () => list.querySelectorAll(".is-over, .is-over-after").forEach((el) => el.classList.remove("is-over", "is-over-after"));

  /** Menu for several picked rows. */
  async function itemsForMany() {
    const pos = pickedPositions();
    const tracks = pickedTracks();
    const local = tracks.filter((t) => t.path && !t.url);
    const n = plural(pos.length, "track");
    return [
      { label: `Play next`, icon: "skip-forward", note: n, onclick: () => moveMany(pos, queueState().index + 1) },
      { label: "Move to the end", icon: "arrow-line-down", note: n, onclick: () => moveMany(pos, queueState().items.length) },
      { label: `Remove ${n} from queue`, icon: "x", onclick: () => removeMany(pos) },
      { sep: true },
      ...(local.length ? await playlistItems(() => local) : []),
      local.length ? await ipodItem(() => local) : null,
      local.length ? { label: "Add to favourites", icon: "star", note: plural(local.length, "track"),
        onclick: () => local.forEach((t) => setStar("track", t.path, true)) } : null,
      local.length ? { label: "Rate", icon: "star-half", note: plural(local.length, "track"), submenu: async () => rateItems(() => local.map((t) => t.path)) } : null,
    ];
  }

  /** Menu for one row: track t at queue position i. The playlist, iPod,
   *  favourite and rating items are for library files only, not for items
   *  that carry their own url (podcast episodes). */
  async function itemsFor(t, i) {
    const { index } = queueState();
    return [
      { label: "Play now", icon: "play", iconWeight: "fill", onclick: () => playAt(i) },
      { label: "Play next", icon: "skip-forward", disabled: i === index + 1 || null, onclick: () => moveItem(i, index + 1) },
      { label: "Move to the end", icon: "arrow-line-down", onclick: () => moveToEnd(i) },
      { label: "Remove from queue", icon: "x", onclick: () => removeAt(i) },
      { sep: true },
      ...(t.path && !t.url ? await playlistItems(() => [t]) : []),
      t.path && !t.url ? await ipodItem(() => [t]) : null,
      t.path && !t.url ? { label: isStarred("track", t.path) ? "Remove from favourites" : "Add to favourites",
        icon: "star", iconWeight: isStarred("track", t.path) ? "fill" : "light", onclick: () => setStar("track", t.path, !isStarred("track", t.path)) } : null,
      t.path && !t.url ? { label: "Rate", icon: "star-half", submenu: async () => rateItems(() => [t.path]) } : null,
      { sep: true },
      t.folder_artist ? { label: "Go to artist", icon: "microphone-stage", note: t.artist, onclick: () => { close(); location.hash = artistHref(t.folder_artist); } } : null,
      t.album_dir && t.album_dir !== "Mix" ? { label: "Go to album", icon: "vinyl-record", note: t.album || t.album_dir, onclick: () => { close(); location.hash = albumHref(t); } } : null,
    ];
  }

  onQueueChange(paint);
  onChange(() => { if (open) paint(); else paintCount(); });
  onSleepChange(() => { if (open) paint(); });
  onTime((cur, dur) => { if (open) paintTime(cur, dur); });
  paintCount();
}
