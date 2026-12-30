// "On iPod": connect the iPod drive, see what is on it, mark songs for
// removal, review the pending queue and run the sync. Removing songs from the
// iPod happens only here; "Add to iPod" elsewhere only queues.

import { debounce, emptyState, errorBox, h, icon, mount, toast } from "../dom.js";
import { ago, bytes, clock, driveBytes, num, plural } from "../format.js";
import { currentUser, isAdmin } from "../auth.js";
import { isActive, onCleanup, route } from "../router.js";
import * as active from "../ipod/active.js";
import * as device from "../ipod/device.js";
import * as devices from "../ipod/devices.js";
import * as queue from "../ipod/queue.js";
import { ratingsToPush, readTracks, sync } from "../ipod/sync.js";
import { addCoversOnly } from "../ipod/artwork.js";
import { checkFiles, lostSinceBackup, repair, requeueLost } from "../ipod/health.js";
import { anyAutoSync } from "../ipod/podcasts.js";
import { runState } from "../ipod/runstate.js";
import { askLock, registerRead, resultParts, takeRatings, takeSettings, warnOnLeave } from "../ipod/session.js";
import { uploadTracks } from "../ipod/upload.js";
import { askSize, capacity, usedBytes } from "../ipod/space.js";
import { ejectNote, progressBlock, unsupportedNotice } from "../ipod/ui.js";
import { playlistPanel } from "../ipod/playlistpanel.js";
import { isMine, readMap } from "../ipod/playlists.js";
import { attachMenu } from "../contextmenu.js";
import { api } from "../api.js";
import { askText, confirmBox } from "../dialog.js";
import { reloadRatings, stars } from "../ratings.js";

const KINDS = [["music", "Music"], ["podcast", "Podcasts"], ["audiobook", "Audiobooks"], ["playlist", "Playlists"], ["all", "All"]];
const KIND_LABEL = { music: "Music", podcast: "Podcast", audiobook: "Audiobook", video: "Video", other: "Other" };
const MAX_ROWS = 500;

// Kept across visits of the page within this tab.
const marked = new Set();   // iPod track ids to remove on the next sync
const markedLists = new Set();   // iPod playlist ids to take off on the next sync
let autoSynced = false;        // the automatic sync runs once per connection (page load or plug-in)
const AUTO_KEY = "md.ipod.autoSync";   // "1": sync everything but removals as soon as the iPod is read
const autoAll = () => localStorage.getItem(AUTO_KEY) === "1";

