// Album view: large sleeve on the left, tracklist with technical detail on the right.

import { tint } from "../ambient.js";
import { api } from "../api.js";
import { isAdmin } from "../auth.js";
import { askText, confirmBox } from "../dialog.js";
import { albumItems, attachMenu } from "../contextmenu.js";
import { bumpCoverVersion, cover, coverUrl, emptyState, errorBox, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { bytes, duration, khz, num, plural } from "../format.js";
import { artistHref, playQueue } from "../player.js";
import { genreLink } from "../tiles.js";
import { isActive, route } from "../router.js";
import { formatBadge, trackTable } from "../tracktable.js";
import { albumRef, starButton } from "../favorites.js";
import { findCoversButton } from "../findcovers.js";
import { addToIpodButton } from "../ipod/button.js";
import { addToPlaylistButton } from "../playlists.js";

/** Split a multi-value genre tag ("Metal;Nu Metal / Pop") into unique, clickable chips. */
function genreTags(raw) {
  const seen = new Set();
  const genres = String(raw || "").split(/\s*[;,/|]\s*/).map((g) => g.trim()).filter((g) => {
    const k = g.toLowerCase();
    if (!g || seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  if (!genres.length) return null;
  return h("div.genre-tags", genres.map((g) => genreLink("a.genre-tag", g)));
}

/**
 * Roll an album's tracks up into the facts shown in the spec list: the distinct
 * file extensions, sample rates (ascending) and bit depths (lossless tracks
 * only), the mean bitrate (a track without one counts as 0), whether every
 * track is lossless and whether any is hi-res.
 */
function summarise(tracks) {
  const exts = [...new Set(tracks.map((t) => t.ext))];
  const rates = [...new Set(tracks.map((t) => t.sample_rate).filter(Boolean))].sort((a, b) => a - b);
  const bits = [...new Set(tracks.filter((t) => t.lossless).map((t) => t.bits_per_sample).filter(Boolean))];
  const avgBitrate = tracks.reduce((sum, t) => sum + (t.bitrate_kbps || 0), 0) / tracks.length;
  return { exts, rates, bits, avgBitrate, lossless: tracks.every((t) => t.lossless), hires: tracks.some((t) => t.hires) };
}

route("album", async (view, { args, token }) => {
  const [artist = "", dir = ""] = args;
  mount(view, h("div.album-layout", h("div.skeleton", { style: { aspectRatio: "1", borderRadius: "4px" } }), skeletonRows(10)));

  /** The page for an album that is not there (moved, renamed, or a link without a folder). */
  const notFound = () => emptyState("disc", "Album not found", "The folder may have been moved or renamed.",
    artist ? h("a.btn.btn-ghost.btn-small", { href: artistHref(artist) }, `Go to ${artist}`)
      : h("a.btn.btn-ghost.btn-small", { href: "#/artists" }, "Browse artists"));
  if (!artist || !dir) { mount(view, notFound()); return; }

  let data;
  try {
    data = await api.get("album", { artist, dir });
  } catch (err) {
    if (!isActive(token)) return;
    mount(view, err.status === 404 || err.status === 422 ? notFound() : errorBox(err, () => location.reload()));
    return;
  }
  if (!isActive(token)) return;

  const tracks = data.tracks;
  const sum = summarise(tracks);
  const source = { dir: `${artist}/${dir}` };
  const variousArtists = new Set(tracks.map((t) => t.artist)).size > 1;

  const spec = [
    ["Format", h("span.spec-badges", sum.exts.map((ext) => formatBadge({ ext, lossless: sum.lossless, hires: sum.hires })))],
    ["Sample rate", sum.rates.map(khz).join(", ") || "Unknown"],
    sum.bits.length ? ["Bit depth", sum.bits.map((b) => `${b}-bit`).join(", ")] : null,
    ["Average bitrate", `${num(sum.avgBitrate)} kbps`],
    ["Size", bytes(data.bytes)],
    ["Folder", h("span.path", `${artist}/${dir}`)],
  ].filter(Boolean);

  const aside = h("aside.album-aside",
    h("div.album-cover", cover(source, { size: 640, alt: `Cover of ${data.title}`, eager: true })),
    h("dl.spec-list", spec.map(([k, v]) => h("div", h("dt", k), h("dd", v)))),
  );

  // Group by disc when there is more than one. Untagged tracks join disc 1,
  // unless disc 1 also exists: then they are a separate release in the same
  // folder (an album next to its expanded edition) and get their own group.
  const discs = new Map();
  const untaggedOwn = tracks.some((t) => !t.disc) && tracks.some((t) => t.disc === 1);
  tracks.forEach((t) => {
    const d = t.disc || (untaggedOwn ? "Album" : 1);
    if (!discs.has(d)) discs.set(d, []);
    discs.get(d).push(t);
  });

  const columns = ["format", "quality", "size", "length"];
  const list = discs.size > 1
    ? [...discs.entries()].map(([d, list]) => h("section.disc",
        h("h3.disc-title", icon("disc"), typeof d === "number" ? `Disc ${d}` : d),
        trackTable(list, { lead: "number", columns, showArtist: variousArtists, caption: typeof d === "number" ? `Disc ${d}` : d })))
    : trackTable(tracks, { lead: "number", columns, showArtist: variousArtists, caption: data.title });

  // Right-click (long-press on touch) on the album heading: the album's own menu.
  const head = attachMenu(h("header.album-head",
      h("h1.album-title-display", data.title),
      h("p.album-by", h("a.text-link", { href: artistHref(artist) }, data.albumartist || artist)),
      h("p.album-facts", [data.year, plural(tracks.length, "track"), duration(data.seconds)].filter(Boolean).join(", ")),
      genreTags(data.genre),
      h("div.hero-actions",
        h("button.btn.btn-primary", { type: "button", onclick: () => playQueue(tracks, 0) }, icon("play", "fill"), "Play album"),
        starButton("album", albumRef(artist, dir), { label: true, name: data.title }),
        addToIpodButton(() => tracks),
        addToPlaylistButton(() => tracks, { suggest: data.title }),
        // Finding and uploading covers write into the music folder: admins only.
        isAdmin() ? h("button.btn.btn-ghost", { type: "button", title: "Search Deezer, iTunes and MusicBrainz and save cover.jpg", onclick: findCover },
          icon("image"), "Find cover") : null,
        isAdmin() ? h("button.btn.btn-ghost", { type: "button", title: "Pick a picture from this computer (or drop one on the cover)", onclick: () => picker.click() },
          icon("upload-simple"), "Upload cover") : null,
        // Singles and compilations: each song's own album cover.
        dir === "Mix" || variousArtists
          ? findCoversButton(() => tracks.map((t) => t.path), () => list) : null,
      ),
    ), () => albumItems({ artist, dir, title: data.title }, () => tracks), { title: data.title });
  const main = h("div.album-main",
    head,
    list,
  );

  // "Find cover": have the server look the sleeve up online and save it in the
  // album folder, then reload the cover shown here. The button is disabled
  // while the lookup runs; the outcome is a toast either way.
  async function findCover(ev) {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      const r = await api.post("cover/fetch", { dir: `${artist}/${dir}` });
      if (r.found) {
        toast(`Cover saved (${r.source})`);
        // A new cover version for every cover URL, plus a one-off one here for the image shown.
        bumpCoverVersion();
        aside.querySelectorAll("img").forEach((img) => { img.src = `${coverUrl(source, 640)}&v=${Date.now()}`; });
      } else {
        toast(r.error || "No cover found online for this album");
      }
    } catch (err) {
      toast(err.message);
    }
    btn.disabled = false;
  }

  // Upload a cover: the button opens a file picker; dropping a picture on the cover works too.
  const picker = h("input", { type: "file", accept: "image/*", hidden: true,
    onchange: () => { if (picker.files[0]) uploadCover(picker.files[0]); picker.value = ""; } });
  aside.append(picker);
  // Send one picture as the album folder's cover and reload the cover shown
  // here. Plain fetch rather than `api`: the request body is the file itself,
  // not JSON. A failure only shows a toast.
  async function uploadCover(file) {
    try {
      const res = await fetch(`/api/cover/upload?dir=${encodeURIComponent(`${artist}/${dir}`)}`, {
        method: "POST", body: file,
        headers: { "Content-Type": "application/octet-stream", "X-MD-Upload": "1" },
      });
      const r = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(r.detail || `Upload failed (${res.status})`);
      toast("Cover saved");
      bumpCoverVersion();
      aside.querySelectorAll("img").forEach((img) => { img.src = `${coverUrl(source, 640)}&v=${Date.now()}`; });
    } catch (err) {
      toast(err.message);
    }
  }
  const coverBox = isAdmin() ? aside.querySelector(".album-cover") : null;
  coverBox?.addEventListener("dragover", (e) => { e.preventDefault(); coverBox.classList.add("is-drop"); });
  coverBox?.addEventListener("dragleave", () => coverBox.classList.remove("is-drop"));
  coverBox?.addEventListener("drop", (e) => {
    e.preventDefault(); coverBox.classList.remove("is-drop");
    const file = [...(e.dataTransfer?.files || [])].find((f) => f.type.startsWith("image/"));
    if (file) uploadCover(file);
  });

  mount(view, h("article.album-layout", aside, main));
  addSortButtons(main.querySelector(".hero-actions"), `${artist}/${dir}`, token,
    /^(various( artists)?|va)$/i.test(artist.trim()));
  tint(view, coverUrl(source, 640));
  document.title = `${data.title} · ${artist} · Music Dash`;
});

// Every album, for admins: "Move album…" to a folder of your choice. Albums filed under
// Various Artists also get: move to the main artist, or split into Mix folders.
async function addSortButtons(slot, folder, token, isVA) {
  if (!isAdmin()) return;   // moving files is for admins; the server says no to anybody else
  let opt;
  try {
    opt = await api.get("sort/folder", { dir: folder });
  } catch {
    return;
  }
  if (!isActive(token) || !opt.can_sort || !opt.tracks) return;

  // Ask for confirmation (`what` is the question), then have the server move
  // this folder's files: mode "to" (to `target`), "album" or "split". Toasts
  // the count and, four seconds later, opens the page `goTo(result)` returns.
  async function run(mode, what, goTo, target) {
    if (!await confirmBox({ title: `${what}?`, text: "Files are moved, never overwritten.", okLabel: "Move" })) return;
    try {
      const r = await api.post("sort/folder", { dir: folder, mode, target });
      toast(`Moved ${r.moved} files${r.skipped ? `, ${r.skipped} already there` : ""}`);
      // The indexer picks the move up within a few seconds.
      setTimeout(() => { location.hash = goTo(r); }, 4000);
    } catch (err) {
      toast(err.message);
    }
  }

  // Album page link for an "Artist/Album" folder path: the first segment is
  // the artist, everything after it the album folder.
  const albumHref = (t) => {
    const [a, ...rest] = t.split("/");
    return `#/album/${encodeURIComponent(a)}/${encodeURIComponent(rest.join("/"))}`;
  };
  slot.append(h("button.btn.btn-ghost", {
    type: "button", title: "Move the whole album to another Artist/Album folder",
    onclick: async () => {
      const typed = await askText({ title: "Move the album", text: "To which folder? Write it as Artist/Album.",
        value: opt.album_target || folder, okLabel: "Continue" });
      const target = (typed || "").trim().replace(/^\/+|\/+$/g, "");
      if (!target || target === folder) return;
      if (!target.includes("/")) { toast("Write it as Artist/Album"); return; }
      run("to", `Move this album to ${target}`, () => albumHref(target), target);
    },
  }, icon("folder-simple-dashed"), "Move album…"));
  if (!isVA) return;

  if (opt.artist) {
    const [a, ...rest] = opt.album_target.split("/");
    slot.append(h("button.btn.btn-ghost", {
      type: "button", title: `Move to ${opt.album_target}`,
      onclick: () => run("album", `Move this album to ${opt.album_target}`,
        () => `#/album/${encodeURIComponent(a)}/${encodeURIComponent(rest.join("/"))}`),
    }, icon("user-focus"), `Move to ${opt.artist}`));
  }
  if (opt.split_tracks) {
    slot.append(h("button.btn.btn-ghost", {
      type: "button", title: "Each track goes to its artist's Mix folder",
      onclick: () => run("split", `Split ${opt.split_tracks} tracks into ${opt.split_artists} artists' Mix folders`,
        () => "#/artist/Various%20Artists"),
    }, icon("arrows-split"), "Split to artists"));
  }
}
