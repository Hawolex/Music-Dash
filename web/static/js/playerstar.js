// Star (favourite) and rating (1-5) for the track that is playing: wired onto
// a button / a row of stars in the player bar and in the pop-out. They follow
// the queue and every change made elsewhere on the page, and hide for items
// that are not library tracks (podcast episodes carry their own url).

import { h, icon, mount } from "./dom.js";
import { isStarred, loadStars, onStarChange, setStar } from "./favorites.js";
import { current, onChange } from "./player.js";
import { loadRatings, onRatingChange, ratingOf, setRating } from "./ratings.js";

/** Make `btn` the star of the playing track; returns a function that unhooks it. */
export function wireNowPlayingStar(btn) {
  // Draw the star for the playing track; the button hides when nothing is
  // playing or the item is not a library track.
  const paint = () => {
    const t = current();
    const ok = !!t && !!t.path && !t.url;
    btn.hidden = !ok;
    if (!ok) return;
    const on = isStarred("track", t.path);
    btn.classList.toggle("is-on", on);
    btn.setAttribute("aria-pressed", String(on));
    btn.setAttribute("aria-label", on ? "Remove from favourites" : "Add to favourites");
    btn.title = on ? "Favourite (click to remove)" : "Add to favourites";
    mount(btn, icon("star", on ? "fill" : "light"));
  };
  btn.addEventListener("click", () => {
    const t = current();
    if (t && t.path && !t.url) setStar("track", t.path, !isStarred("track", t.path));
  });
  const unsubs = [onChange(paint), onStarChange(paint)];
  paint();
  loadStars();
  return () => unsubs.forEach((fn) => fn());
}

/**
 * Make `el` (an empty span) the rating of the playing track: five stars, a
 * click sets that rating, a click on the current rating clears it. Returns a
 * function that unhooks it.
 */
export function wireNowPlayingRating(el) {
  const buttons = [1, 2, 3, 4, 5].map((n) => h("button", {
    type: "button", title: `${n} of 5`,
    onclick: () => {
      const t = current();
      if (t && t.path && !t.url) setRating(t.path, ratingOf(t.path) === n ? 0 : n);
    },
  }));
  mount(el, buttons);
  // Fill the stars up to the playing track's rating; the row hides when
  // nothing is playing or the item is not a library track.
  const paint = () => {
    const t = current();
    const ok = !!t && !!t.path && !t.url;
    el.hidden = !ok;
    if (!ok) return;
    const r = ratingOf(t.path);
    el.classList.toggle("is-empty", !r);
    el.setAttribute("aria-label", r ? `Rated ${r} of 5` : "Not rated");
    buttons.forEach((b, i) => {
      mount(b, icon("star", i < r ? "fill" : "light"));
      b.setAttribute("aria-label", `Rate ${t.title || "this song"} ${i + 1} of 5`);
      b.setAttribute("aria-pressed", String(i + 1 === r));
    });
  };
  const unsubs = [onChange(paint), onRatingChange(paint)];
  paint();
  loadRatings().then(paint, () => {});
  return () => unsubs.forEach((fn) => fn());
}
