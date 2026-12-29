// Favourites: starred artists, albums and tracks, e.g. what to sync to an iPod.
// Offers "play all", adding the starred songs to an iPod or a playlist, and an
// M3U playlist download of everything starred.

import { api } from "../api.js";
import { emptyState, errorBox, h, icon, mount, skeletonRows } from "../dom.js";
import { bytes, plural } from "../format.js";
import { onStarChange, setStar } from "../favorites.js";
import { playQueue } from "../player.js";
import { isActive, onCleanup, route } from "../router.js";
import { albumTile, artistTile } from "../tiles.js";
import { trackTable } from "../tracktable.js";
import { addToIpodButton } from "../ipod/button.js";
import { addToPlaylistButton } from "../playlists.js";

const PREFIX_KEY = "crate.m3uPrefix";

/** A starred artist or album that is no longer on disk (moved, split or deleted):
 * no link, no cover, just its name and a button to drop the star. */
function missingTile(kind, ref, title) {
  const btn = h("button.btn.btn-ghost.btn-small", {
    type: "button", onclick: () => { btn.disabled = true; setStar(kind, ref, false); },
  }, icon("x"), "Remove from favourites");
  return h(`div.album-tile.is-missing`,
    h("div.missing-cover", icon(kind === "artist" ? "user" : "disc")),
    h("span.album-title", title),
    h("span.album-meta", "Missing on disk"),
    btn);
}

route("favorites", async (view, { token }) => {
  mount(view, h("section.favs-page", h("header.page-head", h("h1.page-title", "Favourites")), skeletonRows(8)));

  // Fetch everything starred and rebuild the whole page: the empty state, or
  // the action bar (play, add to iPod/playlist, M3U download) and the artist,
  // album and song sections. Items no longer on disk get a "missing" tile.
  // Runs once on entry and again shortly after any star changes.
  async function load() {
    let data;
    try {
      data = await api.get("favorites", {}, "favs");
    } catch (err) {
      if (isActive(token)) mount(view, errorBox(err.message, load));
      return;
    }
    if (!isActive(token)) return;

    const { artists = [], albums, tracks, total } = data;
    if (!artists.length && !albums.length && !tracks.length) {
      mount(view, h("section.favs-page",
        h("header.page-head", h("h1.page-title", "Favourites")),
        emptyState("star", "No favourites yet",
          "Tap the star on an artist, an album or a song. Everything starred is collected here, ready to play or to export for your iPod.")));
      return;
    }

    const prefix = h("input.input.m3u-prefix", {
      type: "text", value: localStorage.getItem(PREFIX_KEY) || "",
      placeholder: "Folder prefix, e.g. \\\\NAS\\music (optional)",
      "aria-label": "Path prefix for the playlist file",
    });
    // Full labels on desktop, short ones on phones (views.css .lbl-long / .lbl-short).
    const lbl = (long, short) => h("span", h("span.lbl-long", long), h("span.lbl-short", short));
    const download = h("a.btn.btn-ghost", { download: "", title: "Download everything starred as an M3U playlist file" },
      icon("download-simple"), lbl("Download playlist (M3U)", "M3U"));
    // Remember the typed folder prefix (localStorage) and point the download
    // link at the M3U export with it; no `prefix` parameter when it is empty.
    const setHref = () => {
      localStorage.setItem(PREFIX_KEY, prefix.value.trim());
      download.href = `/api/favorites.m3u${prefix.value.trim() ? `?prefix=${encodeURIComponent(prefix.value.trim())}` : ""}`;
    };
    prefix.addEventListener("input", setHref);
    setHref();

    mount(view, h("section.favs-page",
      h("header.page-head",
        h("h1.page-title", "Favourites"),
        h("p.page-sub", `${plural(artists.length, "artist")}, ${plural(albums.length, "album")} and ${plural(tracks.length, "song")}: ` +
          `${plural(total.tracks, "track")}, ${bytes(total.bytes)} in all.`),
      ),
      h("div.toolbar.favs-actions",
        tracks.length ? h("button.btn.btn-primary", { type: "button", onclick: () => playQueue(tracks, 0) },
          icon("play", "fill"), lbl("Play starred songs", "Play")) : null,
        tracks.length ? addToIpodButton(() => tracks, { label: lbl("Add starred songs to iPod", "iPod") }) : null,
        tracks.length ? addToPlaylistButton(() => tracks, { label: lbl("Add starred songs to playlist", "Playlist"), suggest: "Favourites" }) : null,
        download, prefix,
      ),
      artists.length ? h("section.favs-section",
        h("h2.section-title", "Artists"),
        h("div.artist-grid", artists.map((a) => (a.tracks ? artistTile(a) : missingTile("artist", a.name, a.name))))) : null,
      albums.length ? h("section.favs-section",
        h("h2.section-title", "Albums"),
        h("div.album-grid", albums.map((a) => (!a.tracks ? missingTile("album", a.ref, a.ref) : albumTile({
          artist: a.artist || a.ref.split("/")[0],
          dir: a.dir || a.ref.split("/").slice(1).join("/"),
          title: a.album || a.dir || a.ref,
          meta: [a.year, plural(a.tracks, "track"), bytes(a.bytes)].filter(Boolean).join(" · "),
        }))))) : null,
      tracks.length ? h("section.favs-section",
        h("h2.section-title", "Songs"),
        trackTable(tracks, { columns: ["album", "format", "quality", "length"], caption: "Starred songs" })) : null,
    ));
  }

  // Unstarring here removes the item on the next reload of the list.
  let timer;
  onCleanup(onStarChange(() => { clearTimeout(timer); timer = setTimeout(load, 600); }));
  load();
});
