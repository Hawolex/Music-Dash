// "#/home": the start page of the Future theme. One screen with what is going
// on right now: the playing track with its controls, the iPod, what is up
// next, the playlists, the podcasts with new episodes, the newest albums and
// the albums played last.
// Every card works on the same data as the page it links to; nothing is
// stored here.

import { api } from "../api.js";
import { currentUser } from "../auth.js";
import { cover, h, icon, mount, toast } from "../dom.js";
import { ago, clock, driveBytes, num, plural } from "../format.js";
import * as device from "../ipod/device.js";
import * as active from "../ipod/active.js";
import * as devices from "../ipod/devices.js";
import * as ipodQueue from "../ipod/queue.js";
import { runState } from "../ipod/runstate.js";
import * as session from "../ipod/session.js";
import { capacity, usedBytes } from "../ipod/space.js";
import { ejectNote, progressBlock } from "../ipod/ui.js";
import { modeButtons } from "../playermodes.js";
import {
  albumHref, artistHref, clearUpcoming, current, isPlaying, next, onChange, onQueueChange, onTime,
  playAt, playQueue, prev, progress, queueState, seekTo, toggle,
} from "../player.js";
import { isActive, onCleanup, route } from "../router.js";
import { isShared } from "./playlistshare.js";
import { albumTile, albumTracks, artistTracks } from "../tiles.js";

const ROWS = 5;   // rows shown in the queue, playlist and podcast cards

/** A card of the start page: a heading with an icon, an optional count and an
 *  optional action on the right, then the body. `wide` names its kind ("now",
 *  "ipod", "third" or "full"); the grid slot around it decides its place. With
 *  `href` the heading is a link to the page the card is about. */
function card(wide, iconName, title, { count = null, action = null, href = null } = {}, ...body) {
  return h(`section.home-card.is-${wide}`,
    h("header.home-card-head",
      h("h2.home-card-title", icon(iconName), href ? h("a.home-card-link", { href }, title) : h("span", title),
        count === null ? null : h("span.count", num(count))),
      action),
    ...body);
}

/** One line of a card's list: a picture or icon, two lines of text, something
 *  on the right, and what a click on the row does (a link or a button). */
function row({ art, title, sub, side = null, href = null, onclick = null, on = false }) {
  const inner = [art, h("span.home-row-text", h("span.home-row-title.ellipsis", title), sub ? h("span.home-row-sub.ellipsis", sub) : null)];
  const main = href ? h("a.home-row-main", { href }, inner) : h("button.home-row-main", { type: "button", onclick }, inner);
  return h(`li.home-row${on ? ".is-on" : ""}`, main, side);
}

/** The picture of a queue item: its own cover address where it carries one
 *  (podcast episodes), otherwise the cover of the library file. */
const artOf = (t, size) => (t.cover ? h("img", { src: t.cover, alt: "", width: size, height: size })
  : cover({ track: t.path }, { size, alt: "" }));

/** The text shown in a card that has nothing to list. */
const none = (text) => h("p.home-none", text);

/** Start playing the newest additions: the songs of the latest albums (or of
 *  an artist's loose singles) from the "recently added" list. */
async function playNewest(recent) {
  const lists = await Promise.all(recent.slice(0, 6).map((r) => (
    r.dir === "Mix" ? artistTracks(r.artist).then((t) => t.filter((x) => x.path === r.first_path)) : albumTracks(r.artist, r.dir))));
  const tracks = lists.flat();
  if (!tracks.length) { toast("Nothing to play yet"); return; }
  playQueue(tracks, 0);
}

/** The "Now playing" card. With a track loaded: its cover, title, artist and
 *  album, a seek bar and the transport buttons (shuffle, previous, play/pause,
 *  next, repeat). With nothing loaded: a button that starts the newest music. */