route("ipod", async (view, { token }) => {
  const state = { kind: "music", q: "", info: null, status: "none", selected: new Set(), health: null,
                  device: null, known: { devices: [], users: [] }, target: active.chosen() };
  const me = currentUser();

  const devicePanel = h("section.ipod-panel.ipod-device");
  const syncBtn = h("button.btn.btn-primary.ipod-sync-btn", { type: "button" }, icon("arrows-clockwise"), "Sync now");
  const stopBtn = h("button.btn.btn-ghost.btn-small", { type: "button", hidden: true }, icon("stop"), "Stop");
  const syncSummary = h("p.ipod-sync-summary");
  const autoBox = h("input", { type: "checkbox" });
  autoBox.checked = autoAll();
  autoBox.addEventListener("change", () => {
    localStorage.setItem(AUTO_KEY, autoBox.checked ? "1" : "0");
    if (autoBox.checked) autoSync();
  });
  autoBox.className = "switch-input";
  const autoLabel = h("label.switch", {
    title: "As soon as the iPod is read: copy the queue and playlists, bring podcasts up to date and push listening positions. Nothing is removed.",
  }, autoBox, h("span.switch-track", { "aria-hidden": "true" }), h("span.switch-label", "Sync when connected"));
  const progress = progressBlock();
  const result = h("div.ipod-result", { "aria-live": "polite" });
  const queuePanel = h("section.ipod-panel");
  let playlistChanges = 0; // Music Dash playlists the next sync writes or drops
  const playlistsPanel = playlistPanel((n) => { playlistChanges = n; paintSync(); }, () => loadDevice());
  const tracksPanel = h("section.ipod-panel");

  // Hidden below the heading until the device panel is drawn in full (the known
  // iPods included), so the panels under it do not jump down when it grows.
  const page = h("section.ipod-page.is-loading",
    h("header.page-head",
      h("h1.page-title", "iPod"),
      h("p.page-sub", "\"Add to iPod\" anywhere in Music Dash queues songs here; a sync copies them over. " +
        "Nothing is taken off the iPod unless you mark it below."),
    ),
    device.supported() ? null : unsupportedNotice(),
    devicePanel,
    h("section.ipod-panel.ipod-sync",
      h("div.ipod-sync-row", syncBtn, stopBtn, h("div.ipod-sync-text", syncSummary), autoLabel),
      progress, result,
    ),
    h("div.ipod-columns", queuePanel, playlistsPanel),
    tracksPanel,
  );
  mount(view, page);
  const shown = () => page.classList.remove("is-loading");
  const shownAnyway = setTimeout(shown, 1500);   // a slow server must not hide the page
  onCleanup(() => clearTimeout(shownAnyway));
  document.title = "iPod · Music Dash";

  // ------------------------------------------------------------ device
  /**
   * Find the remembered drive again and read the iPod. Without a readable iPod
   * the panels show why, and the iPods the server knows are loaded instead.
   * With one: read its tracks, start the file check, register it with the
   * server, take podcast settings and ratings from it, drop removal marks for
   * tracks and playlists that are no longer on it, repaint everything and let
   * autoSync decide whether to run. A failed read becomes status "error".
   */
  async function loadDevice() {
    if (!device.supported()) { state.status = "unsupported"; paintAll(); shown(); return; }
    state.status = await device.restore().catch(() => "none");
    state.info = null;
    if (state.status !== "ready") {
      // Already on screen (an iPod was unplugged): show that now, not after the list of known iPods.
      if (!page.classList.contains("is-loading")) paintAll();
      await loadKnown(); paintAll(); shown(); return;
    }
    paintAll();
    shown();
    mount(devicePanel, h("p.ipod-muted", "Reading the iPod…"));
    try {
      const info = await readTracks();
      if (!isActive(token)) return;
      state.info = info;
      state.health = null;
      state.device = null;
      playlistsPanel.setDevice(info);
      checkHealth(info);
      registerDevice(info);
      takeSettings();
      // Marks for tracks that are gone (synced elsewhere) are dropped.
      const ids = new Set(info.tracks.map((t) => t.id));
      [...marked].forEach((id) => { if (!ids.has(id)) marked.delete(id); });
      const pids = new Set((info.playlists || []).map((p) => p.id));
      [...markedLists].forEach((id) => { if (!pids.has(id)) markedLists.delete(id); });
      takeRatings(info);
    } catch (err) {
      if (!isActive(token)) return;
      state.status = "error";
      state.error = err.message;
    }
    paintAll();
    autoSync();
  }

  // The iPods this server knows, for planning without one plugged in. An active
  // iPod (state.target) that is no longer known is dropped; with exactly one of
  // mine it is picked.
  async function loadKnown() {
    try {
      state.known = await devices.known();
    } catch {
      state.known = { devices: [], users: [] };
    }
    if (!isActive(token)) return;
    const list = state.known.devices;
    if (state.target && !list.some((d) => d.guid === state.target)) setTarget(null, { paint: false });
    const mine = list.filter((d) => d.user_id === me?.id);
    if (!state.target && mine.length === 1) setTarget(mine[0].guid, { paint: false });
    playlistsPanel.setTarget(state.target);
    paintDevice();
    paintQueue();
  }

  /** Make the known iPod with this GUID the active one (null for none): the page
   *  plans for it while no iPod is plugged in, and "Add to iPod" sends songs to
   *  it (ipod/active.js). Passed to the playlist panel; `paint: false` leaves
   *  the repaint to the caller. */
  function setTarget(guid, { paint = true } = {}) {
    state.target = guid || null;
    active.choose(state.target);
    playlistsPanel.setTarget(state.target);
    if (paint) { paintDevice(); paintQueue(); }
  }
  // The active iPod changed somewhere else (an iPod was connected and read): follow it.
  const onActive = (ev) => { state.target = ev.detail.guid; playlistsPanel.setTarget(state.target); };
  window.addEventListener("md:ipod-active", onActive);
  onCleanup(() => window.removeEventListener("md:ipod-active", onActive));

  // The server knows iPods by GUID, with a name and an owner (devices.js), so
  // songs and playlists can be aimed at one iPod. Register this one after each read.
  async function registerDevice(info) {
    if (!info.guid) return;
    try {
      const dev = await registerRead(info);
      const known = await devices.known({ fresh: true });
      if (!isActive(token) || state.info !== info) return;
      state.device = dev;
      state.known = known;
    } catch (err) {
      if (!isActive(token) || state.info !== info) return;
      state.device = { error: err.message };
    }
    paintDevice();
    paintQueue();
  }

  /** Ask for a new name for the connected iPod and save it on the server, then
   *  fetch the known iPods again and repaint. Empty or unchanged: nothing happens. */
  async function renameDevice() {
    const dev = state.device;
    const name = await askText({ title: "Name of this iPod", value: dev.name, okLabel: "Rename" });
    if (!name || name === dev.name) return;
    try {
      state.device = await devices.rename(dev.guid, name);
      state.known = await devices.known({ fresh: true });
      toast(`The iPod is now called ${name}`);
    } catch (err) {
      toast(err.message);
    }
    paintDevice();
    paintQueue();
  }

  // Do the song list and the files on the disk agree? Shown in the device panel.
  async function checkHealth(info) {
    try {
      const health = await checkFiles(info.tracks);
      if (!isActive(token) || state.info !== info) return;
      state.health = health;
    } catch (err) {
      if (!isActive(token) || state.info !== info) return;
      state.health = { error: err.message, missing: [], orphans: [], bytes: 0 };
    }
    paintDevice();
  }

  /** Run a connect step (`fn`: pick a drive, or ask permission again for the
   *  remembered one) and then read the iPod. Closing the browser's picker
   *  (AbortError) is silent; any other failure is toasted. */
  async function connect(fn) {
    try {
      await fn();
      await loadDevice();
    } catch (err) {
      if (err.name !== "AbortError") toast(err.message);
    }
  }

  /**
   * Draw the device panel for the current status: hidden when the browser
   * cannot do this, an idle card (with the known iPods under it) for "none",
   * "prompt", "missing" and "error", and for a read iPod its name, the status
   * line (signature and files), the stats (tracks, free space, playlists, last
   * change), the tools, and a warning when another program rewrote the song list.
   */
  function paintDevice() {
    const pick = h("button.btn.btn-primary", { type: "button", onclick: () => connect(device.connect) },
      icon("plug"), state.status === "none" ? "Connect iPod" : "Pick another drive");
    if (state.status === "unsupported") { mount(devicePanel); devicePanel.hidden = true; return; }
    devicePanel.hidden = false;
    const idle = (title, text, ...buttons) => mount(devicePanel, h("div.ipod-hero.is-idle",
      ipodFigure(false),
      h("div.ipod-hero-text", h("h2.ipod-hero-name", title), text, h("div.hero-actions", ...buttons), knownList())));
    if (state.status === "none") {
      idle("No iPod connected", h("p.ipod-muted", "Plug in the iPod (with disk use enabled), then pick its drive, for example E:\\. The browser remembers it."), pick);
      return;
    }
    if (state.status === "prompt" || state.status === "missing") {
      // The name arrives a moment later: by then the iPod may have connected
      // (or failed), and that newer panel must not be painted over.
      const status = state.status;
      device.rememberedName().then((name) => {
        if (!isActive(token) || state.status !== status) return;
        idle(name || "iPod",
          h("p.ipod-muted", state.status === "prompt"
            ? "The browser needs your permission again to use it."
            : "Not reachable. Plug the iPod in and wait until Windows shows the drive."),
          h("button.btn.btn-primary", { type: "button", onclick: () => connect(() => device.restore({ ask: true })) },
            icon("plug"), state.status === "prompt" ? `Allow ${name || "iPod"}` : "Try again"),
          pick);
      });
      return;
    }
    if (state.status === "error") {
      idle("Could not read the iPod", errorBox(state.error, loadDevice), pick);
      return;
    }
    const info = state.info;
    if (!info) return;
    const used = info.tracks.reduce((s, t) => s + (t.size || 0), 0);
    const kinds = { music: 0, podcast: 0, audiobook: 0 };
    info.tracks.forEach((t) => { if (t.kind in kinds) kinds[t.kind] += 1; });
    // Free space: sum of every file on the drive against the capacity (space.js).
    const spaceValue = h("span.ipod-stat-value.num", "…");
    const spaceBar = h("div.ipod-space-bar", h("span", { style: "width:0%" }));
    const spaceNote = h("button.btn-link", { type: "button", title: "Set the iPod's size (it cannot be read by the browser)" }, "size");
    // Fill in the "Free" stat from the bytes on the drive and the capacity
    // (set for this iPod, or worked out): free bytes, the bar with its tooltip,
    // and the size link, which asks for the real size, saves it and repaints.
    const paintSpace = (onDrive) => {
      const mine = state.device?.guid ? state.device : null;
      const cap = capacity(onDrive, mine);
      const free = Math.max(0, cap.bytes - onDrive);
      const pct = Math.min(100, Math.round((onDrive / cap.bytes) * 100));
      spaceValue.textContent = driveBytes(free);
      spaceBar.title = `${driveBytes(onDrive)} used of ${driveBytes(cap.bytes)} (${pct} %)`;
      spaceBar.firstChild.style.width = `${pct}%`;
      spaceBar.classList.toggle("is-full", pct >= 90);
      spaceNote.textContent = cap.guessed ? `of ~${driveBytes(cap.bytes)} (set size)` : `of ${driveBytes(cap.bytes)}`;
      spaceNote.disabled = !mine;
      spaceNote.onclick = async () => {
        try {
          const saved = await askSize(mine);
          if (!saved || state.device !== mine) return;
          state.device = saved;
          paintSpace(onDrive);
        } catch (err) {
          toast(err.message);
        }
      };
    };
    usedBytes().then((n) => { if (isActive(token)) paintSpace(n); }).catch(() => { spaceValue.textContent = "?"; });
    const hl = state.health;
    const broken = !!hl && (hl.missing.length > 0 || hl.orphans.length > 0);
    // One status line: signature + files. ok: true / false / null (still checking).
    const checks = [];
    if (info.hash_ok === false) checks.push(["bad", "Signature does not match this GUID"]);
    if (hl?.error) checks.push(["bad", `Could not check the files: ${hl.error}`]);
    else if (broken) checks.push(["bad", [hl.missing.length ? `${plural(hl.missing.length, "track")} without a file` : null,
      hl.orphans.length ? `${plural(hl.orphans.length, "stray file")} (${bytes(hl.bytes)})` : null].filter(Boolean).join(", ")]);
    const checking = !hl || info.hash_ok == null;
    const status = checks.length ? ["bad", "warning-circle", checks.map((c) => c[1]).join(" · ")]
      : checking ? ["wait", "circle-dashed", "Checking the song list and files…"]
      : ["ok", "check-circle", "Song list signed, every track has its file"];
    const dev = state.device;
    const named = !!dev && !dev.error;
    const pls = info.playlists || [];
    const foreign = info.foreign;
    const stat = (label, value, extra) => h("div.ipod-stat", h("span.ipod-stat-label", label), value, extra || null);
    const tools = [
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: loadDevice }, icon("arrow-clockwise"), "Reload"),
      info.hash_ok === false && info.guid ? h("button.btn.btn-ghost.btn-small", {
        type: "button", onclick: identify,
      }, icon("pencil-simple"), "Enter GUID") : null,
      named ? h("button.btn.btn-ghost.btn-small", {
        type: "button", onclick: () => forgetKnown(dev),
        title: "Remove this iPod from your list, with the songs queued for it. It is registered again the next time it is read.",
      }, icon("trash"), "Forget this iPod") : null,
      h("button.btn.btn-ghost.btn-small", {
        type: "button", disabled: !!runState.running || null, onclick: runCovers,
        title: "Put cover art on the iPod for songs that have none yet (songs synced before covers were supported)",
      }, icon("image"), "Add covers"),
      broken ? h("button.btn.btn-ghost.btn-small.is-attention", {
        type: "button", disabled: !!runState.running || null, onclick: runRepair,
        title: "Point tracks without a file at a stray file of the same size, drop the rest, and delete the stray files that are left",
      }, icon("wrench"), "Repair") : null,
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: restoreBackup }, icon("clock-counter-clockwise"), "Restore backup"),
      h("button.btn.btn-ghost.btn-small", {
        type: "button", disabled: !!runState.running || null, onclick: reAddLost,
        title: "Compare with the backup made before Music Dash's last sync and queue the songs that are gone since (after iTunes rewrote the iPod, for example)",
      }, icon("arrow-counter-clockwise"), "Re-add from backup"),
      h("button.btn.btn-ghost.btn-small", {
        type: "button", onclick: async () => { await device.disconnect(); loadDevice(); },
      }, icon("plug"), "Forget drive"),
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => connect(device.connect) }, icon("hard-drives"), "Pick another drive"),
    ];
    mount(devicePanel,
      h("div.ipod-hero",
        ipodFigure(true, named ? dev : null),
        h("div.ipod-hero-text",
          h("div.ipod-hero-title",
            h("h2.ipod-hero-name", !info.guid ? "iPod" : !dev ? "iPod" : dev.error ? "iPod" : dev.name),
            named ? h("button.icon-btn", { type: "button", title: "Rename this iPod", "aria-label": "Rename this iPod", onclick: renameDevice }, icon("pencil-simple")) : null,
            named && dev.user_id && dev.user_id !== me?.id ? h("span.ipod-muted", `${dev.user}'s iPod`) : null,
            dev?.error ? h("span.ipod-muted", `Not registered: ${dev.error}`) : null,
          ),
          named ? modelLine(dev) : null,
          h("p.ipod-status", { dataset: { ok: status[0] } }, icon(status[1], status[0] === "ok" ? "fill" : "light"), h("span", status[2])),
          // An iPod without a GUID is not registered and cannot be synced: offer to find out which one it is.
          !info.guid ? h("p.ipod-identify",
            h("button.btn.btn-primary.btn-small", { type: "button", onclick: identify }, icon("usb"), "Identify this iPod"),
            h("span.ipod-muted", "It does not say which iPod it is in its files. Music Dash needs that to register and sync it.")) : null,
          h("div.ipod-stats",
            stat("Tracks", h("span.ipod-stat-value.num", num(info.count ?? info.tracks.length)),
              h("span.ipod-stat-sub", [kinds.music ? plural(kinds.music, "song") : null, kinds.podcast ? plural(kinds.podcast, "podcast") : null,
                kinds.audiobook ? plural(kinds.audiobook, "audiobook") : null].filter(Boolean).join(" · ") || "none")),
            stat("Free", spaceValue, h("span.ipod-stat-sub", spaceBar, spaceNote)),
            stat("Playlists", h("span.ipod-stat-value.num", num(pls.length)),
              h("span.ipod-stat-sub.ellipsis", { title: pls.map((p) => `${p.name} (${num(p.count)})`).join(", ") },
                pls.length ? pls.map((p) => p.name).join(", ") : "none on the iPod")),
            stat("In use", h("span.ipod-stat-value.num", driveBytes(used)), h("span.ipod-stat-sub", "by the tracks")),
            // When the device itself last changed something (Play Counts file), and when the song list was last written.
            stat("Changed", h("span.ipod-stat-value", info.playcountsAt ? ago(info.playcountsAt) : "nothing"),
              h("span.ipod-stat-sub", { title: [info.playcountsAt ? `Play Counts: ${new Date(info.playcountsAt).toLocaleString()}` : null,
                info.dbAt ? `iTunesDB: ${new Date(info.dbAt).toLocaleString()}` : null].filter(Boolean).join("\n") },
                info.playcountsAt ? "on the iPod since the last sync" : "since the last sync",
                info.dbAt ? ` · list written ${ago(info.dbAt)}` : "")),
          ),
          h("details.ipod-tools",
            h("summary", icon("dots-three-circle"), "Tools and details"),
            h("div.hero-actions", ...tools),
            h("dl.ipod-details",
              h("div", h("dt", "Drive"), h("dd", device.driveName())),
              h("div", h("dt", "FireWire GUID"), h("dd.num", info.guid || "Unknown (asked on sync)")),
              h("div", h("dt", "Signature"), h("dd", info.hash_ok === true ? "OK" : info.hash_ok === false ? "Does not match" : "Not checked")),
              h("div", h("dt", "Files"), h("dd", !hl ? "Checking…" : hl.error ? hl.error : broken
                ? `${hl.missing.length} without a file, ${hl.orphans.length} stray` : "All present")),
            ),
          ),
        ),
      ),
      foreign ? h("div.ipod-foreign", { role: "alert" },
        icon("warning-circle", "fill"),
        h("div",
          h("strong", "The song list was changed by another program"),
          ` after Music Dash last wrote it (${new Date(foreign.at).toLocaleString()}, ${foreign.origin}). ` +
          "iTunes does this when it syncs the iPod automatically on connection, and it removes songs and podcasts Music Dash added. " +
          "In iTunes: Edit › Preferences › Devices › \"Prevent iPods from syncing automatically\", or \"Manually manage music\" on the iPod's page.",
          h("div.hero-actions",
            h("button.btn.btn-ghost.btn-small", { type: "button", disabled: !!runState.running || null, onclick: reAddLost },
              icon("arrow-counter-clockwise"), "Re-add what was removed")))) : null,
    );
  }

  /** Find out which iPod the connected one is (over USB, or typed), then read
   *  it again. Used when no GUID is known, and to replace a GUID that does not
   *  match the song list's signature. */
  async function identify() {
    device.forgetGuid();
    if (await device.readGuid({ ask: true })) loadDevice();
  }

  /** The line under the connected iPod's name that says which model it is. The
   *  model is set and changed on the profile page ("Your iPods"): an iPod that
   *  is not identified, or whose colour and size are not chosen yet, gets a
   *  link there. */
  function modelLine(dev) {
    const { title, facts } = devices.modelText(dev);
    const toProfile = (label) => h("a.ipod-model-set", { href: "#/profile" }, label);
    if (!title) return h("p.ipod-model", h("span", "Model not identified"), toProfile("Set it on your profile"));
    if (!dev.order_number) return h("p.ipod-model", h("span", `${title}, colour and size not set`), toProfile("Choose on your profile"));
    return h("p.ipod-model", h("span", [title, ...facts].join(", ")));
  }

  /** The iPod picture; dimmed when nothing is connected. The drawing of the
   *  model takes its place when `dev` (the connected iPod's record) has one. */
  function ipodFigure(on, dev = null) {
    const src = dev ? devices.imageUrl(dev) : null;
    const scale = src ? Math.min(1.6, 124 / dev.image.width, 170 / dev.image.height) : 1;
    return h(`div.ipod-figure${on ? ".is-on" : ""}${src ? ".has-model" : ""}`, { "aria-hidden": "true" },
      h("img.ipod-art", { src: "/static/img/ipod.webp", srcset: "/static/img/ipod@2x.webp 2x", alt: "", width: 92, height: 150, decoding: "async" }),
      src ? h("img.ipod-model-art", { src, alt: "", decoding: "async",
        width: Math.round(dev.image.width * scale), height: Math.round(dev.image.height * scale) }) : null);
  }

  /**
   * Without an iPod plugged in: the iPods this server knows, with "Plan for
   * this iPod" so the queue and playlists below are the ones that go to it.
   * Mine first; other people's are listed under them (admins see all).
   */
  function knownList() {
    const list = state.known.devices;
    if (!list.length) return null;
    const mine = list.filter((d) => d.user_id === me?.id);
    const others = list.filter((d) => d.user_id !== me?.id);
    // One known iPod: its name (with the owner when it is not mine), track
    // count and when it was last seen, the button that makes it the active
    // iPod (or stops that), and its right-click menu. On a phone the button
    // shows only the first word of its label, so the name keeps its room.
    const card = (d) => {
      const on = state.target === d.guid;
      const [word, rest] = on ? ["Active", ""] : ["Make", " active"];
      const el = h(`div.ipod-known${on ? ".is-target" : ""}`,
        icon("device-mobile-speaker", on ? "fill" : "light"),
        h("div.ipod-known-text",
          h("span.ipod-known-name.ellipsis", d.name, d.user_id !== me?.id && d.user ? h("span.ipod-muted", ` · ${d.user}`) : null),
          h("span.ipod-muted", [d.tracks != null ? plural(d.tracks, "track") : null, d.last_seen ? `seen ${ago(d.last_seen)}` : null].filter(Boolean).join(" · "))),
        h("button.btn.btn-small" + (on ? ".btn-primary" : ".btn-ghost"), { type: "button", "aria-pressed": String(on),
          "aria-label": `${word}${rest}: ${d.name}`, title: on ? "The active iPod: \"Add to iPod\" sends songs to it. Click to have no active iPod." : "Send \"Add to iPod\" to this iPod and show what goes to it on its next sync",
          onclick: () => setTarget(on ? null : d.guid) }, icon(on ? "check" : "target"), h("span", word, h("span.ipod-known-long", rest))));
      return attachMenu(el, () => knownMenu(d), { title: d.name });
    };
    return h("div.ipod-known-list",
      h("h3.section-title", "Your iPods", h("span.count", num(mine.length))),
      mine.length ? mine.map(card) : h("p.ipod-muted", "None registered to you yet. An iPod is registered the first time it is connected here."),
      others.length ? h("details.fold.ipod-others", h("summary", icon("caret-right"), "Other people's iPods", h("span.count", num(others.length))), others.map(card)) : null,
      h("p.ipod-muted", "The active iPod: \"Add to iPod\" sends songs to it without asking, and its queue and playlists are listed below and copied when it is next connected, here or on another computer. An iPod you connect becomes the active one."),
    );
  }

  /** Right-click menu of a known iPod: plan, rename, owner, forget. */
  function knownMenu(d) {
    const on = state.target === d.guid;
    const mine = d.user_id === me?.id;
    const users = state.known.users || [];
    return [
      { label: on ? "No active iPod" : "Make active", icon: on ? "x" : "target", onclick: () => setTarget(on ? null : d.guid) },
      { sep: true },
      { label: "Rename…", icon: "pencil-simple", onclick: () => renameKnown(d) },
      navigator.clipboard ? { label: "Copy GUID", icon: "copy", note: d.guid, onclick: () => navigator.clipboard.writeText(d.guid).then(() => toast("GUID copied")) } : null,
      mine || isAdmin() ? { label: "Owner", icon: "user", note: d.user || "nobody", submenu: async () => [
        ...users.map((u) => ({ label: u.name, icon: u.id === d.user_id ? "check" : "user", disabled: u.id === d.user_id || null,
          onclick: () => changeOwner(d, u.id, u.name) })),
        { sep: true },
        { label: "Nobody", icon: "user-minus", disabled: d.user_id == null || null, note: "the next person to connect it gets it", onclick: () => changeOwner(d, null, "nobody") },
      ] } : null,
      mine || isAdmin() ? { sep: true } : null,
      mine || isAdmin() ? { label: "Forget this iPod", icon: "trash", note: "it is registered again when connected", onclick: () => forgetKnown(d) } : null,
    ];
  }

  /** Menu "Rename…": ask for a new name for a known iPod (connected or not) and save it. */
  async function renameKnown(d) {
    const name = await askText({ title: "Name of this iPod", value: d.name, okLabel: "Rename" });
    if (!name || name === d.name) return;
    try {
      await devices.rename(d.guid, name);
      await reloadKnown(`The iPod is now called ${name}`);
    } catch (err) {
      toast(err.message);
    }
  }

  /** Give a known iPod to another user (`userId` null: nobody); `userName` is only for the toast. */
  async function changeOwner(d, userId, userName) {
    try {
      await devices.setOwner(d.guid, userId);
      await reloadKnown(`${d.name} now belongs to ${userName}`);
    } catch (err) {
      toast(err.message);
    }
  }

  /** After a confirm, remove a known iPod from the server (songs queued for it go
   *  with it); when the page was planning for it, that target is cleared. */
  async function forgetKnown(d) {
    if (!await confirmBox({ title: `Forget ${d.name}?`, text: "Songs queued for it are dropped, and it is registered again the next time it is connected.",
      okLabel: "Forget", danger: true })) return;
    try {
      await devices.forget(d.guid);
      if (state.target === d.guid) setTarget(null, { paint: false });
      await reloadKnown(`${d.name} forgotten`);
    } catch (err) {
      toast(err.message);
    }
  }

  /** After a change to a known iPod: fetch the list again, refresh the connected
   *  iPod's record from it, toast `message` and repaint the device and queue panels. */
  async function reloadKnown(message) {
    state.known = await devices.known({ fresh: true });
    if (state.device?.guid) state.device = state.known.devices.find((x) => x.guid === state.device.guid) || state.device;
    if (message) toast(message);
    paintDevice();
    paintQueue();
  }

  /** "Restore backup": after a confirm, put the song list saved before the last
   *  Music Dash sync back on the iPod, then read the iPod again. */
  async function restoreBackup() {
    if (!await confirmBox({ title: "Put back the song list from before the last Music Dash sync?",
      text: "Songs copied since then stay on the disk but disappear from the iPod's menus; " +
        "songs removed since then will be listed but their files are gone.",
      okLabel: "Restore backup", danger: true })) return;
    try {
      await device.restoreBackup();
      toast("Backup restored. Eject the iPod before unplugging.");
      loadDevice();
    } catch (err) {
      toast(err.message);
    }
  }

  // ------------------------------------------------------------ queue
  /** The queue as the connected iPod sees it: its own entries and those for any iPod. */
  function queueHere() {
    if (state.status === "ready" && state.info) return queue.forDevice(state.info.guid || null);
    return state.target ? queue.forDevice(state.target) : queue.list();
  }

  /**
   * Draw the queue panel: the songs waiting for the connected iPod, or, with
   * none connected, for the iPod planned for (every entry when none is chosen).
   * Each can be removed, "Clear queue" empties what is shown; a select picks
   * the iPod to plan for, and a note counts songs waiting for other iPods.
   * Ends by updating the sync summary.
   */
  function paintQueue() {
    const connected = state.status === "ready" && !!state.info;
    const guid = connected ? state.info.guid || null : state.target;
    const items = queueHere();
    const elsewhere = guid ? queue.waitingElsewhere(guid) : [];
    const nameOf = (g) => devices.nameOf(g, state.known.devices);
    // Without an iPod: which one the queue is shown for (a select with several known).
    const planning = !connected && state.known.devices.length
      ? h("label.ipod-plan-for", h("span.ipod-muted", "for"),
          h("select.select.select-small", { "aria-label": "Show the queue for which iPod",
            onchange: (ev) => setTarget(ev.target.value || null) },
            h("option", { value: "", selected: !state.target || null }, "any iPod"),
            state.known.devices.map((d) => h("option", { value: d.guid, selected: d.guid === state.target || null }, d.name))))
      : null;
    mount(queuePanel,
      h("h2.section-title", icon("tray-arrow-down"), "Queue", h("span.count", num(items.length)), planning),
      items.length
        ? [
            h("ol.ipod-queue", items.map((t) => h("li.ipod-queue-row",
              h("span.ipod-queue-main", h("span.ellipsis", t.title), h("span.ipod-muted.ellipsis", t.artist,
                t.device ? h("span.ipod-queue-dev", { title: "Only for this iPod" }, nameOf(t.device)) : null)),
              h("button.icon-btn", { type: "button", "aria-label": `Remove ${t.title} from the queue`,
                onclick: () => queue.remove(t.path, t.device || null) }, icon("x"))))),
            h("div.hero-actions", h("button.btn.btn-ghost.btn-small", {
              type: "button",
              onclick: async () => {
                if (!await confirmBox({ title: `Empty the queue (${plural(items.length, "song")})?`, text: "Nothing is taken off the iPod; the songs are only no longer waiting to be copied.",
                  okLabel: "Clear queue", danger: true })) return;
                if (guid) queue.clearFor(guid); else queue.clear();
              },
            }, icon("trash"), "Clear queue")),
          ]
        : h("p.ipod-muted", "Nothing queued. Use \"Add to iPod\" on an album, an artist, a song or your favourites."),
      elsewhere.length
        ? h("p.ipod-muted", `${plural(elsewhere.length, "song")} waiting for other iPods: ` +
            [...new Set(elsewhere.map((t) => nameOf(t.device)))].join(", ") + ".")
        : null,
    );
    paintSync();
  }

  // ------------------------------------------------------------ device tracks
  const filter = h("input.input.filter-input", { type: "search", placeholder: "Filter by title, artist or album", "aria-label": "Filter iPod tracks" });
  filter.addEventListener("input", debounce(() => { state.q = filter.value.trim().toLowerCase(); paintTracks(); }, 180));
  const tabs = h("div.seg", { role: "tablist" }, KINDS.map(([k, label]) =>
    h("button.seg-btn", { type: "button", role: "tab", dataset: { kind: k }, onclick: () => { state.kind = k; paintTracks(); } }, label)));
  const tableSlot = h("div");
  const actions = h("div.ipod-track-actions");

  // Row selection by click: plain click picks that row alone (a click on the
  // only selected row clears it), Ctrl/Cmd toggles it, Shift takes the range
  // from the last clicked row.
  let lastPick = -1;
  /** Apply a click on row `idx` of the rows shown to `state.selected` (rules
   *  above) and repaint the table. */
  function pickRow(shown, idx, ev) {
    const id = shown[idx].id;
    if (ev.shiftKey && lastPick >= 0) {
      const [a, b] = [Math.min(lastPick, idx), Math.max(lastPick, idx)];
      if (!(ev.ctrlKey || ev.metaKey)) state.selected.clear();
      for (let i = a; i <= b; i++) state.selected.add(shown[i].id);
    } else if (ev.ctrlKey || ev.metaKey) {
      state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
      lastPick = idx;
    } else {
      const only = state.selected.size === 1 && state.selected.has(id);
      state.selected.clear();
      if (!only) state.selected.add(id);
      lastPick = idx;
    }
    paintTracks();
  }

  /** The iPod's tracks that pass the current tab and filter: a kind tab keeps only
   *  that kind, "All" keeps everything; the filter text is looked for in title,
   *  artist and album. */
  function visibleTracks() {
    const all = state.info ? state.info.tracks : [];
    return all.filter((t) => {
      if (state.kind !== "all" && t.kind !== state.kind) return false;
      if (!state.q) return true;
      return `${t.title} ${t.artist} ${t.album}`.toLowerCase().includes(state.q);
    });
  }

  /**
   * "Playlists" tab of "On the iPod": every playlist on the device with its
   * songs (folded), as the iPod shows them. The filter matches list names and
   * song titles. Which lists come from this Music Dash is in the panel above.
   */
  function paintIpodPlaylists() {
    const byId = new Map(state.info.tracks.map((t) => [t.id, t]));
    const lists = (state.info.playlists || []).map((pl) => {
      const songs = (pl.track_ids || []).map((id) => byId.get(id)).filter(Boolean);
      const hit = !state.q || pl.name.toLowerCase().includes(state.q)
        || songs.some((t) => `${t.title} ${t.artist} ${t.album}`.toLowerCase().includes(state.q));
      return { ...pl, songs, hit };
    }).filter((pl) => pl.hit);
    mount(actions, markedLists.size
      ? h("span.ipod-muted", `${plural(markedLists.size, "playlist")} will be taken off the iPod on the next sync. Right-click a list to change that.`)
      : h("span.ipod-muted", "Right-click a list to take it off the iPod."));
    mount(tableSlot, lists.length
      ? h("div.ipod-pl-list", lists.map((pl) => {
          const el = h(`details.ipod-pl${markedLists.has(pl.id) ? ".is-marked" : ""}`,
            h("summary", icon("playlist"), h("span.ipod-pl-name.ellipsis", pl.name),
              h("span.ipod-muted", plural(pl.count, "song")),
              markedLists.has(pl.id) ? h("span.ipod-remove-tag", "Will be removed") : null, icon("caret-down")),
            h("ol.ipod-pl-songs", pl.songs.map((t) => h("li",
              h("span.ellipsis", t.title || "(no title)"), h("span.ipod-muted.ellipsis", t.artist || ""),
              h("span.num.ipod-muted", clock((t.length_ms || 0) / 1000))))),
            pl.count > pl.songs.length ? h("p.ipod-muted", `${plural(pl.count - pl.songs.length, "entry points", "entries point")} at songs that are not on the iPod any more.`) : null);
          attachMenu(el, () => listMenu(pl), { title: pl.name });
          return el;
        }))
      : emptyState("playlist", "No playlists", state.q ? "No playlist on the iPod matches the filter." : "No playlists on the iPod yet. Switch on \"iPod\" for a list on the Playlists page and sync."));
  }

  /** Right-click menu of a playlist on the iPod: take it off (on the next sync) or keep it. */
  function listMenu(pl) {
    if (markedLists.has(pl.id)) {
      return [{ label: "Keep on the iPod", icon: "arrow-u-up-left", onclick: () => { markedLists.delete(pl.id); paintTracks(); paintSync(); } }];
    }
    return [{ label: "Remove from iPod", icon: "trash", note: "next sync", onclick: () => markList(pl) }];
  }

  // A list synced from this server would come straight back: its "iPod" switch
  // is turned off here as well, so the removal sticks.
  async function markList(pl) {
    markedLists.add(pl.id);
    paintTracks();
    paintSync();
    try {
      const map = await readMap();
      const key = Object.keys(map.playlists).find((k) => isMine(k) && map.playlists[k].ipod_id === pl.id);
      if (!key) return;
      const id = key.slice(key.indexOf("#") + 1);
      await api.patch(`playlists/${id}`, { ipod: false });
      toast(`"${pl.name}" is taken off the iPod on the next sync; its iPod switch here is now off.`);
      playlistsPanel.refresh();
    } catch (err) {
      toast(`"${pl.name}" is taken off on the next sync. (${err.message})`);
    }
  }

  /** Right-click menu of a track row: remove / keep it (or the whole selection it is part of). */
  function rowMenu(t) {
    const ids = state.selected.has(t.id) && state.selected.size > 1 ? [...state.selected] : [t.id];
    const n = ids.length > 1 ? ` (${num(ids.length)})` : "";
    const items = [];
    if (ids.every((id) => marked.has(id))) {
      items.push({ label: `Keep on the iPod${n}`, icon: "arrow-u-up-left",
        onclick: () => { ids.forEach((id) => marked.delete(id)); state.selected.clear(); paintTracks(); paintSync(); } });
    } else {
      items.push({ label: `Remove from iPod${n}`, icon: "trash", note: "next sync",
        onclick: () => { ids.forEach((id) => marked.add(id)); state.selected.clear(); paintTracks(); paintSync(); } });
    }
    const missing = ids.map((id) => (state.info?.tracks || []).find((x) => x.id === id)).filter((x) => x && x.kind === "music" && !x.in_library);
    if (missing.length && isAdmin()) {    // copying into the library is for admins
      items.push({ sep: true }, { label: `Add to this Music Dash${missing.length > 1 ? ` (${num(missing.length)})` : ""}`, icon: "download-simple",
        note: "copy from the iPod", onclick: () => addToLibrary(missing) });
    }
    const rated = ids.map((id) => (state.info?.tracks || []).find((x) => x.id === id)).filter((x) => x && x.rating && x.in_library);
    if (rated.length) {
      items.push({ sep: true }, { label: `Import rating${rated.length > 1 ? `s (${num(rated.length)})` : ""} from the iPod`, icon: "star-half",
        note: "into this Music Dash", onclick: () => importRatings(rated, true) });
    }
    return items;
  }

  /** Copy the ratings the iPod holds into this Music Dash for songs it knows. */
  async function importRatings(tracks, overwrite = false) {
    try {
      const r = await api.post("ratings/import", { items: tracks.map((t) => ({ artist: t.artist, title: t.title, rating: t.rating })), overwrite });
      reloadRatings();
      toast(`${plural(r.set, "rating")} imported` + (r.kept ? `, ${num(r.kept)} already rated here` : "") + (r.unknown ? `, ${num(r.unknown)} not in this library` : ""));
    } catch (err) {
      toast(err.message);
    }
  }

  /**
   * Draw the list under "On the iPod": the counts on the tabs, then the table
   * of tracks that pass the tab and filter (at most MAX_ROWS rows) with
   * checkboxes, removal marks and row menus, and the action row. The
   * Playlists tab is drawn by paintIpodPlaylists instead. With no iPod read
   * the whole panel is emptied.
   */
  function paintTracks() {
    if (!state.info) { mount(tracksPanel); return; }
    const all = state.info.tracks;
    const counts = { all: all.length, playlist: (state.info.playlists || []).length };
    all.forEach((t) => { counts[t.kind] = (counts[t.kind] || 0) + 1; });
    tabs.querySelectorAll(".seg-btn").forEach((b) => {
      b.setAttribute("aria-selected", String(b.dataset.kind === state.kind));
      b.dataset.count = num(counts[b.dataset.kind] || 0);
    });
    if (state.kind === "playlist") { paintIpodPlaylists(); return; }

    const rows = visibleTracks();
    const shown = rows.slice(0, MAX_ROWS);
    const selectAll = h("input.ipod-check", {
      type: "checkbox", "aria-label": "Select all shown tracks",
      onchange: (ev) => { shown.forEach((t) => ev.target.checked ? state.selected.add(t.id) : state.selected.delete(t.id)); paintTracks(); },
    });
    selectAll.checked = shown.length > 0 && shown.every((t) => state.selected.has(t.id));

    mount(tableSlot, rows.length
      ? [
          h("table.tracks.ipod-tracks",
            h("thead", h("tr",
              h("th", selectAll), h("th", "Title"), h("th.hide-sm", "Album"), h("th.hide-sm", "Kind"),
              h("th.r.hide-sm", "Size"), h("th.r", "Length"))),
            h("tbody", shown.map((t, idx) => {
              const box = h("input.ipod-check", {
                type: "checkbox", "aria-label": `Select ${t.title}`,
                onchange: (ev) => { ev.target.checked ? state.selected.add(t.id) : state.selected.delete(t.id); lastPick = idx; paintTracks(); },
              });
              box.checked = state.selected.has(t.id);
              const tr = h(`tr${marked.has(t.id) ? ".is-marked" : ""}${state.selected.has(t.id) ? ".is-selected" : ""}`, {
                // Click selects the row (Ctrl adds, Shift takes the range from the last click).
                onclick: (ev) => {
                  if (ev.target.closest("input, button, a")) return;
                  if (ev.shiftKey) window.getSelection()?.removeAllRanges();
                  pickRow(shown, idx, ev);
                },
              },
                h("td", box),
                h("td.t-main", h("span.t-title.ellipsis", t.title || "(no title)", t.rating ? stars(t.rating, { className: "stars stars-inline" }) : null),
                  h("span.t-sub.ellipsis", t.artist || "",
                    t.kind === "music" && !t.in_library ? h("span.ipod-missing-tag", { title: "This Music Dash does not have this song" }, "Not in this MD") : null)),
                h("td.hide-sm", h("div.ellipsis", t.album || "")),
                h("td.hide-sm.t-muted", marked.has(t.id) ? h("span.ipod-remove-tag", "Will be removed")
                  : t.kind === "podcast" && t.play_count > 0 ? `${KIND_LABEL.podcast} · played` : KIND_LABEL[t.kind] || t.kind),
                h("td.r.num.t-muted.hide-sm", bytes(t.size)),
                h("td.r.num.t-muted", clock((t.length_ms || 0) / 1000)));
              attachMenu(tr, () => rowMenu(t), { title: t.title || "(no title)" });
              return tr;
            })),
          ),
          rows.length > shown.length
            ? h("p.ipod-muted", `Showing ${num(shown.length)} of ${num(rows.length)}. Use the filter to find the rest.`) : null,
        ]
      : emptyState("device-mobile-speaker", "Nothing here", state.q ? "No tracks on the iPod match the filter." : "No tracks of this kind on the iPod."));
    paintActions();
  }

  // Songs on the iPod this server does not have: selected ones, else all of them.
  async function addToLibrary(tracks, btn = null) {
    if (!tracks.length) return;
    if (!await confirmBox({ title: `Copy ${plural(tracks.length, "song")} from the iPod into this library?`,
      text: "They are filed as Artist/Album, like an import.", okLabel: "Copy" })) return;
    // Progress goes on the button that started it; from a row menu there is none, so it is a toast.
    const say = btn ? (text) => { btn.textContent = text; } : toast;
    if (btn) btn.disabled = true;
    try {
      const r = await uploadTracks(tracks, (n, total, t) => say(`Copying ${n}/${total}: ${t.title}`));
      toast(`Added ${plural(r.added, "song")}` + (r.already ? `, ${num(r.already)} were already there` : "") +
        (r.failed.length ? `, ${r.failed.length} failed (${r.failed[0]})` : ""));
      await loadDevice();
    } catch (err) {
      toast(err.message);
    }
    if (btn) btn.disabled = false;
  }

  /**
   * Draw the action row above the track table: mark the selection for removal
   * or keep it, on the Podcasts tab "Remove all podcasts" and "Remove played",
   * "Add to this MD" for songs this library lacks (the selected ones, else all
   * of them), "Import ratings", and how many tracks the next sync removes.
   */
  function paintActions() {
    const all = state.info ? state.info.tracks : [];
    const missing = all.filter((t) => t.kind === "music" && !t.in_library);
    const missingSel = missing.filter((t) => state.selected.has(t.id));
    const addSet = missingSel.length ? missingSel : missing;
    const addBtn = missing.length && isAdmin() ? h("button.btn.btn-ghost.btn-small", {
      type: "button", title: "Copy songs this Music Dash does not have from the iPod into the library",
      onclick: (ev) => addToLibrary(addSet, ev.currentTarget),
    }, icon("download-simple"), missingSel.length ? `Add to this MD (${num(missingSel.length)})` : `Add all missing to this MD (${num(missing.length)})`) : null;
    const rated = all.filter((t) => t.rating && t.in_library);
    const ratedBtn = rated.length ? h("button.btn.btn-ghost.btn-small", {
      type: "button", title: "Copy the star ratings on the iPod into this Music Dash (songs already rated here are kept)",
      onclick: () => importRatings(rated),
    }, icon("star-half"), `Import ratings from iPod (${num(rated.length)})`) : null;
    // Podcasts tab: clear the lot, or only the played episodes, in one click.
    const pods = state.kind === "podcast" ? all.filter((t) => t.kind === "podcast" && !marked.has(t.id)) : [];
    const played = pods.filter((t) => t.play_count > 0);
    const markAll = (list) => { list.forEach((t) => marked.add(t.id)); state.selected.clear(); paintTracks(); paintSync(); };
    const podBtns = pods.length ? [
      h("button.btn.btn-ghost.btn-small", { type: "button", title: "Mark every podcast episode on the iPod for removal", onclick: () => markAll(pods) },
        icon("broom"), `Remove all podcasts (${num(pods.length)})`),
      played.length ? h("button.btn.btn-ghost.btn-small", { type: "button", title: "Mark the episodes the iPod has played for removal", onclick: () => markAll(played) },
        icon("check-circle"), `Remove played (${num(played.length)})`) : null,
    ] : [];
    const sel = [...state.selected];
    const toMark = sel.filter((id) => !marked.has(id));
    const toKeep = sel.filter((id) => marked.has(id));
    mount(actions,
      h("button.btn.btn-ghost.btn-small", {
        type: "button", disabled: !toMark.length || null,
        onclick: () => { toMark.forEach((id) => marked.add(id)); state.selected.clear(); paintTracks(); paintSync(); },
      }, icon("trash"), toMark.length ? `Remove from iPod (${num(toMark.length)})` : "Remove from iPod"),
      toKeep.length ? h("button.btn.btn-ghost.btn-small", {
        type: "button",
        onclick: () => { toKeep.forEach((id) => marked.delete(id)); state.selected.clear(); paintTracks(); paintSync(); },
      }, icon("arrow-u-up-left"), `Keep (${num(toKeep.length)})`) : null,
      ...podBtns,
      addBtn,
      ratedBtn,
      marked.size ? h("span.ipod-muted", `${plural(marked.size, "track")} will be removed on the next sync.`) : null,
    );
  }

  /** Build the "On the iPod" panel (heading with the track count, kind tabs,
   *  filter, action row, table slot) and fill it; empty when no iPod is read. */
  function paintTrackPanel() {
    if (!state.info) { mount(tracksPanel); return; }
    mount(tracksPanel,
      h("h2.section-title", icon("device-mobile-speaker"), "On the iPod", h("span.count", num(state.info.tracks.length))),
      h("div.toolbar", tabs, h("div.filter-wrap", icon("magnifying-glass"), filter)),
      actions, tableSlot);
    paintTracks();
  }

  // ------------------------------------------------------------ sync
  /**
   * Bring the sync row up to date: "Sync now" is enabled only with a read iPod,
   * no run in progress and something to do; Stop shows during a run; the
   * summary line says what the next sync would do (songs to add, tracks and
   * playlists to remove, playlists to update, ratings to push) or why not.
   */
  function paintSync() {
    const n = queueHere().length;
    const ready = state.status === "ready" && !!state.info;
    const lists = playlistChanges + markedLists.size;
    const toRate = state.info ? ratingsToPush(state.info.tracks) : 0;
    // Copies from the earlier AAC encoder (they crackle on some iPods): a sync makes them again as MP3.
    const redo = state.info ? state.info.tracks.filter((t) => t.reencode && !marked.has(t.id)).length : 0;
    syncBtn.disabled = !ready || !!runState.running || (!n && !marked.size && !state.podcastAuto && !lists && !toRate && !redo);
    stopBtn.hidden = !runState.running;
    syncSummary.textContent = runState.running ? "Syncing… keep the iPod plugged in."
      : !ready ? "Connect the iPod to sync."
      : !n && !marked.size && !lists && !toRate && !redo ? (state.podcastAuto ? "The queue is empty; a sync brings the podcasts up to date."
        : "Nothing to do: the queue is empty and no tracks are marked for removal.")
      : [n ? `${plural(n, "song")} to add (songs already on the iPod are skipped)` : null,
         marked.size ? `${plural(marked.size, "track")} to remove` : null,
         playlistChanges ? `${plural(playlistChanges, "playlist")} to update` : null,
         markedLists.size ? `${plural(markedLists.size, "playlist")} to take off` : null,
         toRate ? `${plural(toRate, "rating")} to push` : null,
         redo ? `${plural(redo, "converted song")} to replace with a new MP3 copy (the earlier AAC copies crackled)` : null].filter(Boolean).join(", ") + ".";
  }

  /** Repaint every panel of the page from `state`. */
  function paintAll() {
    playlistsPanel.refresh();
    paintDevice();
    paintQueue();
    paintTrackPanel();
    paintSync();
  }

  /** Show a run's progress (`run` as in ipod/runstate.js) in this page's progress
   *  block: subscribes to it, shows its last progress at once, and unsubscribes
   *  when the page is left. */
  function follow(run) {
    const listener = (p) => { if (isActive(token)) progress.update(p); };
    run.listeners.add(listener);
    if (run.last) listener(run.last);
    onCleanup(() => run.listeners.delete(listener));
  }

  // podcastsOnly: the automatic podcast run, which leaves the queue and the marks
  // alone. auto: the automatic full run, which leaves only the removal marks alone.
  async function runSync({ podcastsOnly = false, auto = false } = {}) {
    if (runState.running) return;
    const ctrl = new AbortController();
    const run = { listeners: new Set(), last: null, ctrl };
    runState.running = run;
    mount(result);
    progress.reset();
    follow(run);
    paintSync();
    window.addEventListener("beforeunload", warnOnLeave);
    try {
      const r = await sync({
        queuePaths: podcastsOnly ? [] : (guid) => queue.forDevice(guid).map((t) => t.path),
        removeIds: podcastsOnly || auto ? [] : [...marked],
        replaceOld: !podcastsOnly && !auto,   // copies from the earlier AAC encoder are made again as MP3
        dropPlaylistIds: podcastsOnly || auto ? [] : [...markedLists],
        signal: ctrl.signal,
        onLock: askLock,
        onProgress: (p) => { run.last = p; run.listeners.forEach((fn) => fn(p)); },
      });
      if (!podcastsOnly && !auto) { marked.clear(); markedLists.clear(); }  // the automatic runs leave the marks alone
      const parts = resultParts(r);
      toast(parts.join(", "));
      if (isActive(token)) {
        mount(result, h("p.ipod-done", icon("check-circle", "fill"), `${parts.join(", ")}.`),
          r.artworkWarning ? h("p.ipod-muted", icon("warning-circle"), ` ${r.artworkWarning} The songs are on the iPod; try "Add covers".`) : null,
          ejectNote());
      }
    } catch (err) {
      const msg = err.name === "AbortError"
        ? "Sync stopped. Songs copied in this run were deleted again; the iPod is unchanged."
        : `${err.message} The iPod's song list was not changed.`;
      toast(err.name === "AbortError" ? "Sync stopped" : err.message);
      if (isActive(token)) mount(result, errorBox(msg));
    } finally {
      window.removeEventListener("beforeunload", warnOnLeave);
      runState.running = null;
      if (isActive(token)) loadDevice();
    }
  }
  syncBtn.addEventListener("click", () => runSync());

  // "Add covers to iPod": only the cover-art step, for every track without art.
  async function runCovers() {
    if (runState.running) return;
    const ctrl = new AbortController();
    const run = { listeners: new Set(), last: null, ctrl };
    runState.running = run;
    mount(result);
    progress.reset();
    follow(run);
    paintSync();
    paintDevice();
    window.addEventListener("beforeunload", warnOnLeave);
    const emit = (p) => { run.last = p; run.listeners.forEach((fn) => fn(p)); };
    try {
      emit({ phase: "artwork" });
      const r = await addCoversOnly({
        signal: ctrl.signal,
        onLock: askLock,
        onProgress: (p) => emit({ phase: "artwork", ...p }),
      });
      emit({ phase: "done" });
      const msg = `Covers added for ${plural(r.linked, "track")} (${plural(r.images, "new image")})` +
        (r.noCover ? `; ${plural(r.noCover, "track")} without a cover in this Music Dash` : "");
      toast(msg);
      if (isActive(token)) mount(result, h("p.ipod-done", icon("check-circle", "fill"), `${msg}.`), ejectNote());
    } catch (err) {
      const msg = err.name === "AbortError" ? "Cover step stopped. Covers added so far stay on the iPod." : `Adding covers failed: ${err.message}`;
      toast(msg);
      if (isActive(token)) mount(result, errorBox(msg));
    } finally {
      window.removeEventListener("beforeunload", warnOnLeave);
      runState.running = null;
      if (isActive(token)) loadDevice();
    }
  }

  // After iTunes (or another program) rewrote the song list: queue the songs it
  // removed, from Music Dash's backup. Podcasts come back by themselves at the next sync.
  async function reAddLost() {
    const info = state.info;
    if (!info) return;
    try {
      const lost = await lostSinceBackup(info);
      if (!lost) { toast("There is no Music Dash backup on this iPod to compare with."); return; }
      const here = lost.music.filter((t) => t.in_library).length;
      if (!lost.music.length && !lost.podcasts) { toast("Nothing is missing compared with the backup."); return; }
      const text = `${plural(lost.music.length, "song")} (${here} in this library) and ${plural(lost.podcasts, "podcast episode")} were removed.\n\n` +
        (here ? `Queue the ${plural(here, "song")} for this iPod? ` : "") +
        (lost.podcasts ? "Podcast episodes come back by themselves at the next sync." : "");
      if (!await confirmBox({ title: "Removed since the last Music Dash sync", text, okLabel: here ? "Queue them" : "OK" })) return;
      const r = await requeueLost(lost, info.guid || null);
      toast(`${plural(r.queued, "song")} queued` + (r.notHere.length ? `; ${plural(r.notHere.length, "song")} not in this library: ${r.notHere.slice(0, 3).map((t) => t.title).join(", ")}` : ""));
      paintQueue();
    } catch (err) {
      toast(err.message);
    }
  }

  // "Repair": make the song list and the files agree again (ipod/health.js).
  async function runRepair() {
    const hl = state.health;
    if (runState.running || !hl) return;
    const lost = hl.missing.filter((t) => !hl.orphans.some((o) => o.size === t.size));
    if (!await confirmBox({ title: "Repair the song list?",
      text: `${plural(hl.missing.length, "track")} without a file: those with a stray file of the same size are relinked, ` +
        `the rest (about ${lost.length}) are dropped and must be synced again.\n` +
        `${plural(hl.orphans.length, "stray file")} (${bytes(hl.bytes)}): the ones not relinked are deleted.\n\n` +
        "A backup of the song list is made first.",
      okLabel: "Repair", danger: true })) return;
    const run = { listeners: new Set(), last: null, ctrl: new AbortController() };
    runState.running = run;
    mount(result);
    progress.reset();
    follow(run);
    paintSync();
    paintDevice();
    window.addEventListener("beforeunload", warnOnLeave);
    const emit = (p) => { run.last = p; run.listeners.forEach((fn) => fn(p)); };
    try {
      emit({ phase: "writing" });
      const r = await repair({
        health: hl,
        onLock: askLock,
      });
      emit({ phase: "done" });
      const msg = `Repaired: ${plural(r.relinked, "track")} relinked, ${r.dropped} dropped, ${plural(r.deleted, "stray file")} deleted; ${plural(r.tracks, "track")} on the iPod`;
      toast(msg);
      if (isActive(token)) mount(result, h("p.ipod-done", icon("check-circle", "fill"), `${msg}.`), ejectNote());
    } catch (err) {
      toast(`Repair failed: ${err.message}`);
      if (isActive(token)) mount(result, errorBox(`Repair failed: ${err.message}`));
    } finally {
      window.removeEventListener("beforeunload", warnOnLeave);
      runState.running = null;
      if (isActive(token)) loadDevice();
    }
  }

  // Once per connection (page load or plug-in), as soon as the iPod is readable:
  // the full sync (minus removals) when "Sync when connected" is on, else only
  // podcasts with auto-sync.
  async function autoSync() {
    if (runState.running || state.status !== "ready" || !state.info) return;
    state.podcastAuto = await anyAutoSync();
    if (!isActive(token)) return;
    paintSync();
    if (autoSynced || runState.running) return;
    if (autoAll()) {
      autoSynced = true;
      runSync({ auto: true });
    } else if (state.podcastAuto) {
      autoSynced = true;
      runSync({ podcastsOnly: true });
    }
  }
  stopBtn.addEventListener("click", () => runState.running?.ctrl.abort());

  onCleanup(queue.onQueueChange(() => paintQueue()));
  queue.load({ fresh: true }).catch(() => {});   // songs queued on another computer
  if (runState.running) follow(runState.running);
  loadDevice();

  // Plugging the iPod in while this page is open: with the drive permission
  // kept, look for it every few seconds and read it when it is back, so the
  // automatic sync (podcasts with auto-sync, or everything with "Sync when
  // connected") starts without a click. Unplugging it is noticed the same way,
  // so the next time it is plugged in counts as a new connection.
  const WATCH_MS = 8000;
  const watch = setInterval(async () => {
    if (!isActive(token) || runState.running) return;
    if (state.status === "missing") {
      if ((await device.restore().catch(() => "missing")) !== "ready") return;
      autoSynced = false;
      loadDevice();
    } else if (state.status === "ready" && !(await device.stillThere())) {
      autoSynced = false;
      loadDevice();
    }
  }, WATCH_MS);
  onCleanup(() => clearInterval(watch));

  // A sync started elsewhere (the automatic podcast sync, ipod/autosync.js, or
  // Home's iPod card, ipod/session.js):
  // show its progress here and re-read the iPod when it is done.
  const onSync = (ev) => {
    if (!isActive(token)) return;
    if (ev.detail.phase === "start") { mount(result); progress.reset(); follow(ev.detail.run); paintSync(); return; }
    const { summary, failed, from } = ev.detail.run;
    const bad = failed || (summary || "").includes("failed");
    if (summary) mount(result, h("p.ipod-done", icon(bad ? "warning-circle" : "check-circle", "fill"), ` ${summary} (${from ? `started on ${from}` : "automatic"}, ${new Date().toLocaleTimeString()})`));
    loadDevice();
  };
  window.addEventListener("md:ipod-sync", onSync);
  onCleanup(() => window.removeEventListener("md:ipod-sync", onSync));
});
