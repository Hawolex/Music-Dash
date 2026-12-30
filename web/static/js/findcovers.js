// "Find covers" for loose singles: looks up the album art of each track's album
// tag online (works for compilations split into Mix folders, too) and reloads
// the cover images on the page.

import { api } from "./api.js";
import { isAdmin } from "./auth.js";
import { bumpCoverVersion, h, icon, toast } from "./dom.js";

/** Re-request every cover image inside `root` (the URLs stay the same, so add a version). */
export function refreshCovers(root) {
  bumpCoverVersion();
  const v = Date.now();
  root.querySelectorAll('img[src*="/api/cover"]').forEach((img) => {
    const url = new URL(img.src, location.href);
    url.searchParams.set("v", String(v));
    img.src = url.pathname + url.search;
  });
}

/** Button that finds art for the tracks `getPaths()` returns, then refreshes covers in `root()`.
 *  Null for non-admins: saving covers writes into the music folder, which only admins may. */
export function findCoversButton(getPaths, root) {
  if (!isAdmin()) return null;
  const btn = h("button.btn.btn-ghost.btn-small", {
    type: "button",
    title: "Look up each song's album cover online (Deezer, iTunes, MusicBrainz)",
    onclick: async () => {
      const paths = getPaths();
      if (!paths.length) return;
      btn.disabled = true;
      toast("Looking up covers…");
      try {
        const r = await api.post("cover/fetch-tracks", { paths });
        const parts = [];
        if (r.found.length) parts.push(`Found ${r.found.length}: ${r.found.slice(0, 3).join(", ")}${r.found.length > 3 ? "…" : ""}`);
        if (r.missing.length) parts.push(`not found: ${r.missing.slice(0, 3).join(", ")}${r.missing.length > 3 ? "…" : ""}`);
        if (r.skipped) parts.push(`${r.skipped} already had a cover`);
        toast(parts.join("; ") || "No albums to look up (tracks without an album tag)");
        refreshCovers(root());
      } catch (err) {
        toast(err.message);
      }
      btn.disabled = false;
    },
  }, icon("image"), "Find covers");
  return btn;
}
