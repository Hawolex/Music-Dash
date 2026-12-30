// The persistent mini player: one <audio> element, a queue, and the bar UI.
// Views hand it a list of tracks; it survives navigation because it lives
// outside the routed #view element.

import { tint } from "./ambient.js";
import { coverUrl, h, icon, mount, toast } from "./dom.js";
import { clock, qualityShort } from "./format.js";
import { bumpPlay } from "./plays.js";

const audio = document.getElementById("audio");
const ui = {
  root: document.getElementById("player"),
  cover: document.getElementById("player-cover"),
  title: document.getElementById("player-title"),
  artist: document.getElementById("player-artist"),
  play: document.getElementById("btn-play"),
  prev: document.getElementById("btn-prev"),
  next: document.getElementById("btn-next"),
  seek: document.getElementById("seek"),
  cur: document.getElementById("time-cur"),
  dur: document.getElementById("time-dur"),
  quality: document.getElementById("player-quality"),
  mute: document.getElementById("btn-mute"),
  volume: document.getElementById("volume"),
};

let queue = [];
let index = -1;
let seeking = false;
const listeners = new Set();

const streamUrl = (path) => `/api/stream?path=${encodeURIComponent(path)}`;
/** Hash route of the album page a track belongs to (its artist folder and album directory). */
export const albumHref = (t) => `#/album/${encodeURIComponent(t.folder_artist)}/${encodeURIComponent(t.album_dir)}`;
/** Hash route of an artist page, by the artist's folder name. */
export const artistHref = (name) => `#/artist/${encodeURIComponent(name)}`;
/** Search filtered on one genre (matches files with that genre among their genre tags). */
export const genreHref = (genre) => `#/search?genre=${encodeURIComponent(genre)}`;

/** Currently loaded track, or null. */
export const current = () => queue[index] || null;
/** True while the audio element is neither paused nor at its end. */
export const isPlaying = () => !audio.paused && !audio.ended;

/** Subscribe to track/play-state changes; returns an unsubscribe function. */
export function onChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
const emit = () => listeners.forEach((fn) => fn(current(), isPlaying()));

// The play queue itself, for the queue panel (queuepanel.js): its items, the
// position of the current track, and a feed for every change to it.
const queueListeners = new Set();
/** Subscribe to queue changes (order, contents, position); returns an unsubscribe function. */
export function onQueueChange(fn) {
  queueListeners.add(fn);
  return () => queueListeners.delete(fn);
}
const emitQueue = () => queueListeners.forEach((fn) => fn(queueState()));
/** { items, index, repeat }: a copy of the queue, the current position (-1 when empty) and the repeat mode. */
export const queueState = () => ({ items: queue.slice(), index, repeat });

// Repeat: "off" (stop at the end), "all" (start over), "one" (replay the track).
const REPEAT_KEY = "crate.repeat";
let repeat = ["off", "all", "one"].includes(localStorage.getItem(REPEAT_KEY)) ? localStorage.getItem(REPEAT_KEY) : "off";
/** Set the repeat mode (anything but "all" or "one" becomes "off"), remember
 *  it in localStorage and tell the queue listeners. */
export function setRepeat(mode) {
  repeat = ["off", "all", "one"].includes(mode) ? mode : "off";
  localStorage.setItem(REPEAT_KEY, repeat);
  emitQueue();
}
/** off -> all -> one -> off. */
export function cycleRepeat() {
  setRepeat(repeat === "off" ? "all" : repeat === "all" ? "one" : "off");
  return repeat;
}

// Playback position, for the pop-out mini player (miniplayer.js).
const timeListeners = new Set();
/** Subscribe to (currentSeconds, durationSeconds) on every time update; returns an unsubscribe function. */
export function onTime(fn) {
  timeListeners.add(fn);
  return () => timeListeners.delete(fn);
}
/** { cur, dur }: seconds played and length of the loaded track; 0 where the audio element has no value yet. */
export const progress = () => ({ cur: audio.currentTime || 0, dur: audio.duration || 0 });

