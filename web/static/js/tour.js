// A short tour of the app: six stops, each a highlight on the real page element
// with two sentences beside it. Shown once to every user after their first login
// (app.js starts it when the user is `tour_pending`); "Show the tour again" on the
// profile page starts it later. Finishing or skipping it is remembered on the
// server (POST /api/auth/tour), so it does not come back on another device.
//
// A stop whose element is not on the page (the iPod item on a phone, say) is
// left out. Esc skips; the arrow keys go back and forth.

import { api } from "./api.js";
import { h, icon, mount } from "./dom.js";

/** The stops: the first visible match of `targets` is highlighted. */
const STOPS = [
  { targets: [".home-card", '[data-nav="home"]'], title: "Home",
    text: "Your start page: what is playing, your iPod, the queue, playlists and podcasts. New music shows up here too." },
  { targets: ["#topbar-search", '[data-nav="search"]'], title: "Search",
    text: "Find songs, artists and albums as you type. Right-click a song (or press and hold on a phone) for Play next, Add to playlist and more." },
  { targets: ["#player"], title: "The player",
    text: "It stays at the bottom while you look around. The queue button shows what plays next, and the cover opens Now playing with the lyrics." },
  { targets: ['[data-nav="artists"]', '[data-nav="coverflow"]'], title: "Your music",
    text: "Browse by artist, or flip through your albums in Cover Flow." },
  { targets: ["#user-chip-top", "#user-chip", "#nav-more"], title: "Your profile and music apps",
    text: "Your playlists, favourites and password live here. Make an app password there to play your music in apps like Substreamer or Amperfy." },
  { targets: ['[data-nav="ipod"]'], title: "iPod",
    text: "Plug in an iPod and open this page in Chrome or Edge to put music and podcasts on it. No iTunes needed." },
];

let running = null;   // the tour on screen, so it is never started twice

/** The first element of `selectors` that is on screen, or null. */
function visible(selectors) {
  for (const sel of selectors) {
    for (const el of document.querySelectorAll(sel)) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden") return el;
    }
  }
  return null;
}

/** Start the tour (does nothing while one is already showing). */
export function startTour() {
  if (running) return;
  const stops = STOPS.map((s) => ({ ...s, el: visible(s.targets) })).filter((s) => s.el);
  if (!stops.length) return;
  let i = 0;

  const spot = h("div.tour-spot", { "aria-hidden": "true" });
  const count = h("p.tour-count");
  const title = h("h2.tour-title", { id: "tour-title" });
  const text = h("p.tour-text");
  const back = h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => go(i - 1) }, icon("arrow-left"), "Back");
  const next = h("button.btn.btn-primary.btn-small", { type: "button", onclick: () => go(i + 1) });
  const skip = h("button.tour-skip", { type: "button", onclick: () => end() }, "Skip the tour");
  const card = h("div.tour-card", { role: "dialog", "aria-modal": "true", "aria-labelledby": "tour-title" },
    count, title, text, h("div.tour-actions", skip, h("span.tour-nav", back, next)));
  const root = h("div.tour", spot, card);

  /** Put the highlight on stop `n` and the card beside it (or finish after the last). */
  function go(n) {
    if (n < 0) return;
    if (n >= stops.length) return end();
    i = n;
    const stop = stops[i];
    mount(count, `${i + 1} of ${stops.length}`);
    mount(title, stop.title);
    mount(text, stop.text);
    back.hidden = i === 0;
    mount(next, ...(i === stops.length - 1 ? ["Done", icon("check")] : ["Next", icon("arrow-right")]));
    stop.el.scrollIntoView({ block: "nearest" });
    place();
    next.focus();
  }

  /** Size the highlight to the current element and keep the card on screen, below it when there is room
   *  (phones: at the top or bottom, away from the element). */
  function place() {
    const r = stops[i].el.getBoundingClientRect();
    const pad = 6;
    Object.assign(spot.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`,
      width: `${r.width + 2 * pad}px`, height: `${r.height + 2 * pad}px` });
    if (window.innerWidth <= 560) {
      // Phones: the card spans the width, at the bottom, or at the top when the
      // element is in the lower half (the tab bar), so it never hides it.
      const low = r.top + r.height / 2 > window.innerHeight / 2;
      Object.assign(card.style, low ? { top: "12px", bottom: "auto" } : { top: "auto", bottom: "" });
      return;
    }
    const c = card.getBoundingClientRect();
    const below = r.bottom + pad + 12;
    const top = below + c.height < window.innerHeight ? below : Math.max(12, r.top - pad - 12 - c.height);
    const left = Math.min(Math.max(12, r.left), window.innerWidth - c.width - 12);
    Object.assign(card.style, { top: `${top}px`, left: `${left}px` });
  }

  /** Keys: Esc skips, arrows move. */
  function onKey(ev) {
    if (ev.key === "Escape") end();
    else if (ev.key === "ArrowRight") go(i + 1);
    else if (ev.key === "ArrowLeft") go(i - 1);
  }

  /** Take the tour away and remember that it was seen. */
  function end() {
    root.remove();
    window.removeEventListener("resize", place);
    window.removeEventListener("keydown", onKey);
    running = null;
    api.post("auth/tour", { done: true }).catch(() => { /* it may show once more; harmless */ });
  }

  running = root;
  document.body.append(root);
  window.addEventListener("resize", place);
  window.addEventListener("keydown", onKey);
  go(0);
}
