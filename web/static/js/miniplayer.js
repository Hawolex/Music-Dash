// Pop-out mini player: a small always-on-top window (Document Picture-in-Picture,
// Chromium 116+) with cover, title, play/pause, previous/next, a seek bar, the
// star of the playing track and, folded out on demand, the play queue.
// The audio keeps playing in the main tab; this window only mirrors and
// controls it, so it can sit on the desktop while something else has focus.

import { coverUrl, h, icon, mount, toast } from "./dom.js";
import { clock } from "./format.js";
import { attachMenu, closeContextMenu } from "./contextmenu.js";
import { current, isPlaying, moveItem, moveToEnd, next, onChange, onQueueChange, onTime, onVolume, playAt, prev, progress, queueState, removeAt, seekTo, setLevel, toggle, toggleMute, volumeState } from "./player.js";
import { wireNowPlayingMenu } from "./playermenu.js";
import { wireNowPlayingRating, wireNowPlayingStar } from "./playerstar.js";

// menu.css: the right-click menu (same one as in the main window) lives in this document too.
const STYLES = ["/static/vendor/phosphor-light.css", "/static/vendor/phosphor-fill.css", "/static/css/tokens.css", "/static/css/menu.css", "/static/css/mini.css"];
const QUEUE_KEY = "md.mini.queue";   // "1": the pop-out opens with the queue folded out
const HEIGHT = 176;                  // the player alone
const HEIGHT_QUEUE = 380;            // with the queue list
const HEIGHT_MENU = 420;             // while a right-click menu is open (it needs the room)
const MAX_QUEUE_ROWS = 100;

/** True where the browser has the Document Picture-in-Picture API. */
export const supported =() => "documentPictureInPicture" in window;

let pip = null;