// Volume, for the mini player: level 0..100 and mute, with a change feed.
const volumeListeners = new Set();
/** Subscribe to volume and mute changes (fn gets volumeState()); returns an unsubscribe function. */
export function onVolume(fn) {
  volumeListeners.add(fn);
  return () => volumeListeners.delete(fn);
}
/** { level, muted }: the volume as 0..100 and whether the sound is muted. */
export const volumeState = () => ({ level: Math.round(audio.volume * 100), muted: audio.muted });
/** Set the volume to v (rounded and kept within 0..100) and unmute. */
export function setLevel(v) {
  audio.muted = false;
  setVolume(Math.max(0, Math.min(100, Math.round(v))));
}
/** Mute or unmute (the volume level is kept) and update the mute button's icon and label. */
export function toggleMute() {
  audio.muted = !audio.muted;
  paintMute();
  ui.mute.setAttribute("aria-label", audio.muted ? "Unmute" : "Mute");
}
/** Jump to `seconds` in the loaded track (kept within its length); does nothing while the length is unknown. */
export function seekTo(seconds) {
  if (audio.duration) audio.currentTime = Math.max(0, Math.min(audio.duration, seconds));
}

/** Replace the queue and start playing at position `start`. A podcast episode
 *  that was playing is saved first, while the queue it belongs to still
 *  stands: load() would otherwise save its position on whatever the new
 *  queue has in the same place. */
export function playQueue(tracks, start = 0) {
  if (!tracks.length) return;
  saveEpisodeState({ force: true });
  queue = tracks.slice();
  index = -1;
  load(start, true);
  emitQueue();
}

/** Put tracks right after the current one (they play next); starts them when nothing is loaded. */
export function playNext(tracks) {
  if (!tracks.length) return;
  if (!current()) { playQueue(tracks); return; }
  queue.splice(index + 1, 0, ...tracks);
  emitQueue();
}

/** Append tracks to the end of the play queue; starts them when nothing is loaded. */
export function enqueue(tracks) {
  if (!tracks.length) return;
  if (!current()) { playQueue(tracks); return; }
  queue.push(...tracks);
  emitQueue();
}

// ---------------------------------------------------------------- queue editing (queue panel)

/** Jump to position i of the queue and play it. */
export function playAt(i) {
  if (i < 0 || i >= queue.length) return;
  load(i, true);
  emitQueue();
}

/** Drop position i. Dropping the current track moves on to the next one (or stops at the end). */
export function removeAt(i) {
  if (i < 0 || i >= queue.length) return;
  const wasCurrent = i === index;
  const playing = isPlaying();
  queue.splice(i, 1);
  if (wasCurrent) {
    if (queue.length) load(Math.min(i, queue.length - 1), playing);
    else stop();
  } else if (i < index) {
    index -= 1;
  }
  emitQueue();
}

/** Move the item at `from` to position `to` (positions as in queueState().items). */
export function moveItem(from, to) {
  if (from === to || from < 0 || to < 0 || from >= queue.length || to >= queue.length) return;
  const [item] = queue.splice(from, 1);
  queue.splice(to, 0, item);
  if (from === index) index = to;
  else if (from < index && to >= index) index -= 1;
  else if (from > index && to <= index) index += 1;
  emitQueue();
}

/** Put the item at i last in the queue. */
export function moveToEnd(i) {
  moveItem(i, queue.length - 1);
}

/** Drop several upcoming positions at once (none may be the playing track). */
export function removeMany(positions) {
  const drop = new Set(positions.filter((i) => i > index && i < queue.length));
  if (!drop.size) return;
  queue = queue.filter((_, i) => !drop.has(i));
  emitQueue();
}

/** Move several upcoming positions, in their current order, to start at `to`
 *  (a position after the playing track, counted before the block is lifted
 *  out; queue length means "after the last one"). */
export function moveMany(positions, to) {
  const lift = [...new Set(positions.filter((i) => i > index && i < queue.length))].sort((a, b) => a - b);
  if (!lift.length) return;
  const block = lift.map((i) => queue[i]);
  const rest = queue.filter((_, i) => !lift.includes(i));
  // Positions before `to` that were lifted out shift the insertion point up.
  let at = Math.max(index + 1, Math.min(to, queue.length)) - lift.filter((i) => i < to).length;
  at = Math.max(index + 1, Math.min(at, rest.length));
  queue = [...rest.slice(0, at), ...block, ...rest.slice(at)];
  emitQueue();
}

/** Shuffle the tracks after the current one; the current one stays where it is. */
export function shuffleUpcoming() {
  const rest = queue.slice(index + 1);
  for (let k = rest.length - 1; k > 0; k--) {
    const j = Math.floor(Math.random() * (k + 1));
    [rest[k], rest[j]] = [rest[j], rest[k]];
  }
  queue = [...queue.slice(0, index + 1), ...rest];
  emitQueue();
}

