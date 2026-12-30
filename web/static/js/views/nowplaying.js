// "#/now": the playing track on a page of its own (Future theme; a click on
// the cover in the player bar or on the start page opens it). The cover large
// on a backdrop made of it, and beside it one of four panes: what is up
// next, more by the same artist, the lyrics, or a spectrum of the sound.

import { api } from "../api.js";
import { cover, coverUrl, emptyState, h, icon, mount } from "../dom.js";
import { clock, qualityShort } from "../format.js";
import { albumHref, artistHref, current, isPlaying, onChange, onQueueChange, onTime, playAt, playOrToggle, progress, queueState, seekTo } from "../player.js";
import { isActive, onCleanup, route } from "../router.js";
import { artistTracks } from "../tiles.js";
import { drawSpectrum, supported } from "../visualizer.js";

const TABS = [["next", "Up next"], ["more", "More by the artist"], ["lyrics", "Lyrics"], ["viz", "Visualizer"]];
const NEXT_ROWS = 40;   // songs listed after the playing one
const MORE_ROWS = 60;   // songs listed of the artist
const LYRICS_LEAD_MS = 250;   // a synced line lights up this much before its time, so it is not late
const LYRICS_KEPT = 20;       // songs whose lyrics stay in memory (going back and forth costs nothing)
const lyricsCache = new Map();   // library path -> /api/lyrics answer

const SOURCE_NOTE = { file: "From the song's own tags.", lrclib: "Downloaded from LRCLIB." };

/** The lyrics of a library song (from memory, else the server); null for a
 *  queue item that is not a library song (a podcast episode). */
async function lyricsOf(t) {
  if (!t?.path || t.cover) return null;
  if (!lyricsCache.has(t.path)) {
    const found = await api.get("lyrics", { path: t.path }, "lyrics");
    lyricsCache.set(t.path, found);
    if (lyricsCache.size > LYRICS_KEPT) lyricsCache.delete(lyricsCache.keys().next().value);
  }
  return lyricsCache.get(t.path);
}

/** Index of the synced line being sung at `ms` (the last one started), -1 before the first. */
function lineAt(lines, ms) {
  let lo = 0, hi = lines.length - 1, at = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].ms <= ms) { at = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return at;
}

/** The picture of a queue item: its own cover address where it carries one
 *  (podcast episodes), otherwise the cover of the library file. */
const artOf = (t, size) => (t.cover ? h("img", { src: t.cover, alt: "", width: size, height: size })
  : cover({ track: t.path }, { size, alt: "" }));

/** One song of a pane: cover, title and artist, and on the right its length
 *  (or a mark for the playing one). A click runs `onclick`. */
function trackRow(t, { on = false, onclick }) {
  return h(`li.now-row${on ? ".is-current" : ""}`,
    h("button.now-row-main", { type: "button", onclick, "aria-current": on ? "true" : null },
      artOf(t, 88),
      h("span.now-row-text", h("span.now-row-title.ellipsis", t.title || t.filename), h("span.now-row-sub.ellipsis", t.artist || t.folder_artist || "")),
      h("span.now-row-side", on ? icon("speaker-high", "fill") : clock(t.length_s))));
}

