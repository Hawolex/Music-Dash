// Library stats dashboard: one hero figure (library size), supporting tiles,
// then the charts. Each chart has a table view behind its "Table" toggle.

import { api } from "../api.js";
import { barList, columns, figure, segmented } from "../charts.js";
import { artistItems, attachMenu, genreItems } from "../contextmenu.js";
import { emptyLibrary, errorBox, h, mount } from "../dom.js";
import { ago, bytes, bytesParts, duration, khz, num, plural } from "../format.js";
import { artistHref, genreHref } from "../player.js";
import { seedPlays } from "../plays.js";
import { isActive, route } from "../router.js";
import { albumTile, artistTracks, genreMix } from "../tiles.js";
import { trackTable } from "../tracktable.js";

const FORMAT_SLOTS = { mp3: 1, flac: 2, m4a: 3 };
const pct = (part, whole) => (whole ? (part / whole) * 100 : 0);
const pctText = (v) => `${v >= 10 ? Math.round(v) : v.toFixed(1)}%`;
/** A top-artist row with the artist's right-click / long-press menu (play, playlist, iPod, favourite). */
const artistRow = (li, d) => attachMenu(li, () => artistItems(d.label, () => artistTracks(d.label)), { title: d.label });
/** A genre row with the genre menu (play a random mix of it, add the mix to a playlist or the iPod). */
const genreRow = (li, d) => attachMenu(li, () => genreItems(d.label, () => genreMix(d.label)), { title: d.label });

// Chart items for the file formats, valued by `key` ("tracks" or "bytes").
// mp3, flac and m4a each have their own series colour; any other format
// shares m4a's.
function formatItems(formats, key) {
  return formats.map((f) => {
    const slot = FORMAT_SLOTS[f.format] || 3;
    return { label: f.format.toUpperCase(), value: Number(f[key]), color: `var(--series-${slot})`, ink: `var(--series-ink-${slot})` };
  });
}

// Label of a sample-rate row: the rate with its bit depth, or with "lossy"
// when the row has no bit depth.
function sampleRateLabel(r) {
  return r.bits ? `${khz(r.sample_rate)}, ${r.bits}-bit` : `${khz(r.sample_rate)}, lossy`;
}