/** Drop everything after the current track. */
export function clearUpcoming() {
  queue = queue.slice(0, index + 1);
  emitQueue();
}

/** Empty the queue and stop. */
export function clearQueue() {
  queue = [];
  stop();
  emitQueue();
}

/** Unload the audio, forget the current position and put the player bar and
 *  tab title back to the idle "Nothing playing" state. The queue array is the
 *  caller's to empty. */
function stop() {
  cancelRetry();
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  index = -1;
  ui.root.dataset.state = "idle";
  mount(ui.cover);
  ui.title.textContent = "Nothing playing";
  ui.title.href = "#/search";
  ui.artist.textContent = "Pick a track to start listening";
  ui.artist.href = "#/search";
  ui.quality.hidden = true;
  ui.cur.textContent = "0:00";
  ui.dur.textContent = "0:00";
  ui.seek.value = "0";
  setFill(ui.seek);
  setPlayIcon(false);
  document.title = "Music Dash";
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = null;   // nothing on the lock screen either
  reportPosition();
  emit();
}

// ---------------------------------------------------------------- queue memory (queuememory.js)

/**
 * A queue with its songs brought up to date. `found` maps a queued path to the
 * library's row for that song now (a moved file has another path there), or to
 * null when the song is gone; paths that are not in the map stay as they are,
 * and so do podcast episodes. Returns the new items, where position `at` ended
 * up (items.length when it fell off the end), and how many moved or went.
 */
export function relocated(items, at, found) {
  const kept = [];
  let index = -1, moved = 0, gone = 0;
  items.forEach((t, i) => {
    if (i === at) index = kept.length;
    if (t.url || !found.has(t.path)) { kept.push(t); return; }
    const row = found.get(t.path);
    if (!row) { gone += 1; return; }
    if (row.path !== t.path) moved += 1;
    kept.push(row.path !== t.path ? row : t);
  });
  return { items: kept, index, moved, gone };
}

/** Bring the live queue up to date (see `relocated`). When the playing song
 *  itself moved or went, the song now at its position is loaded, and started
 *  with `autoplay`. Returns { moved, gone }. */
export function relocate(found, { autoplay = false } = {}) {
  const was = current();
  const next = relocated(queue, index, found);
  if (!next.moved && !next.gone) return { moved: 0, gone: 0 };
  queue = next.items;
  if (!queue.length) {
    stop();
  } else if (was) {
    const ended = next.index >= queue.length;      // the playing song was the last one, and it is gone
    const at = ended ? queue.length - 1 : next.index;
    if (queue[at] === was) index = at;
    else { index = -1; load(at, autoplay && !ended); }
  }
  emitQueue();
  return { moved: next.moved, gone: next.gone };
}

/** Put a remembered queue back, paused at position i and `seconds` into that
 *  song. Does nothing when something is already loaded. */
export function restoreQueue(tracks, i = 0, seconds = 0) {
  if (!tracks.length || current()) return;
  queue = tracks.slice();
  load(Math.max(0, Math.min(i, queue.length - 1)), false);
  if (seconds > 0 && !current().episode_id) resumeAt = seconds;   // episodes resume from the server's position
  emitQueue();
}

// A library file that will not load has usually been moved since the queue was
// made. The healer (queuememory.js) asks the server where the songs are now
// and repairs the queue; each path gets one such attempt.
let healer = null;
const healed = new Set();
/** Register fn(track) -> Promise<boolean>, called when a library track fails
 *  to load; true means the queue was repaired and playback went on. */
export function onMissing(fn) {
  healer = fn;
}

/** Play/pause the given track if it is current, otherwise start it in its list. */
export function playOrToggle(tracks, i) {
  const t = tracks[i];
  if (current() && t && current().path === t.path) toggle();
  else playQueue(tracks, i);
}

/** Make queue position i the current track: point the audio element at it,
 *  show it in the player bar and, with `autoplay`, start it. The position of
 *  a podcast episode being left is saved first, and an episode that was left
 *  part-way resumes there. Does nothing for a position outside the queue. */
