// The active iPod: the one of several that "Add to iPod" sends songs to
// without asking, and that the iPod page shows the queue and the playlists for
// while no iPod is plugged in. It is chosen on the iPod page ("Your iPods"),
// and an iPod that is connected and read becomes the active one (session.js),
// so plugging one in takes over. Remembered per browser by its GUID.

const KEY = "md.ipod.target";

/** The GUID of the active iPod, or null when none is chosen. */
export const chosen = () => localStorage.getItem(KEY) || null;

/** Make the iPod with this GUID the active one (null: none), and tell the
 *  pages that show it ("md:ipod-active" on window, detail { guid }). */
export function choose(guid) {
  const next = guid || null;
  if (next === chosen()) return;
  if (next) localStorage.setItem(KEY, next); else localStorage.removeItem(KEY);
  window.dispatchEvent(new CustomEvent("md:ipod-active", { detail: { guid: next } }));
}

/** The active iPod among `list` (the iPods this server knows for me): the
 *  chosen one when it is still known, else null. */
export const activeOf = (list) => list.find((d) => d.guid === chosen()) || null;
