// Album tiles, artist tiles and the pager.

import { api } from "./api.js";
import { cover, h, icon } from "./dom.js";
import { albumItems, artistItems, attachMenu, genreItems } from "./contextmenu.js";
import { num, plural } from "./format.js";
import { artistHref, genreHref } from "./player.js";

/** The songs of one album, for the tile's menu (play, add to playlist/iPod). */
export const albumTracks = (artist, dir) => api.get("album", { artist, dir }).then((d) => d.tracks || []);

/** Everything by one artist: every album's songs, then the singles. */
export async function artistTracks(name) {
  const data = await api.get("artist", { name });
  const albums = await Promise.all((data.albums || []).map((a) => api.get("album", { artist: name, dir: a.dir })));
  return [...albums.flatMap((a) => a.tracks || []), ...(data.singles || [])];
}

/** How many songs a genre mix holds (one page of the search API). */
const MIX_SIZE = 200;

/** A random mix of one genre, drawn anew on every call: for the genre menu (play, add to playlist/iPod). */
export const genreMix = (genre) => api.get("search", { genre, sort: "random", size: MIX_SIZE }).then((d) => d.items || []);

/**
 * A link to a genre's songs with the genre menu on right-click / long-press.
 * tag: the element to make ("a.genre-tag", "a.genre-link").
 */
export function genreLink(tag, genre) {
  const link = h(tag, { href: genreHref(genre), title: `Search genre ${genre}` }, genre);
  return attachMenu(link, () => genreItems(genre, () => genreMix(genre)), { title: genre });
}

/** Square sleeve tile linking to an album (or to the artist for Mix folders). */
export function albumTile({ artist, dir, title, meta, badge, coverSource }) {
  const isMix = dir === "Mix" || !dir;
  const link = isMix
    ? artistHref(artist)
    : `#/album/${encodeURIComponent(artist)}/${encodeURIComponent(dir)}`;
  const tile = h("a.album-tile", { href: link },
    cover(coverSource || { dir: `${artist}/${dir}` }, { size: 320, alt: "" }),
    h("span.album-title", title || (isMix ? "Singles" : dir), badge ? [" ", badge] : null),
    meta ? h("span.album-meta", meta) : null,
  );
  return isMix
    ? attachMenu(tile, () => artistItems(artist, () => artistTracks(artist)), { title: artist })
    : attachMenu(tile, () => albumItems({ artist, dir, title }, () => albumTracks(artist, dir)), { title: title || dir });
}

/** Round portrait tile for an artist. */
export function artistTile(a, { compact = false } = {}) {
  const tile = h(`a.artist-tile${compact ? ".is-compact" : ""}`, { href: artistHref(a.name) },
    cover({ artist: a.name }, { size: compact ? 160 : 320, round: true, alt: "" }),
    h("span.artist-name", a.name),
    h("span.artist-meta", compact ? plural(a.tracks, "track") : `${plural(a.tracks, "track")}, ${Number(a.gb).toFixed(1)}\u00a0GB`),
  );
  return attachMenu(tile, () => artistItems(a.name, () => artistTracks(a.name)), { title: a.name });
}

/** Page navigation: previous / numbered pages / next, with a range summary. */
export function pager({ page, size, total, onPage, noun = "tracks" }) {
  const pages = Math.max(1, Math.ceil(total / size));
  if (total <= size) return h("div");
  const from = (page - 1) * size + 1;
  const to = Math.min(page * size, total);

  const numbers = [];
  // Add the numbered button for page p; the current page is marked.
  const add = (p) => numbers.push(
    h("button.page-no", {
      type: "button",
      "aria-current": p === page ? "page" : null,
      "aria-label": `Page ${p}`,
      onclick: () => onPage(p),
    }, num(p)),
  );
  const shown = new Set([1, pages, page - 1, page, page + 1].filter((p) => p >= 1 && p <= pages));
  let last = 0;
  [...shown].sort((a, b) => a - b).forEach((p) => {
    if (p - last > 1) numbers.push(h("span.pager-gap", { "aria-hidden": "true" }, "…"));
    add(p);
    last = p;
  });

  return h("nav.pager", { "aria-label": "Pages" },
    h("span.pager-info", `${num(from)}-${num(to)} of ${num(total)} ${noun}`),
    h("div.pager-buttons",
      h("button.icon-btn", { type: "button", "aria-label": "Previous page", disabled: page <= 1, onclick: () => onPage(page - 1) }, icon("caret-left")),
      numbers,
      h("button.icon-btn", { type: "button", "aria-label": "Next page", disabled: page >= pages, onclick: () => onPage(page + 1) }, icon("caret-right")),
    ),
  );
}