function load(i, autoplay) {
  if (i < 0 || i >= queue.length) return;
  saveEpisodeState({ force: true });   // leaving an episode: keep its position (or "played" near the end)
  cancelRetry();
  index = i;
  const t = queue[i];
  // Items that are not library files (podcast episodes) carry their own url/cover/href.
  audio.src = t.url || streamUrl(t.path);
  applySpeed(t);
  resetHeard();
  resumeAt = t.position_ms > 0 ? t.position_ms / 1000 : 0;
  ui.root.dataset.state = autoplay ? "loading" : "paused";
  renderMeta(t);
  if (autoplay) audio.play().catch(() => { ui.root.dataset.state = "paused"; emit(); });
  emit();
}

/** Show track t in the player bar (cover, title and artist links, quality
 *  label, ambient tint), in the tab title and in the OS media session. */
function renderMeta(t) {
  const art = t.cover || coverUrl({ track: t.path }, 160);
  mount(ui.cover, h("img", { src: art, alt: "" }));
  ui.title.textContent = t.title;
  ui.title.href = t.href ? t.href : t.album_dir && t.album_dir !== "Mix" ? albumHref(t) : artistHref(t.folder_artist);
  ui.artist.textContent = t.artist;
  ui.artist.href = t.href || artistHref(t.folder_artist);
  ui.quality.hidden = false;
  ui.quality.textContent = t.label || qualityShort(t);
  tint(ui.root, art, "--player-ambient");
  document.title = `${t.title} · ${t.artist}`;

  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: t.title, artist: t.artist, album: t.album || "",
      artwork: [{ src: t.cover || coverUrl({ track: t.path }, 640), sizes: "640x640", type: "image/jpeg" }],
    });
    mediaSeekButtons(Boolean(t.episode_id));
  }
}

/** Play when paused, pause when playing; does nothing when no track is loaded. */
export function toggle() {
  if (!current()) return;
  if (!audio.paused) { userPause(); return; }
  if (dropped.timer) { reloadDropped(); return; }      // trying again after a drop: now
  if (audio.error) { reloadAfterError(); return; }    // gave up earlier: load it again
  audio.play().catch(() => {});
}

/** Pause because the listener asked (button, key, headset): no more tries
 *  after a dropped connection either. */
function userPause() {
  cancelRetry();
  audio.pause();
}

/** Skip to the next track. At the end of the queue it starts over when repeat
 *  is "all" and otherwise only shows "End of the list". Does nothing with an
 *  empty queue. */
export function next() {
  if (!queue.length) return;
  if (index < queue.length - 1) load(index + 1, true);
  else if (repeat === "all" && queue.length) load(0, true);
  else toast("End of the list");
  emitQueue();
}

/** Go back: restart the current track when it is more than 4 seconds in or is
 *  the first one, otherwise play the previous track. */
export function prev() {
  if (audio.currentTime > 4 || index === 0) audio.currentTime = 0;
  else load(index - 1, true);
  emitQueue();
}

/** Make the play button show "pause" while playing and "play" otherwise (icon and label). */
function setPlayIcon(playing) {
  mount(ui.play, icon(playing ? "pause" : "play", "fill"));
  ui.play.setAttribute("aria-label", playing ? "Pause" : "Play");
}

/** Set a range input's --fill CSS variable to how far along its value is, in percent of its range. */
function setFill(input) {
  const pct = (Number(input.value) - Number(input.min)) / (Number(input.max) - Number(input.min)) * 100;
  input.style.setProperty("--fill", `${pct}%`);
}

/** Apply volume v (0..100) to the audio element, the slider and the speaker icon,
 *  and remember it in localStorage. A sleep-timer fade that runs stops: the
 *  listener chose a level (here, in the pop-out or on the "now playing" page). */
function setVolume(v) {
  clearInterval(fading); fading = 0;
  audio.volume = v / 100;
  ui.volume.value = v;
  setFill(ui.volume);
  paintMute();
  localStorage.setItem("crate.volume", String(v));
}
/** Speaker icon for the current sound: crossed out when muted or at zero, small below 45, else full. */
function paintMute() {
  const v = Math.round(audio.volume * 100);
  mount(ui.mute, icon(v === 0 || audio.muted ? "speaker-slash" : v < 45 ? "speaker-low" : "speaker-high"));
}

// ---------------------------------------------------------------- podcast positions