route("now", (view, { token }) => {
  const backdrop = h("div.now-backdrop", { "aria-hidden": "true" });
  const main = h("section.now-main");
  const pane = h("div.now-pane");
  const tabs = h("div.segmented.now-tabs", { role: "group", "aria-label": "Beside the cover" });
  const side = h("section.now-side.home-card", tabs, pane);
  let tab = "next";
  let shownPath = null;     // the track `main` was built for
  let stopPane = null;      // stops what the open pane runs (the spectrum, the lyrics following the song)
  let more = null;          // { artist, tracks } once "More by the artist" was loaded
  let lyricsPath = null;    // the track the Lyrics pane was built for

  /** Stop what the open pane runs, if anything. */
  const endPane = () => { stopPane?.(); stopPane = null; };
  onCleanup(endPane);

  /** The left side: cover, title, album and artist links, format and year.
   *  Rebuilt only when another track is loaded, so the cover does not flash
   *  on every pause; the "Now playing" / "Paused" line follows the state. */
  function paintMain() {
    const t = current();
    if (!t) {
      shownPath = null;
      side.hidden = true;
      backdrop.style.backgroundImage = "";
      mount(main, emptyState("music-notes", "Nothing playing", "Start something from Home or Search and it shows here.",
        h("a.btn.btn-primary", { href: "#/home" }, icon("house"), "Go to Home")));
      return;
    }
    side.hidden = false;
    const state = main.querySelector(".now-state");
    if (shownPath === t.path && state) { state.textContent = isPlaying() ? "Now playing" : "Paused"; return; }
    shownPath = t.path;
    backdrop.style.backgroundImage = `url("${t.cover || coverUrl({ track: t.path }, 320)}")`;
    const toArtist = t.href || (t.folder_artist ? artistHref(t.folder_artist) : null);
    const toAlbum = t.href || (t.album_dir && t.album_dir !== "Mix" && t.folder_artist ? albumHref(t) : null);
    mount(main,
      h("div.now-cover", t.cover ? h("img", { src: t.cover, alt: "" }) : cover({ track: t.path }, { size: 640, eager: true, alt: "" })),
      // One box for the words: beside the cover on a phone on its side, else
      // laid out as if it were not there (display: contents).
      h("div.now-text",
        h("p.now-state", isPlaying() ? "Now playing" : "Paused"),
        h("h1.now-title", t.title || t.filename),
        t.album && toAlbum ? h("a.now-album", { href: toAlbum }, t.album) : t.album ? h("p.now-album", t.album) : null,
        toArtist ? h("a.now-artist", { href: toArtist }, t.artist || t.folder_artist) : h("p.now-artist", t.artist || ""),
        h("p.now-tags", h("span.quality-tag", t.label || qualityShort(t)), t.year ? h("span.quality-tag", String(t.year)) : null)));
  }

  /** "Up next": the playing song and the ones after it; a click jumps there. */
  function paneNext() {
    const { items, index } = queueState();
    const rows = items.slice(index, index + 1 + NEXT_ROWS).map((t, k) => trackRow(t, { on: k === 0, onclick: () => playAt(index + k) }));
    const rest = items.length - index - 1 - NEXT_ROWS;
    mount(pane, h("ul.now-list", rows),
      items.length - index - 1 === 0 ? h("p.now-note", "Nothing after this one. \"Play next\" and \"Play later\" in any song's menu add to the queue.") : null,
      rest > 0 ? h("p.now-note", `and ${rest} more in the queue`) : null);
  }

  /** "More by the artist": the artist's songs from the library (loaded once
   *  per artist); a click plays the list from that song. */
  async function paneMore() {
    const t = current();
    const artist = t?.folder_artist;
    if (!artist) { mount(pane, h("p.now-note", "This is not a song from the library, so there is no artist page to list from.")); return; }
    if (!more || more.artist !== artist) {
      mount(pane, h("p.now-note", `Looking up ${artist}…`));
      try { more = { artist, tracks: (await artistTracks(artist)).slice(0, MORE_ROWS) }; }
      catch (err) { if (isActive(token) && tab === "more") mount(pane, h("p.now-note", err.message)); return; }
      if (!isActive(token) || tab !== "more") return;
    }
    const playing = current()?.path;
    mount(pane, more.tracks.length
      ? h("ul.now-list", more.tracks.map((x, i) => trackRow(x, { on: x.path === playing, onclick: () => playOrToggle(more.tracks, i) })))
      : h("p.now-note", `Nothing else by ${artist} in the library.`));
  }

  /** "Lyrics": the words of the playing song. Time-synced lyrics follow the
   *  song (the line being sung is lit and kept in the middle; a click on a line
   *  jumps there); plain lyrics are shown as they are. */
  async function paneLyrics() {
    endPane();
    const t = current();
    lyricsPath = t?.path || null;
    if (!t?.path || t.cover) { mount(pane, h("p.now-note", "Lyrics are shown for songs from the library.")); return; }
    if (!lyricsCache.has(t.path)) mount(pane, h("p.now-note", "Looking for the lyrics…"));
    let found;
    try { found = await lyricsOf(t); }
    catch (err) {
      if (err.name !== "AbortError" && isActive(token) && tab === "lyrics" && lyricsPath === t.path) mount(pane, h("p.now-note", err.message));
      return;
    }
    if (!isActive(token) || tab !== "lyrics" || lyricsPath !== t.path) return;
    const source = SOURCE_NOTE[found.source] ? h("p.now-note.now-lyrics-source", SOURCE_NOTE[found.source]) : null;
    if (found.synced.length) {
      const lines = found.synced;
      const rows = lines.map((l) => h("li", h("button.now-lyric", { type: "button", onclick: () => seekTo(l.ms / 1000) },
        l.text || h("span.now-lyric-gap", { "aria-label": "Instrumental" }, "♪"))));
      const list = h("ol.now-lyrics.is-synced", { "aria-label": "Lyrics" }, rows);
      mount(pane, list, source);
      let lit = -1;
      // Light the line being sung at `seconds` and scroll it to the middle of the pane.
      const follow = (seconds) => {
        const at = lineAt(lines, seconds * 1000 + LYRICS_LEAD_MS);
        if (at === lit) return;
        rows[lit]?.classList.remove("is-current");
        rows[at]?.classList.add("is-current");
        rows[lit]?.firstChild.removeAttribute("aria-current");
        rows[at]?.firstChild.setAttribute("aria-current", "true");
        lit = at;
        const row = rows[Math.max(at, 0)];
        const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
        list.scrollTo({ top: row.offsetTop - (list.clientHeight - row.offsetHeight) / 2, behavior: calm ? "auto" : "smooth" });
      };
      follow(progress().cur);
      stopPane = onTime((cur) => follow(cur));
    } else if (found.plain.length) {
      mount(pane, h("div.now-lyrics", { "aria-label": "Lyrics" }, found.plain.map((line) => (line ? h("p", line) : h("p.now-lyrics-break")))), source);
    } else {
      mount(pane, h("p.now-note", "No lyrics found for this song, neither in the file nor on LRCLIB."));
    }
  }

  /** "Visualizer": a spectrum of the sound, drawn while this pane is open. */
  function paneViz() {
    if (!supported()) { mount(pane, h("p.now-note", "This browser cannot analyse the sound.")); return; }
    const canvas = h("canvas.now-canvas", { "aria-label": "Spectrum of the playing sound", role: "img" });
    mount(pane, canvas, h("p.now-note.now-viz-note", isPlaying() ? "" : "Press play to see the sound."));
    stopPane = drawSpectrum(canvas);
  }

  /** Show the chosen pane and mark its tab. */
  function paintPane() {
    endPane();
    mount(tabs, TABS.map(([id, label]) => h("button", { type: "button", "aria-pressed": String(id === tab),
      onclick: () => { tab = id; paintPane(); } }, label)));
    if (tab === "next") paneNext();
    else if (tab === "more") paneMore();
    else if (tab === "lyrics") paneLyrics();
    else paneViz();
  }

  onCleanup(onChange(() => {
    paintMain();
    if (tab === "more") paneMore();
    else if (tab === "lyrics" && current()?.path !== lyricsPath) paneLyrics();
    else if (tab === "viz") { const note = pane.querySelector(".now-viz-note"); if (note) note.textContent = isPlaying() ? "" : "Press play to see the sound."; }
  }));
  onCleanup(onQueueChange(() => { if (tab === "next") paneNext(); }));

  mount(view, h("div.now", backdrop, h("div.now-grid", main, side)));
  paintMain();
  paintPane();
});