function nowPlaying(getRecent) {
  const body = h("div.home-now-body");
  const seek = h("input.range", { type: "range", min: 0, max: 1000, value: 0, step: 1, "aria-label": "Seek" });
  const cur = h("span.time", "0:00");
  const dur = h("span.time", "0:00");
  let dragging = false;
  seek.addEventListener("input", () => { dragging = true; });
  seek.addEventListener("change", () => { seekTo((seek.value / 1000) * progress().dur); dragging = false; });
  const playBtn = h("button.play-btn.home-play", { type: "button", onclick: toggle });

  /** Move the seek bar and the two clocks to the playback position. */
  function paintTime() {
    const p = progress();
    cur.textContent = clock(p.cur);
    dur.textContent = clock(p.dur);
    if (dragging) return;
    seek.value = p.dur ? Math.round((1000 * p.cur) / p.dur) : 0;
    seek.style.setProperty("--fill", `${p.dur ? (100 * p.cur) / p.dur : 0}%`);
  }
  /** Rebuild the card for the loaded track and the play state. */
  function paint() {
    const t = current();
    if (!t) {
      mount(body, h("div.home-now-empty",
        h("div.home-now-cover.is-empty", icon("music-notes")),
        h("div.home-now-meta",
          h("p.home-now-title", "Nothing playing"),
          h("p.home-now-sub", "Start with the newest music in the library, or pick anything from Search."),
          h("div.home-now-actions",
            h("button.btn.btn-primary", { type: "button", onclick: async (ev) => {
              ev.currentTarget.disabled = true;
              try { await playNewest(await getRecent()); } catch (err) { toast(err.message); }
            } }, icon("play", "fill"), "Play the newest music"),
            h("a.btn.btn-ghost", { href: "#/search" }, icon("magnifying-glass"), "Search")))));
      return;
    }
    mount(playBtn, icon(isPlaying() ? "pause" : "play", "fill"));
    playBtn.setAttribute("aria-label", isPlaying() ? "Pause" : "Play");
    mount(body,
      h("a.home-now-cover", { href: "#/now", "aria-label": "Open the Now playing page", title: "Open the Now playing page" },
        t.cover ? h("img", { src: t.cover, alt: "" }) : cover({ track: t.path }, { size: 320, eager: true, alt: "" })),
      h("div.home-now-meta",
        h("p.home-now-label", isPlaying() ? "Now playing" : "Paused"),
        h("p.home-now-title.ellipsis", { title: t.title }, t.title || t.filename),
        t.folder_artist ? h("a.home-now-sub.ellipsis", { href: artistHref(t.folder_artist) }, t.artist || t.folder_artist) : h("p.home-now-sub.ellipsis", t.artist || ""),
        t.album && t.album_dir && t.album_dir !== "Mix" && t.folder_artist
          ? h("a.home-now-album.ellipsis", { href: albumHref(t) }, t.album) : null,
        h("div.home-scrub", cur, seek, dur),
        h("div.home-transport",
          ...modeButtons().slice(0, 1),
          h("button.icon-btn", { type: "button", "aria-label": "Previous track", onclick: prev }, icon("skip-back", "fill")),
          playBtn,
          h("button.icon-btn", { type: "button", "aria-label": "Next track", onclick: next }, icon("skip-forward", "fill")),
          ...modeButtons().slice(1))));
    paintTime();
  }
  onCleanup(onChange(paint));
  onCleanup(onQueueChange(paint));
  onCleanup(onTime(paintTime));
  paint();
  return card("now", "waveform", "Now playing", {}, body);
}

/** The "Queue" card: the next few songs after the playing one (a click plays
 *  one), how many wait in all, and "Clear" for everything after the current.
 *  Returns its grid slot, which is repainted whenever the queue changes. */
function queueCard() {
  const slot = h("div.home-slot.home-third");
  /** Rebuild the card from the play queue. */
  function paint() {
    const { items, index } = queueState();
    const upcoming = items.slice(index + 1);
    const list = upcoming.slice(0, ROWS).map((t, k) => row({
      art: artOf(t, 80),
      title: t.title || t.filename, sub: t.artist || t.folder_artist,
      side: h("span.home-row-side", clock(t.length_s)),
      onclick: () => playAt(index + 1 + k),
    }));
    mount(slot, card("third", "queue", "Queue", {
      count: upcoming.length,
      action: upcoming.length ? h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => { clearUpcoming(); toast("Queue cleared"); } }, "Clear") : null,
    },
    list.length ? h("ul.home-list", list) : none("Nothing up next. \"Play next\" and \"Play later\" in any song's menu add to the queue."),
    upcoming.length > ROWS ? h("button.home-more", { type: "button", onclick: () => document.getElementById("btn-queue")?.click() },
      `Show all ${num(upcoming.length)}`, icon("caret-right")) : null));
  }
  onCleanup(onQueueChange(paint));
  paint();
  return slot;
}