// A podcast episode resumes where it was left, here or on the iPod, and its
// position is saved to the server every few seconds and on pause, so the next
// iPod sync and other devices pick it up (podcastsapi.py). Stopping within the
// last minute counts as played, as it does on the iPod (podcastipod.NEAR_END_MS).
let resumeAt = 0;
let lastSave = 0;
const SAVE_EVERY_MS = 15000;
const NEAR_END_S = 60;

/** Save the current podcast episode's position to the server; does nothing
 *  for library tracks. Plain calls are limited to one per SAVE_EVERY_MS.
 *  `force` saves at once, counts a stop within the last minute as played and
 *  fires "md:episode-state" on window when the request has settled. `played`
 *  marks the episode played (position back to 0). Every save also fires
 *  "md:episode-progress" ({ episode_id, position_ms, played }) at once, for
 *  the pages that show the episode. */
function saveEpisodeState({ force = false, played = false } = {}) {
  const t = current();
  if (!t || !t.episode_id || (!audio.duration && !played)) return;
  const now = Date.now();
  if (!force && now - lastSave < SAVE_EVERY_MS) return;
  lastSave = now;
  if (!played && force && audio.duration && audio.currentTime >= audio.duration - NEAR_END_S) played = true;
  const position_ms = played ? 0 : Math.round(audio.currentTime * 1000);
  t.position_ms = position_ms;
  const body = played ? { played: true } : { position_ms };
  window.dispatchEvent(new CustomEvent("md:episode-progress", { detail: { episode_id: t.episode_id, position_ms, played } }));
  const saved = fetch(`/api/podcasts/episodes/${t.episode_id}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), keepalive: true,
  }).catch(() => {});
  // A pause or the end of an episode: the automatic iPod podcast sync (ipod/autosync.js) may follow.
  if (force) saved.then(() => window.dispatchEvent(new CustomEvent("md:episode-state", { detail: { episode_id: t.episode_id, played } })));
}

// ---------------------------------------------------------------- sleep timer and speed (sleeptimer.js)

let stopAtEnd = null;   // called when the playing track ends; playing stops there instead of going on
let fading = 0;         // the fade-out's interval, while one runs
let fadeLevel = 1;      // the volume before the fade, put back when it ends

/** Stop playing when the current track ends instead of going on to the next,
 *  and call `done` then. null cancels it. */
export function stopAtTrackEnd(done) {
  stopAtEnd = done;
}

/** Turn the sound down over `ms` milliseconds, pause, and put the volume back
 *  where it was, so the next play starts at the usual level. Changing the
 *  volume during the fade stops the fade (and the pause): see setVolume. */
export function fadeOutAndPause(ms = 8000) {
  if (fading) return;
  if (audio.paused) { audio.pause(); return; }
  fadeLevel = audio.volume;
  const started = performance.now();
  fading = setInterval(() => {
    const left = 1 - (performance.now() - started) / ms;
    if (left > 0) { audio.volume = fadeLevel * left; return; }
    cancelFade();
    audio.pause();
  }, 200);
}

/** Stop a fade-out that runs (a new timer was picked) and put the volume back. */
export function cancelFade() {
  if (!fading) return;
  clearInterval(fading); fading = 0;
  audio.volume = fadeLevel;
}

const SPEED_KEY = "crate.podcastSpeed";
export const SPEEDS = [0.8, 1, 1.2, 1.5, 1.75, 2];

/** The speed podcast episodes play at (1 is normal), as last chosen on this device. */
export function podcastSpeed() {
  const v = Number(localStorage.getItem(SPEED_KEY));
  return SPEEDS.includes(v) ? v : 1;
}

/** Play podcast episodes at `rate` from now on (the one playing too). Music always plays at 1. */
export function setPodcastSpeed(rate) {
  localStorage.setItem(SPEED_KEY, String(rate));
  applySpeed(current());
  emit();
}

/** The playing speed for item t: the podcast speed for an episode, else normal.
 *  defaultPlaybackRate is the one a newly loaded file starts with. */
function applySpeed(t) {
  const rate = t?.episode_id ? podcastSpeed() : 1;
  audio.defaultPlaybackRate = rate;
  audio.playbackRate = rate;
}

// ---------------------------------------------------------------- plays (plays.py)
// A song counts as played once half of it, or four minutes, has been heard
// (a seek does not count as hearing), the rule Last.fm uses. The server keeps
// it with the music apps' plays, for their "most played" and "recently played".
// Podcast episodes keep their own "played" mark and are not counted here.

const PLAY_SHARE = 0.5;
const PLAY_MAX_S = 240;
const PLAY_MIN_LENGTH_S = 30;   // shorter songs (intros, jingles) are not counted
let heard = 0;          // seconds of the loaded song heard so far
let heardAt = null;     // where the last timeupdate was, to measure the next step
let counted = false;    // this song's play was sent

/** A new song is loaded: nothing heard of it yet. */
function resetHeard() {
  heard = 0; heardAt = null; counted = false;
}

/** Add the time heard since the last timeupdate, and send the play once enough is heard. */
function countHeard() {
  const t = current();
  const step = audio.currentTime - (heardAt ?? audio.currentTime);
  heardAt = audio.currentTime;
  if (counted || !t?.path || t.url || audio.paused) return;
  if (step > 0 && step < 2) heard += step;   // timeupdate comes 4 times a second; a seek jumps further
  if (audio.duration < PLAY_MIN_LENGTH_S || heard < Math.min(audio.duration * PLAY_SHARE, PLAY_MAX_S)) return;
  counted = true;
  fetch("/api/plays", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ path: t.path }) })
    .then((r) => r.ok && r.json()).then((r) => { if (r?.recorded) bumpPlay(t.path); })
    .catch(() => {});   // a play that did not get through is not worth a message
}

// ---------------------------------------------------------------- next song warm-up
// In the last WARM_BEFORE_S seconds of a song, a hidden audio element starts
// loading the next one. The browser keeps what it fetched for the same URL,
// so the next song starts at once: on the local network the pause between
// two songs went from 55-200 ms to 10-40 ms (more over the internet).

const WARM_BEFORE_S = 30;
let warmer = null;      // the hidden audio element, made on first use
let warmedFor = null;   // the queue item it loads

/** The item that plays when the current one ends, or null (none, the same
 *  song again, a podcast episode, or a sleep timer stopping there). */
function upNext() {
  if (stopAtEnd || repeat === "one") return null;
  const n = index < queue.length - 1 ? queue[index + 1] : repeat === "all" ? queue[0] : null;
  return n && !n.url && n !== queue[index] ? n : null;
}

/** Near the end of a song, start loading the next one (once per item). */
function warmNext() {
  if (!audio.duration || audio.duration - audio.currentTime > WARM_BEFORE_S) return;
  const n = upNext();
  if (!n || n === warmedFor) return;
  warmedFor = n;
  warmer ??= Object.assign(new Audio(), { preload: "auto", muted: true });
  warmer.src = streamUrl(n.path);
}

/** Let the hidden element go once the next song plays: its data has done its job. */
function releaseWarmer() {
  if (!warmer?.getAttribute("src")) return;
  warmer.removeAttribute("src");
  warmer.load();
  warmedFor = null;
}

// ---------------------------------------------------------------- wiring

audio.addEventListener("playing", () => { ui.root.dataset.state = "playing"; setPlayIcon(true); reportPosition(); emit(); releaseWarmer(); });
audio.addEventListener("pause", () => { ui.root.dataset.state = dropped.timer ? "loading" : "paused"; setPlayIcon(false); saveEpisodeState({ force: true }); reportPosition(); emit(); });
audio.addEventListener("seeked", reportPosition);
audio.addEventListener("ratechange", reportPosition);
// Leaving the page (tab closed, navigation away) saves the position at once.
window.addEventListener("pagehide", () => saveEpisodeState({ force: true }));
audio.addEventListener("waiting", () => { ui.root.dataset.state = "loading"; });
audio.addEventListener("ended", () => {
  saveEpisodeState({ force: true, played: true });
  if (stopAtEnd) { const done = stopAtEnd; stopAtEnd = null; done(); emit(); emitQueue(); return; }
  if (repeat === "one") load(index, true);
  else if (index < queue.length - 1) load(index + 1, true);
  else if (repeat === "all" && queue.length) load(0, true);
  else emit();
  emitQueue();
});
// A connection that drops mid-song (phone between networks, server restarting)
// is not a broken file. Chrome often reports nothing then: the song just waits
// for data that never comes. So a network error, no progress for STALL_MS while
// it should play, or the browser coming back online tries the same song again
// from where it stopped, a few times with growing pauses.
const RETRY_DELAYS_MS = [2000, 5000, 10000, 20000];   // about 40 s in all: a server restart fits
const STALL_MS = 12000;
let dropped = { path: null, tries: 0, timer: 0, at: 0 };
let lastProgress = 0;   // performance.now() when the song last moved on (or was reloaded)

/** Plan another try of the current song (at once with `soon`); false when the
 *  tries for this song are used up or nothing is loaded. */
function retryAfterDrop(soon = false) {
  const t = current();
  if (!t) return false;
  if (dropped.path !== t.path) dropped = { path: t.path, tries: 0, timer: 0, at: 0 };
  if (dropped.tries >= RETRY_DELAYS_MS.length) return false;
  if (dropped.tries === 0) toast("Connection lost. Trying again…");
  dropped.at = Math.max(audio.currentTime || 0, resumeAt, dropped.at);
  ui.root.dataset.state = "loading";
  clearTimeout(dropped.timer);
  dropped.timer = setTimeout(reloadDropped, soon ? 0 : RETRY_DELAYS_MS[dropped.tries]);
  dropped.tries++;
  return true;
}

/** Load the current song again and play on from where the connection dropped. */
function reloadDropped() {
  dropped.timer = 0;
  lastProgress = performance.now();
  const t = current();
  if (!t || t.path !== dropped.path) return;
  audio.src = t.url || streamUrl(t.path);
  applySpeed(t);
  resumeAt = dropped.at;
  audio.play().catch(() => { ui.root.dataset.state = "paused"; emit(); });
}

/** Whether a song should be playing but has no data to play on with. */
const starved = () => Boolean(current()) && !audio.paused && audio.readyState < audio.HAVE_FUTURE_DATA;

/** Every 2 s: a song stuck for STALL_MS gets another try; when the tries are
 *  used up it stops waiting (pressing play starts a new round). */
function watchStall() {
  if (!starved() || dropped.timer || performance.now() - lastProgress < STALL_MS) return;
  if (!retryAfterDrop()) giveUp();
}

/** No more tries planned (the listener paused, or another song was picked). */
function cancelRetry() {
  clearTimeout(dropped.timer);
  dropped = { path: null, tries: 0, timer: 0, at: 0 };
}

/** Load the current song again from where it stopped (after giving up on a
 *  dropped connection, the listener pressed play). */
function reloadAfterError() {
  const t = current();
  audio.src = t.url || streamUrl(t.path);
  applySpeed(t);
  audio.play().catch(() => { ui.root.dataset.state = "paused"; emit(); });
}

/** The tries are used up: stop waiting and say so; pressing play loads the
 *  song again from the same place (resumeAt) and starts a new round. */
function giveUp() {
  resumeAt = Math.max(dropped.at, audio.currentTime || 0);
  dropped = { path: null, tries: 0, timer: 0, at: 0 };
  audio.pause();
  ui.root.dataset.state = "paused";
  setPlayIcon(false);
  toast("No connection to Music Dash. Press play to try again.", 5000);
}
setInterval(watchStall, 2000);

window.addEventListener("online", () => { if (starved()) retryAfterDrop(true); });
audio.addEventListener("timeupdate", () => { if (!audio.seeking) lastProgress = performance.now(); });
audio.addEventListener("play", () => { lastProgress = performance.now(); });
audio.addEventListener("playing", () => {
  lastProgress = performance.now();
  clearTimeout(dropped.timer);
  dropped = { path: null, tries: 0, timer: 0, at: 0 };
});

audio.addEventListener("error", () => {
  if (!audio.src) return;
  // While trying again after a drop, any error (a reload that cannot connect
  // reports "not supported") is the connection, not the file.
  const err = audio.error, retrying = dropped.path !== null && dropped.path === current()?.path;
  if (err && (err.code === err.MEDIA_ERR_NETWORK || retrying)) {
    if (retryAfterDrop()) return;
    if (retrying) { giveUp(); return; }
  }
  ui.root.dataset.state = "paused";
  setPlayIcon(false);
  const failed = () => toast("This file could not be played");
  const t = current();
  if (!healer || !t || t.url || healed.has(t.path)) { failed(); return; }
  healed.add(t.path);
  // Asking the server failed too: the server is out of reach, not the file
  // broken. Say so, and leave the song a later attempt at repair.
  const unreachable = (e) => e && (e.status === 0 || (e.status >= 502 && e.status <= 504));
  healer(t).then((ok) => { if (!ok) failed(); },
    (e) => { if (unreachable(e)) { healed.delete(t.path); toast(e.message, 5000); } else failed(); });
});
audio.addEventListener("loadedmetadata", () => {
  ui.dur.textContent = clock(audio.duration);
  if (resumeAt > 0 && resumeAt < audio.duration - 5) audio.currentTime = resumeAt;
  resumeAt = 0;
  reportPosition();
});
audio.addEventListener("timeupdate", () => {
  if (seeking || !audio.duration) return;
  timeListeners.forEach((fn) => fn(audio.currentTime, audio.duration));
  saveEpisodeState();
  countHeard();
  warmNext();
  ui.seek.value = String(Math.round((audio.currentTime / audio.duration) * 1000));
  setFill(ui.seek);
  ui.cur.textContent = clock(audio.currentTime);
});

ui.seek.addEventListener("input", () => {
  seeking = true;
  setFill(ui.seek);
  if (audio.duration) ui.cur.textContent = clock((ui.seek.value / 1000) * audio.duration);
});
ui.seek.addEventListener("change", () => {
  if (audio.duration) audio.currentTime = (ui.seek.value / 1000) * audio.duration;
  seeking = false;
});

ui.play.addEventListener("click", toggle);
ui.next.addEventListener("click", next);
ui.prev.addEventListener("click", prev);
ui.volume.addEventListener("input", () => { audio.muted = false; setVolume(Number(ui.volume.value)); });
audio.addEventListener("volumechange", () => volumeListeners.forEach((fn) => fn(volumeState())));
ui.mute.addEventListener("click", () => {
  toggleMute();
});

// ---------------------------------------------------------------- OS media controls
// Lock screen, headset buttons, media keys, a car's display and the browser's
// own media hub all go through the Media Session API.

/** Give the OS one media action (a browser that does not know the action refuses it; that is fine). */
function mediaAction(name, handler) {
  try { navigator.mediaSession.setActionHandler(name, handler); } catch { /* not supported here */ }
}

/** Tell the OS whether we play, how long the track is and how far it has come,
 *  so its scrubber shows the right place. */
function reportPosition() {
  if (!("mediaSession" in navigator)) return;
  navigator.mediaSession.playbackState = !current() ? "none" : audio.paused ? "paused" : "playing";
  if (!navigator.mediaSession.setPositionState) return;
  const length = audio.duration;
  try {
    if (Number.isFinite(length) && length > 0) {
      navigator.mediaSession.setPositionState({ duration: length, playbackRate: audio.playbackRate || 1, position: Math.min(audio.currentTime, length) });
    } else {
      navigator.mediaSession.setPositionState();   // length unknown: no scrubber
    }
  } catch { /* an older browser refused the values */ }
}

/** Skip-back / skip-ahead buttons for podcast episodes only. Phones show them
 *  in place of previous/next on the lock screen, which is wrong for music. */
function mediaSeekButtons(on) {
  const jump = (sign) => (details) => { seekTo(audio.currentTime + sign * (details.seekOffset || 30)); reportPosition(); };
  mediaAction("seekbackward", on ? jump(-1) : null);
  mediaAction("seekforward", on ? jump(1) : null);
}

if ("mediaSession" in navigator) {
  // Explicit play and pause: a headset may send "pause" twice in a row.
  mediaAction("play", () => { if (current() && audio.paused) toggle(); });
  mediaAction("pause", userPause);
  mediaAction("stop", userPause);
  mediaAction("nexttrack", next);
  mediaAction("previoustrack", prev);
  // Dragging the OS scrubber.
  mediaAction("seekto", (details) => { seekTo(details.seekTime); reportPosition(); });
}

// Keyboard: space toggles, shift+arrows skip. Ignored while typing.
document.addEventListener("keydown", (e) => {
  const at = e.target instanceof Element ? e.target : null;   // synthetic events may target the document
  if (at?.closest("input, textarea, select, [contenteditable]")) return;
  if (e.code === "Space" && !at?.closest("button, a")) { e.preventDefault(); toggle(); }
  else if (e.shiftKey && e.key === "ArrowRight") next();
  else if (e.shiftKey && e.key === "ArrowLeft") prev();
});

setPlayIcon(false);
// A missing or damaged stored volume must not stop the page from starting.
const storedVolume = Number(localStorage.getItem("crate.volume") ?? 80);
setVolume(Number.isFinite(storedVolume) ? Math.min(100, Math.max(0, storedVolume)) : 80);
setFill(ui.seek);