route("stats", async (view, { token }) => {
  mount(view, h("div.stats-loading",
    h("div.skeleton", { style: { height: "160px", borderRadius: "12px" } }),
    h("div.stats-grid", Array.from({ length: 4 }, () => h("div.skeleton", { style: { height: "280px", borderRadius: "12px" } }))),
  ));

  let d;
  try {
    d = await api.get("stats");
  } catch (err) {
    if (isActive(token)) mount(view, errorBox(err, () => location.reload()));
    return;
  }
  if (!isActive(token)) return;

  const t = d.totals;
  // A library without tracks: say what to check in place of figures full of zeros.
  if (!t.tracks) {
    mount(view, h("article.stats-page", h("h1.page-title", "Library stats"), emptyLibrary()));
    return;
  }
  const size = bytesParts(t.bytes);
  const losslessTracksPct = pct(t.lossless_tracks, t.tracks);
  const losslessBytesPct = pct(t.lossless_bytes, t.bytes);

  // ---------------------------------------------------------------- hero
  const hero = h("header.stats-hero",
    h("div.hero-figure",
      h("p.hero-figure-value", h("span", size.value), h("span.unit", size.unit)),
      h("p.hero-figure-label", `of music across ${num(t.tracks)} files, last updated ${ago(t.loaded_at)}`),
    ),
    h("dl.tile-row",
      [
        [duration(t.seconds), "of playing time"],
        [num(t.artists), "artist folders"],
        [num(t.albums), "albums"],
        [num(t.singles), "loose singles"],
        [pctText(losslessTracksPct), `lossless tracks, ${pctText(losslessBytesPct)} of the space`],
        [num(t.hires_tracks), "hi-res tracks"],
      ].map(([v, l]) => h("div.tile", h("dt", v), h("dd", l))),
    ),
  );

  // ---------------------------------------------------------------- formats
  // One labelled bar of the Formats chart: the formats' shares by `key`
  // ("tracks" or "bytes"). Only the "bytes" bar gets a legend, so the two
  // stacked bars share one.
  const formatLegendless = (key, label) => h("div.segrow",
    h("span.segrow-label", label),
    segmented(formatItems(d.formats, key), { format: key === "bytes" ? bytes : num, legend: key === "bytes" }),
  );
  const formatFigure = figure({
    title: "Formats",
    note: "Share of files compared with share of disk space.",
    wide: true,
    chart: h("div.segstack", formatLegendless("tracks", "Files"), formatLegendless("bytes", "Space")),
    table: {
      columns: ["Format", "Files", "Share", "Space", "Share", "Playing time"],
      rows: d.formats.map((f) => [f.format.toUpperCase(), num(f.tracks), pctText(pct(f.tracks, t.tracks)),
        bytes(f.bytes), pctText(pct(f.bytes, t.bytes)), duration(f.seconds)]),
    },
  });

  // ---------------------------------------------------------------- bitrate
  const bitrateFigure = figure({
    title: "Bitrate",
    note: "Files per band, in kbps. Lossless files sit above 500.",
    chart: columns(d.bitrates.map((b) => ({ label: b.label, value: b.tracks })), { format: num }),
    table: { columns: ["kbps", "Files"], rows: d.bitrates.map((b) => [b.label, num(b.tracks)]) },
  });

  // ---------------------------------------------------------------- sample rate
  const rateFigure = figure({
    title: "Sample rate and bit depth",
    note: "Bit depth is shown for lossless files only.",
    chart: barList(d.sample_rates.map((r) => ({ label: sampleRateLabel(r), value: r.tracks })), { tipLabel: "files" }),
    table: { columns: ["Resolution", "Files"], rows: d.sample_rates.map((r) => [sampleRateLabel(r), num(r.tracks)]) },
  });

  // ---------------------------------------------------------------- top artists
  const topTracks = figure({
    title: "Top artists by tracks",
    chart: barList(d.top_by_tracks.map((a) => ({ label: a.name, value: a.tracks, href: artistHref(a.name) })), { tipLabel: "tracks", row: artistRow }),
    table: { columns: ["Artist", "Tracks", "Albums", "GB"], rows: d.top_by_tracks.map((a) => [a.name, num(a.tracks), num(a.albums), String(a.gb)]) },
  });
  const topSize = figure({
    title: "Top artists by disk space",
    chart: barList(d.top_by_size.map((a) => ({ label: a.name, value: Number(a.gb), href: artistHref(a.name), display: `${Number(a.gb).toFixed(1)} GB` })),
      { format: (v) => `${v.toFixed(2)}`, tipLabel: "GB", row: artistRow }),
    table: { columns: ["Artist", "GB", "Tracks", "Albums"], rows: d.top_by_size.map((a) => [a.name, String(a.gb), num(a.tracks), num(a.albums)]) },
  });

  // ---------------------------------------------------------------- decades & genres
  const decadeFigure = figure({
    title: "Release decades",
    note: "From the date tag. Files without a year are left out.",
    chart: columns(d.decades.map((x) => ({ label: `${String(x.decade).slice(2)}s`, value: x.tracks })), { format: num }),
    table: { columns: ["Decade", "Files"], rows: d.decades.map((x) => [`${x.decade}s`, num(x.tracks)]) },
  });
  const genreFigure = figure({
    title: "Genres",
    note: "The 12 most common genres. Tags with several genres count once for each.",
    chart: barList(d.genres.map((g) => ({ label: g.genre, value: g.tracks, href: genreHref(g.genre) })), { tipLabel: "files", row: genreRow }),
    table: { columns: ["Genre", "Files"], rows: d.genres.map((g) => [g.genre, num(g.tracks)]) },
  });

  // ---------------------------------------------------------------- recent
  const recent = h("section.section",
    h("h2.section-title", "Recently added"),
    h("div.crate", d.recent.map((r) => albumTile({
      artist: r.artist, dir: r.dir,
      title: r.dir === "Mix" ? r.artist : (r.album || r.dir),
      meta: r.dir === "Mix" ? `${plural(r.tracks, "single")}, ${ago(r.added)}` : `${r.artist}, ${ago(r.added)}`,
      coverSource: r.dir === "Mix" ? { track: r.first_path } : null,
    }))),
  );

  // ---------------------------------------------------------------- most played (mine)
  const mostPlayed = h("section.section.stats-most-played", { "aria-busy": "true" },
    h("h2.section-title", "Most played"),
    h("p.t-muted.stats-note", "Your songs: what you played here, in music apps and on your iPod."),
    h("div.skeleton", { style: { height: "240px", borderRadius: "12px" } }));

  mount(view, h("article.stats-page",
    h("h1.page-title", "Library stats"),
    hero,
    h("div.stats-grid", formatFigure, bitrateFigure, rateFigure, topTracks, topSize, decadeFigure, genreFigure),
    mostPlayed,
    recent,
  ));
  fillMostPlayed(mostPlayed, token);
});

const MOST_PLAYED = 25;

/** Put my most played songs into the section (after the rest of the page is up). */
async function fillMostPlayed(section, token) {
  let rows;
  try {
    rows = await api.get("plays/top", { n: MOST_PLAYED });
  } catch {
    rows = null;
  }
  if (!isActive(token)) return;
  section.removeAttribute("aria-busy");
  section.querySelector(".skeleton")?.remove();
  if (!rows) {
    section.append(h("p.t-muted", "Could not load your plays."));
    return;
  }
  if (!rows.length) {
    section.append(h("p.t-muted", "Nothing played yet. Songs count once half of them has been heard."));
    return;
  }
  seedPlays(rows);
  section.append(trackTable(rows, { columns: ["album", "format", "length"], caption: "Most played" }));
}