/** The "Playlists" card: my lists (and those shared with me, "by" their owner)
 *  with their song counts; the button on a row plays the list, the row opens it. */
async function playlistCard() {
  const { playlists } = await api.get("playlists");
  const list = playlists.slice(0, ROWS).map((p) => row({
    art: h("span.home-row-icon", icon(isShared(p) ? "users-three" : "playlist")),
    title: p.name, sub: plural(p.tracks ?? p.items ?? 0, "track") + (p.mine ? "" : ` · by ${p.owner}`),
    href: `#/playlist/${p.id}`,
    side: h("button.icon-btn.home-row-play", { type: "button", "aria-label": `Play ${p.name}`, title: "Play", onclick: async () => {
      try {
        const tracks = (await api.get(`playlists/${p.id}`)).tracks || [];
        if (tracks.length) playQueue(tracks, 0); else toast(`${p.name} is empty`);
      } catch (err) { toast(err.message); }
    } }, icon("play", "fill")),
  }));
  return card("third", "playlist", "Playlists", {
    count: playlists.length,
    action: h("a.btn.btn-ghost.btn-small", { href: "#/playlists" }, icon("plus"), "New"),
  },
  list.length ? h("ul.home-list", list) : none("No playlists yet. \"Add to playlist\" in any song's menu starts one."),
  playlists.length > ROWS ? h("a.home-more", { href: "#/playlists" }, `Show all ${num(playlists.length)}`, icon("caret-right")) : null);
}

/** The "Podcasts" card: the shows with unplayed episodes first, each with its
 *  number of new episodes or "Up to date". */
async function podcastCard() {
  const { podcasts } = await api.get("podcasts");
  const sorted = podcasts.slice().sort((a, b) => (b.unplayed || 0) - (a.unplayed || 0) || String(b.latest || "").localeCompare(String(a.latest || "")));
  const list = sorted.slice(0, ROWS).map((p) => row({
    art: h("img", { src: `/api/podcasts/${p.id}/cover?size=160`, alt: "", loading: "lazy", width: 40, height: 40 }),
    title: p.title || p.feed_url,
    sub: p.unplayed ? plural(p.unplayed, "new episode") : "Up to date",
    href: `#/podcasts/${p.id}`,
    side: p.unplayed ? h("span.home-pill", num(p.unplayed)) : h("span.home-ok", { title: "Up to date" }, icon("check-circle", "fill")),
  }));
  return card("third", "microphone", "Podcasts", {
    count: podcasts.length,
    action: h("a.btn.btn-ghost.btn-small", { href: "#/podcasts" }, icon("plus"), "Add"),
  },
  list.length ? h("ul.home-list", list) : none("No podcasts yet. Search for a show on the Podcasts page to subscribe."),
  podcasts.length > ROWS ? h("a.home-more", { href: "#/podcasts" }, `Show all ${num(podcasts.length)}`, icon("caret-right")) : null);
}

/** The picture of a device's model as an <img>, no larger than maxW x maxH and
 *  never blown up past `grow` times its own size (the drawings are small);
 *  null when the model has no picture. */
function modelImage(d, maxW, maxH, grow = 1.6) {
  const src = devices.imageUrl(d);
  if (!src) return null;
  const scale = Math.min(grow, maxW / d.image.width, maxH / d.image.height);
  return h("img.home-ipod-model", {
    src, alt: devices.modelText(d).title || "iPod", decoding: "async",
    width: Math.round(d.image.width * scale), height: Math.round(d.image.height * scale),
  });
}

/** The lines that say which model a device is: the model with its colour and
 *  size, then its numbers. The model is set and changed on the profile page
 *  ("Your iPods"); an iPod that is not identified, or whose colour and size
 *  are not chosen yet, gets a link there. */