/** Open the pop-out (or focus it when it is already open). Needs a user gesture. */
export async function openPopOut() {
  if (!supported()) { toast("The pop-out player needs Chrome or Edge."); return; }
  if (pip && !pip.closed) { pip.focus(); return; }
  let showQueue = localStorage.getItem(QUEUE_KEY) === "1";
  try {
    pip = await window.documentPictureInPicture.requestWindow({ width: 380, height: showQueue ? HEIGHT_QUEUE : HEIGHT });
  } catch (err) {
    toast(`Could not open the pop-out: ${err.message}`);
    return;
  }
  const doc = pip.document;
  for (const href of STYLES) doc.head.append(Object.assign(doc.createElement("link"), { rel: "stylesheet", href }));
  doc.documentElement.dataset.theme = document.documentElement.dataset.theme || "";
  doc.title = "Music Dash";

  const cover = h("div.mini-cover");
  const title = h("div.mini-title", "Nothing playing");
  const artist = h("div.mini-artist", "");
  const cur = h("span.mini-time", "0:00");
  const dur = h("span.mini-time", "0:00");
  const fill = h("span.mini-fill");
  const bar = h("div.mini-bar", { role: "slider", "aria-label": "Seek", tabindex: "0" }, fill);
  const play = h("button.mini-play", { type: "button", "aria-label": "Play", onclick: toggle }, icon("play", "fill"));
  const prevBtn = h("button.mini-btn", { type: "button", "aria-label": "Previous", onclick: prev }, icon("skip-back", "fill"));
  const nextBtn = h("button.mini-btn", { type: "button", "aria-label": "Next", onclick: next }, icon("skip-forward", "fill"));
  bar.addEventListener("click", (ev) => {
    const r = bar.getBoundingClientRect();
    const { dur: d } = progress();
    if (d && r.width) seekTo(((ev.clientX - r.left) / r.width) * d);
  });
  doc.addEventListener("keydown", (ev) => {
    // Typing (a new playlist's name in a menu) is not a player shortcut.
    if (ev.target instanceof doc.defaultView.Element && ev.target.closest("input, textarea, select")) return;
    if (ev.key === " ") { ev.preventDefault(); toggle(); }
    else if (ev.key === "ArrowRight") seekTo(progress().cur + 10);
    else if (ev.key === "ArrowLeft") seekTo(progress().cur - 10);
    else if (ev.key === "ArrowUp") { ev.preventDefault(); setLevel(volumeState().level + 5); }
    else if (ev.key === "ArrowDown") { ev.preventDefault(); setLevel(volumeState().level - 5); }
    else if (ev.key.toLowerCase() === "m") toggleMute();
  });
  const mute = h("button.mini-btn", { type: "button", "aria-label": "Mute", onclick: toggleMute }, icon("speaker-high"));
  const level = h("input.mini-volume", { type: "range", min: "0", max: "100", step: "1", "aria-label": "Volume" });
  level.addEventListener("input", () => setLevel(Number(level.value)));
  // Show the player's volume state in the slider and the speaker button.
  const paintVolume = ({ level: v, muted }) => {
    level.value = String(v);
    level.style.setProperty("--fill", `${v}%`);
    mount(mute, icon(muted || v === 0 ? "speaker-slash" : v < 45 ? "speaker-low" : "speaker-high"));
    mute.setAttribute("aria-label", muted ? "Unmute" : "Mute");
  };
  const star = h("button.mini-btn.mini-star", { type: "button", "aria-label": "Add to favourites" }, icon("star"));
  const unsubStar = wireNowPlayingStar(star);
  // Rating of the playing track, beside the artist line.
  const rating = h("span.stars.now-rating.mini-rate", { role: "group" });
  const unsubRating = wireNowPlayingRating(rating);

  // The play queue: folded out under the controls; the window grows to make
  // room (resizing needs the click, so it happens in the handler itself).
  const list = h("ol.mini-queue");
  const queueBtn = h("button.mini-btn.mini-queue-btn", { type: "button", "aria-label": "Play queue", "aria-expanded": "false" }, icon("queue"));
  // List the playing track and what follows it (at most MAX_QUEUE_ROWS rows).
  // A click on a row plays it; the rows after the playing one get a right-click menu.
  const paintQueue = ({ items, index }) => {
    const rows = [];
    for (let i = Math.max(0, index); i < items.length && rows.length < MAX_QUEUE_ROWS; i++) {
      const t = items[i];
      const li = h(`li${i === index ? ".is-now" : ""}`, { onclick: () => playAt(i), title: `${t.title} · ${t.artist || ""}` },
        h("span.mini-q-n.num", i === index ? icon("speaker-high", "fill") : String(i - index)),
        h("span.mini-q-title", t.title), h("span.mini-q-artist", t.artist || ""));
      // Right-click on a queued row: the queue actions, in this window.
      attachMenu(li, () => (i === index ? [] : [
        { label: "Play now", icon: "play", iconWeight: "fill", onclick: () => playAt(i) },
        { label: "Play next", icon: "skip-forward", disabled: i === queueState().index + 1 || null, onclick: () => moveItem(i, queueState().index + 1) },
        { label: "Move to the end", icon: "arrow-line-down", onclick: () => moveToEnd(i) },
        { label: "Remove from queue", icon: "x", onclick: () => removeAt(i) },
      ]), { title: t.title, doc });
      rows.push(li);
    }
    const left = items.length - index - 1;
    mount(list, rows.length ? rows : h("li.mini-q-empty", "The queue is empty."));
    queueBtn.title = left > 0 ? `Play queue: ${left} up next` : "Play queue";
  };
  // Fold the queue list out or in and remember the choice for the next
  // pop-out. Resizing the window is left to the caller.
  const setQueue = (on) => {
    showQueue = on;
    doc.body.classList.toggle("show-queue", on);
    queueBtn.setAttribute("aria-expanded", String(on));
    localStorage.setItem(QUEUE_KEY, on ? "1" : "0");
  };
  queueBtn.addEventListener("click", () => {
    setQueue(!showQueue);
    try { pip.resizeTo(pip.outerWidth, showQueue ? HEIGHT_QUEUE : HEIGHT); } catch { /* older Chromium: resize by hand */ }
  });
  // A right-click menu needs more room than the small window has: grow the
  // window when one opens and shrink it back when it is gone. Both happen in
  // an input event, because resizing needs a user gesture.
  const baseHeight = () => (showQueue ? HEIGHT_QUEUE : HEIGHT);
  doc.addEventListener("contextmenu", () => {
    try { if (pip.outerHeight < HEIGHT_MENU) pip.resizeTo(pip.outerWidth, HEIGHT_MENU); } catch { /* older Chromium */ }
  }, true);
  for (const type of ["click", "keyup"]) {
    doc.addEventListener(type, () => setTimeout(() => {
      if (!pip || pip.closed || doc.querySelector(".cmenu")) return;
      try { if (pip.outerHeight === HEIGHT_MENU && baseHeight() !== HEIGHT_MENU) pip.resizeTo(pip.outerWidth, baseHeight()); } catch { /* stays tall */ }
    }, 60));
  }
  // Three rows: cover + text on top, buttons + volume below, the queue under that.
  // Right-click on the cover/title: favourite, rate, playlist, iPod, go to artist/album.
  const top = h("div.mini-top", cover, h("div.mini-meta", title, h("div.mini-sub", artist, rating), h("div.mini-progress", cur, bar, dur)));
  wireNowPlayingMenu(top, { doc });
  mount(doc.body,
    h("div.mini",
      top,
      h("div.mini-bottom", h("div.mini-controls", prevBtn, play, nextBtn), h("div.mini-sound", star, queueBtn, mute, level)),
      list));
  setQueue(showQueue);
  const unsubQueue = onQueueChange(paintQueue);
  paintQueue(queueState());
  const unsubVolume = onVolume(paintVolume);
  paintVolume(volumeState());

  // A title wider than the window scrolls slowly back and forth (mini.css).
  // Measured in the pop-out window itself (its own frame timing), again once the
  // stylesheets have loaded, and whenever the window is resized.
  const measure = (el) => {
    const span = el.firstChild;
    el.classList.remove("is-long");
    if (!span) return;
    const over = span.offsetWidth - el.clientWidth;
    if (over > 4) {
      el.style.setProperty("--shift", `-${over}px`);
      el.style.setProperty("--secs", `${Math.max(6, over / 25)}s`);
      el.classList.add("is-long");
    }
  };
  const fit = () => pip.requestAnimationFrame(() => { measure(title); measure(artist); });
  const setText = (el, text) => { mount(el, h("span", text)); fit(); };
  pip.addEventListener("resize", fit);
  doc.querySelectorAll("link[rel=stylesheet]").forEach((l) => l.addEventListener("load", fit));
  setTimeout(fit, 600);
  // Show track t (title, artist, cover, position) and the play/pause state;
  // "Nothing playing" when there is none.
  const paint = (t, playing) => {
    mount(play, icon(playing ? "pause" : "play", "fill"));
    play.setAttribute("aria-label", playing ? "Pause" : "Play");
    if (!t) { setText(title, "Nothing playing"); setText(artist, ""); mount(cover); return; }
    setText(title, t.title);
    setText(artist, t.artist || "");
    mount(cover, h("img", { src: t.cover || coverUrl({ track: t.path }, 160), alt: "" }));
    const { cur: c, dur: d } = progress();
    tick(c, d);
  };
  // Update the two clocks and the seek bar: c seconds played of d.
  const tick = (c, d) => {
    cur.textContent = clock(c);
    dur.textContent = clock(d);
    fill.style.width = d ? `${(c / d) * 100}%` : "0%";
  };
  const unsubChange = onChange(paint);
  const unsubTime = onTime(tick);
  paint(current(), isPlaying());
  pip.addEventListener("pagehide", () => { closeContextMenu(); unsubChange(); unsubTime(); unsubVolume(); unsubStar(); unsubRating(); unsubQueue(); pip = null; });
}

/** Wire the player-bar button; it stays hidden where the browser lacks the API. */
export function bindPopOut(button) {
  if (!button || !supported()) return;
  button.hidden = false;
  button.addEventListener("click", openPopOut);
}
