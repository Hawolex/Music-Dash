// Sleep timer and podcast speed.
//
// The sleep timer stops playing after a chosen time (the sound fades out over
// the last seconds) or at the end of the song that plays now. It lives in this
// tab only: closing the page ends it. The moon button in the player bar and
// the queue panel's "Sleep timer" button both open its menu.
//
// Podcast speed: episodes can play faster or slower (music never does). The
// choice is kept on this device and used for every episode.

import { pickMenu } from "./ipod/pickmenu.js";
import { toast } from "./dom.js";
import { fmtSpeed } from "./format.js";
import { SPEEDS, cancelFade, current, fadeOutAndPause, onChange, podcastSpeed, setPodcastSpeed, stopAtTrackEnd } from "./player.js";

const MINUTES = [15, 30, 45, 60, 90];
const FADE_MS = 8000;        // the sound fades out over this long before the pause
const LABEL_EVERY_MS = 30000;   // how often the button's "stops in" text is brought up to date

let endsAt = 0;          // when the timer stops playing (ms since 1970), 0 when not set by time
let atTrackEnd = false;  // stops at the end of the playing song
let timer = 0;
let ticker = 0;
const listeners = new Set();

/** Call fn() whenever the timer is set, changed, cancelled or has stopped playing. */
export function onSleepChange(fn) {
  listeners.add(fn);
}

/** Whether a sleep timer is set. */
export const sleepOn = () => Boolean(endsAt || atTrackEnd);

/** The timer in words: "Stops in 23 min", "Stops after this song", or "" when off. */
export function sleepText() {
  if (atTrackEnd) return "Stops after this song";
  if (!endsAt) return "";
  const min = Math.max(1, Math.ceil((endsAt - Date.now()) / 60000));
  return `Stops in ${min} min`;
}

/** Cancel the timer without telling anyone (set() and the end of a timer do that). */
function clear() {
  clearTimeout(timer); clearInterval(ticker);
  timer = ticker = 0; endsAt = 0; atTrackEnd = false;
  stopAtTrackEnd(null);
}

/** Set the timer: a number of minutes, "track" (the end of this song) or "off".
 *  A fade-out of the last timer that is still running stops. */
function set(choice) {
  clear();
  cancelFade();
  if (choice === "track") {
    atTrackEnd = true;
    stopAtTrackEnd(() => { clear(); paint(); });
  } else if (typeof choice === "number") {
    endsAt = Date.now() + choice * 60000;
    // Start fading so that the pause falls on the chosen minute.
    timer = setTimeout(() => { clear(); paint(); fadeOutAndPause(FADE_MS); }, choice * 60000 - FADE_MS);
    ticker = setInterval(paintButton, LABEL_EVERY_MS);
  }
  paint();
  toast(sleepText() || "Sleep timer off");
}

/** Show the timer's state on the player bar's moon button and tell the listeners. */
function paint() {
  paintButton();
  listeners.forEach((fn) => fn());
}

/** The moon button: lit while a timer runs, its tooltip and label saying when it stops. */
function paintButton() {
  const btn = document.getElementById("btn-sleep");
  if (!btn) return;
  const text = sleepText();
  btn.classList.toggle("is-on", Boolean(text));
  btn.title = text || "Sleep timer";
  btn.setAttribute("aria-label", text ? `Sleep timer: ${text.toLowerCase()}` : "Sleep timer");
}

/** The sleep timer's menu under (or over) `anchor`: stop after a time, at the end
 *  of this song, or switch the timer off. */
export async function openSleepMenu(anchor, { above = false } = {}) {
  const on = sleepOn();
  const items = [
    ...MINUTES.map((m) => ({ value: m, label: m < 60 ? `In ${m} minutes` : m === 60 ? "In 1 hour" : `In ${m / 60} hours` })),
    { value: "track", label: "At the end of this song" },
  ];
  if (on) items.push({ value: "off", label: "Switch the timer off" });
  const picked = await pickMenu(anchor, items, { title: on ? sleepText() : "Stop playing", above });
  if (picked === "track" && !current()) { toast("Nothing is playing"); return; }
  if (picked !== undefined) set(picked);
}

/** The podcast speed menu under (or over) `anchor`, the speed in use ticked. */
export async function openSpeedMenu(anchor, { above = false } = {}) {
  const now = podcastSpeed();
  const picked = await pickMenu(anchor, SPEEDS.map((r) => ({ value: r, label: r === 1 ? "1× (normal)" : fmtSpeed(r), checked: r === now })),
    { title: "Podcast speed", above });
  if (picked !== undefined) setPodcastSpeed(picked);
}

/** Wire the player bar's moon and speed buttons (once, at startup). The speed
 *  button only shows while a podcast episode is loaded. */
export function bindSleepButtons(sleepBtn, speedBtn) {
  sleepBtn?.addEventListener("click", (ev) => openSleepMenu(ev.currentTarget, { above: true }));
  if (!speedBtn) return;
  speedBtn.addEventListener("click", (ev) => openSpeedMenu(ev.currentTarget, { above: true }));
  // Show the speed button for episodes only, with the speed in use.
  const paintSpeed = () => {
    speedBtn.hidden = !current()?.episode_id;
    speedBtn.textContent = fmtSpeed(podcastSpeed());
    speedBtn.setAttribute("aria-label", `Podcast speed ${fmtSpeed(podcastSpeed())}`);
  };
  onChange(paintSpeed);
  paintSpeed();
}