function modelLines(d) {
  const { title, facts, numbers } = devices.modelText(d);
  const toProfile = (label) => h("a.home-ipod-set", { href: "#/profile" }, label);
  if (!title) {
    return [h("p.home-ipod-line.home-ipod-unknown",
      d.model_num ? `Model not identified (number ${d.model_num})` : "Model not identified", toProfile("Set it on your profile"))];
  }
  if (!d.order_number) {
    return [
      h("p.home-ipod-line.home-ipod-kind", title),
      h("p.home-ipod-line.home-ipod-unknown", "Colour and size not set", toProfile("Choose on your profile")),
    ];
  }
  return [
    h("p.home-ipod-line.home-ipod-kind", [title, ...facts].join(", ")),
    numbers.length ? h("p.home-ipod-line", `Model ${numbers.join(", ")}`) : null,
  ];
}

/** One of my other iPods as a row: small picture, name, model, when it was last connected. */
function otherIpod(d) {
  const { title } = devices.modelText(d);
  return h("li.home-ipod-other",
    h("span.home-ipod-thumb", modelImage(d, 34, 44, 1) || icon("device-mobile-speaker")),
    h("span.home-ipod-other-text",
      h("span.home-ipod-other-name.ellipsis", d.name),
      h("span.home-ipod-line.ellipsis", `${title || "Model not identified"}, last connected ${ago(d.last_seen)}`)));
}

let lastSync = null;    // the run of the last sync started from this card (session.syncNow), for its outcome line
let stopFollow = null;  // unsubscribes the card's progress block from the run it follows

/** "Connect" on the iPod card: connect the iPod here (session.connect: the
 *  remembered drive or the browser's folder picker), read and register it,
 *  then repaint the card with `reload`. Closing the picker is silent. */
async function connectHere(btn, reload) {
  btn.disabled = true;
  try {
    await session.connect();
  } catch (err) {
    if (err.name !== "AbortError") toast(err.message);
  }
  reload();
}

/** "Sync" on the iPod card: run a sync here (session.syncNow). The card is
 *  repainted when the run has started, to show its progress, and again when
 *  it is over, to show the outcome. */
async function syncHere(reload) {
  if (runState.running) return;
  lastSync = null;
  const over = session.syncNow();
  reload();
  lastSync = await over;
  reload();
}

/** The button in the head of the iPod card: "Stop" while a sync runs, "Sync"
 *  with the iPod connected, else "Connect". A browser that cannot reach a
 *  drive gets a link to the iPod page instead, which explains why. */
function ipodAction(connected, reload) {
  if (!device.supported()) {
    return h("a.btn.btn-small.btn-ghost", { href: "#/ipod" }, icon("plugs-connected"), "Connect");
  }
  if (runState.running) {
    return h("button.btn.btn-small.btn-ghost", { type: "button", onclick: () => runState.running?.ctrl.abort() }, icon("stop"), "Stop");
  }
  if (connected) {
    return h("button.btn.btn-small.btn-primary", { type: "button", onclick: () => syncHere(reload) }, icon("arrows-clockwise"), "Sync");
  }
  return h("button.btn.btn-small.btn-ghost", { type: "button", onclick: (ev) => connectHere(ev.currentTarget, reload) },
    icon("plugs-connected"), "Connect");
}

/** What the iPod card shows about a sync, under the iPod: the progress of the
 *  one that is running (wherever it was started), else the outcome of the last
 *  one started here, with the reminder to eject after one that went through.
 *  Null when there is neither. */
function ipodRun(connected) {
  stopFollow?.();
  stopFollow = null;
  const run = runState.running;
  if (run) {
    const progress = progressBlock();
    const listener = (p) => progress.update(p);
    run.listeners.add(listener);
    stopFollow = () => run.listeners.delete(listener);
    if (run.last) listener(run.last);
    return h("div.home-ipod-run", h("p.home-ipod-line", "Syncing… keep the iPod plugged in."), progress);
  }
  if (!lastSync || !connected) return null;
  return h("div.home-ipod-run",
    h(`p.home-ipod-result${lastSync.failed ? ".is-failed" : ""}`,
      icon(lastSync.failed ? "warning-circle" : "check-circle", "fill"), h("span", lastSync.summary)),
    lastSync.artworkWarning ? h("p.home-ipod-line", `${lastSync.artworkWarning} The songs are on the iPod; "Add covers" on the iPod page tries again.`) : null,
    lastSync.failed ? null : ejectNote());
}

