// Right-click on the playing track in the player bar: the same actions a song
// has in a list (favourite, rating, playlist, iPod, go to artist/album), for
// the track that plays now. Hidden for items that are not library tracks
// (podcast episodes carry their own url).

import { attachMenu, ipodItem, playlistItems } from "./contextmenu.js";
import { isStarred, setStar } from "./favorites.js";
import { albumHref, artistHref, current } from "./player.js";
import { rateItems } from "./ratings.js";

/** Give `el` (the player's track area, or the pop-out's) a context menu for the playing track. */
export function wireNowPlayingMenu(el, { doc } = {}) {
  attachMenu(el, async () => {
    const t = current();
    if (!t || !t.path || t.url) return [];
    const starred = isStarred("track", t.path);
    return [
      { label: starred ? "Remove from favourites" : "Add to favourites", icon: "star", iconWeight: starred ? "fill" : "light",
        onclick: () => setStar("track", t.path, !starred) },
      { label: "Rate", icon: "star-half", submenu: async () => rateItems(() => [t.path]) },
      { sep: true },
      ...await playlistItems(() => [t]),
      await ipodItem(() => [t]),
      { sep: true },
      t.folder_artist ? { label: "Go to artist", icon: "microphone-stage", note: t.artist, onclick: () => { location.hash = artistHref(t.folder_artist); } } : null,
      t.album_dir && t.album_dir !== "Mix" ? { label: "Go to album", icon: "vinyl-record", note: t.album || t.album_dir, onclick: () => { location.hash = albumHref(t); } } : null,
    ];
  }, { title: () => current()?.title || "Now playing", doc });
}