/** The drawn iPod for the card in one theme: "for-dark" (glow and dark floor,
 *  dark and Future themes) or "for-light" (no glow, a light reflection). CSS
 *  shows one; the other is lazy and hidden, so it is never downloaded. */
function ipodArt(name, theme) {
  // "loading" before "src": an image starts its download the moment it gets a src.
  return h(`img.home-ipod-art.${theme}`, { loading: "lazy", decoding: "async", alt: "", width: 320, height: 480,
    srcset: `/static/img/${name}@2x.webp 2x`, src: `/static/img/${name}.webp` });
}

/** The "iPod" card: my iPods. First the one connected in this browser (else
 *  the active one, else the one seen last) with the picture of its model, what model it is, whether
 *  it is connected, its song count, when it was last connected, how many songs
 *  wait to be copied and, while connected, how full it is; then my other iPods
 *  as rows. An iPod whose model is not known gets the general drawing and a
 *  link to the profile page, where the model is set. The heading
 *  opens the iPod page; the button beside it connects the iPod or syncs it
 *  right here (ipodAction), and a sync shows its progress and outcome under
 *  the iPod (ipodRun). */
async function ipodCard(token, reload) {
  const me = currentUser();
  const all = (await devices.known()).devices || [];
  const mine = all.filter((d) => d.user_id === me?.id);
  const connected = device.isConnected();
  // Which of my iPods is the connected one; unreadable GUID or none connected:
  // the active one (ipod/active.js), else the one seen last.
  const guid = connected ? await device.readGuid().catch(() => null) : null;
  const dev = mine.find((d) => d.guid === guid) || active.activeOf(mine) || mine[0] || null;
  // With several iPods and none connected, say which one "Add to iPod" sends to.
  const idle = mine.length > 1 && dev && dev.guid === active.chosen() ? "Not connected, the active iPod" : "Not connected";
  const others = mine.filter((d) => d !== dev);
  const picture = dev ? modelImage(dev, 124, 156) : null;
  const waiting = ipodQueue.count();
  const space = h("div.home-space", { hidden: true });
  if (connected) {
    usedBytes().then((used) => {
      if (!isActive(token)) return;
      const cap = capacity(used, dev?.guid === guid ? dev : null);
      const pct = Math.min(100, (100 * used) / cap.bytes);
      space.hidden = false;
      mount(space,
        h("div.home-space-head", h("span", "Storage"), h("span", `${driveBytes(Math.max(0, cap.bytes - used))} free of ${driveBytes(cap.bytes)}`)),
        h("div.home-meter", { role: "img", "aria-label": `${Math.round(pct)}% used` }, h("span", { style: { width: `${pct.toFixed(1)}%` } })));
    }).catch(() => { /* the drive went away: the card stays without the meter */ });
  }
  return card("ipod", "device-mobile-speaker", "iPod", { href: "#/ipod", action: ipodAction(connected, reload) },
  h("div.home-ipod-body",
    picture ? h("div.home-ipod-figure", picture)
      : [ipodArt("ipod-full", "for-dark"), ipodArt("ipod-full-light", "for-light")],
    h("div.home-ipod-meta",
      h("p.home-ipod-name.ellipsis", dev ? dev.name : "No iPod yet"),
      h(`p.home-state${connected ? ".is-ok" : ""}`, icon(connected ? "check-circle" : "circle", connected ? "fill" : "light"), connected ? "Connected" : idle),
      ...(dev ? modelLines(dev) : []),
      dev ? h("p.home-ipod-line", `${plural(dev.tracks || 0, "track")}, last connected ${ago(dev.last_seen)}`)
        : h("p.home-ipod-line", "An iPod is registered the first time it is connected."),
      h("p.home-ipod-line", waiting ? `${plural(waiting, "song")} waiting to be copied` : "Nothing waiting to be copied"),
      space)),
  ipodRun(connected),
  others.length ? h("ul.home-ipod-others", others.map(otherIpod)) : null);
}

/** The "Recently added" card: the newest album folders as sleeves. */
function recentCard(recent) {
  if (!recent.length) return null;
  return card("full", "sparkle", "Recently added", {},
    h("div.crate.home-crate", recent.slice(0, 8).map((r) => albumTile({
      artist: r.artist, dir: r.dir,
      title: r.dir === "Mix" ? r.artist : (r.album || r.dir),
      meta: r.dir === "Mix" ? `${plural(r.tracks, "single")}, ${ago(r.added)}` : `${r.artist}, ${ago(r.added)}`,
      coverSource: r.dir === "Mix" ? { track: r.first_path } : null,
    }))));
}

/** The "Played lately" card: the albums I played last, as sleeves. Left out
 *  (null) until something has been played. */
async function playedCard() {
  const played = await api.get("plays/recent", { n: 8 });
  if (!played.length) return null;
  return card("full", "clock-counter-clockwise", "Played lately", {},
    h("div.crate.home-crate", played.map((r) => albumTile({
      artist: r.artist, dir: r.dir,
      title: r.dir === "Mix" ? r.artist : (r.album || r.dir),
      meta: r.dir === "Mix" ? `Singles, ${ago(r.played)}` : `${r.artist}, ${ago(r.played)}`,
      coverSource: r.dir === "Mix" ? { track: r.first_path } : null,
    }))));
}

/** A card that could not be loaded: its heading with the reason, so that one
 *  failing request does not blank the whole page. */
const failed = (wide, iconName, title, err) => card(wide, iconName, title, {}, none(err.message || "Could not be loaded."));

route("home", async (view, { token }) => {
  const me = currentUser();
  let recentPromise = null;
  /** The "recently added" list, fetched once and shared by the cards. */
  const getRecent = () => (recentPromise ||= api.get("recent", { n: 12 }).catch(() => []));

  const grid = h("div.home-grid");
  mount(view,
    h("header.page-head",
      h("h1.page-title", "Home"),
      h("p.page-sub", me ? `${me.tour_pending ? "Welcome" : "Welcome back"}, ${me.name}. Play your music, keep your playlists and podcasts close, and see how your iPod is doing.`
        : "Play your music, keep your playlists and podcasts close, and see how your iPod is doing.")),
    grid);

  const slots = {
    ipod: h("div.home-slot.home-ipod"), lists: h("div.home-slot.home-third"),
    pods: h("div.home-slot.home-third"), recent: h("div.home-slot.home-full"),
    played: h("div.home-slot.home-full"),
  };
  mount(grid, h("div.home-slot.home-now", nowPlaying(getRecent)), slots.ipod, queueCard(), slots.lists, slots.pods, slots.recent, slots.played);

  /** Fill one slot with a card once its data is there (or with the reason it failed). */
  const fill = (slot, make, wide, iconName, title) => Promise.resolve().then(make)
    .then((el) => { if (isActive(token)) { if (el) mount(slot, el); else slot.remove(); } })
    .catch((err) => { if (isActive(token)) mount(slot, failed(wide, iconName, title, err)); });

  let shown = {};   // what the iPod card was last painted for: { run, connected }
  /** (Re)load the iPod card: on entry, whenever the iPod queue changes, and
   *  when a sync starts or ends or the iPod connects (the watch below). */
  const loadIpod = () => {
    shown = { run: runState.running, connected: device.isConnected() };
    return fill(slots.ipod, () => ipodCard(token, loadIpod), "ipod", "device-mobile-speaker", "iPod");
  };
  onCleanup(ipodQueue.onQueueChange(loadIpod));
  // A sync can start or end without this page doing it (the automatic podcast
  // sync, or one started on the iPod page that is still running): look once a second.
  const watch = setInterval(() => {
    if (runState.running !== shown.run || device.isConnected() !== shown.connected) loadIpod();
  }, 1000);
  onCleanup(() => { clearInterval(watch); stopFollow?.(); stopFollow = null; });
  await Promise.all([
    loadIpod(),
    fill(slots.lists, playlistCard, "third", "playlist", "Playlists"),
    fill(slots.pods, podcastCard, "third", "microphone", "Podcasts"),
    fill(slots.recent, async () => recentCard(await getRecent()), "full", "sparkle", "Recently added"),
    fill(slots.played, playedCard, "full", "clock-counter-clockwise", "Played lately"),
  ]);
});
