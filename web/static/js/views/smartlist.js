// Smart playlists in the web app: the rule box (make a smart list, or change
// the rules of one) with a live count of what matches, and a one-line summary
// of the rules for the list pages. The server fills the list from its rules
// (web/app/smartrules.py); here only the rules are chosen.

import { api } from "../api.js";
import { customBox } from "../dialog.js";
import { debounce, h, icon, mount } from "../dom.js";
import { duration, num, plural } from "../format.js";
import { changed } from "../playlists.js";

/** True for a smart playlist (one that fills itself from rules). */
export const isSmart = (p) => !!p?.rules;

const SORTS = [["random", "Random"], ["most_played", "Most played"], ["last_played", "Played lately"],
  ["added", "Newest in the library"], ["year", "Newest year first"], ["rating", "Best rated"], ["artist", "By artist"]];
const DAYS = [["7", "week"], ["30", "month"], ["90", "3 months"], ["365", "year"]];
const DEFAULTS = { genres: [], artists: [], year_from: null, year_to: null, min_rating: null, starred: false,
  added_days: null, played: "any", played_days: 30, lossless: false, kind: "all", sort: "random", limit: 100 };

/** "the last month" for a number of days (one of DAYS, else "the last N days"). */
function lastDays(n) {
  const named = DAYS.find(([d]) => Number(d) === n);
  return named ? `the last ${named[1]}` : `the last ${plural(n, "day")}`;
}

/** The rules in a few words, for the list pages: "Pop, Rock · 4 stars and up · 100 songs, random". */
export function rulesLine(r) {
  if (!r) return "";
  const parts = [];
  if (r.genres?.length) parts.push(r.genres.join(", "));
  if (r.artists?.length) parts.push(r.artists.join(", "));
  if (r.year_from && r.year_to) parts.push(`${r.year_from}–${r.year_to}`);
  else if (r.year_from) parts.push(`from ${r.year_from}`);
  else if (r.year_to) parts.push(`up to ${r.year_to}`);
  if (r.starred) parts.push("favourites");
  if (r.min_rating) parts.push(r.min_rating === 5 ? "5 stars" : `${r.min_rating} stars and up`);
  if (r.added_days) parts.push(`added in ${lastDays(r.added_days)}`);
  if (r.played === "played") parts.push(`played in ${lastDays(r.played_days)}`);
  else if (r.played === "not_played") parts.push(`not played in ${lastDays(r.played_days)}`);
  else if (r.played === "never") parts.push("never played");
  if (r.lossless) parts.push("lossless");
  if (r.kind === "album") parts.push("albums only");
  else if (r.kind === "mix") parts.push("mixes only");
  const sort = (SORTS.find(([k]) => k === r.sort) || SORTS[0])[1].toLowerCase();
  return [parts.length ? parts.join(" · ") : "All songs", `${plural(r.limit, "song")}, ${sort}`].join(" · ");
}

/** A <select> with these [value, label] pairs and `value` chosen. */
function select(label, pairs, value) {
  return h("select.select", { "aria-label": label },
    pairs.map(([v, text]) => h("option", { value: v, selected: String(value ?? "") === v || null }, text)));
}

/**
 * The rule box. With a playlist `p` (a smart one of mine) it changes its rules;
 * without, it makes a new smart list. A line under the rules says how many
 * songs match, updated as the rules change. Resolves with the saved playlist,
 * or null when cancelled.
 */
export function smartBox(p = null) {
  const r = { ...DEFAULTS, ...(p?.rules || {}) };
  return customBox({
    title: p ? `Rules of "${p.name}"` : "New smart playlist",
    text: p ? "" : "Pick what goes in. The list fills itself, and keeps up as you play, rate and add music.",
    wide: true,
    build: (close) => {
      const note = h("p.dialog-note", { role: "status" });
      const name = p ? null : h("input.input.dialog-input", { type: "text", maxlength: 200, placeholder: "Name, like Friday mix", "aria-label": "Name" });

      // Genres: the common ones as chips to tick, the rest typed with commas.
      const genreIn = h("input.input", { type: "text", list: "smart-genre-options", autocomplete: "off",
        placeholder: "Any genre, or several with commas", "aria-label": "Genres", value: r.genres.join(", ") });
      const genreList = h("datalist", { id: "smart-genre-options" });
      const chips = h("div.smart-chips", { "aria-label": "Common genres" });
      const typedGenres = () => genreIn.value.split(",").map((g) => g.trim()).filter(Boolean);
      // Show as pressed the chips whose genre is in the field.
      const paintChips = () => {
        const now = new Set(typedGenres().map((g) => g.toLowerCase()));
        chips.querySelectorAll(".chip").forEach((b) => b.setAttribute("aria-pressed", String(now.has(b.textContent.toLowerCase()))));
      };
      api.get("facets").then((f) => {
        mount(genreList, (f.genres || []).map((g) => h("option", { value: g.genre }, `${g.genre} (${num(g.tracks)})`)));
        mount(chips, (f.genres || []).slice(0, 12).map((g) => h("button.chip", { type: "button", onclick: () => {
          const list = typedGenres();
          const at = list.findIndex((x) => x.toLowerCase() === g.genre.toLowerCase());
          if (at >= 0) list.splice(at, 1); else list.push(g.genre);
          genreIn.value = list.join(", ");
          paintChips();
          preview();
        } }, g.genre)));
        paintChips();
      }).catch(() => { /* chips are a help only */ });

      // Artist: one, picked from suggestions that follow the typing.
      const artistIn = h("input.input", { type: "text", list: "smart-artist-options", autocomplete: "off",
        placeholder: "Any artist", "aria-label": "Artist", value: r.artists[0] || "" });
      const artistList = h("datalist", { id: "smart-artist-options" });
      const suggest = debounce(async () => {
        try {
          const a = await api.get("artists", { q: artistIn.value.trim(), size: 20 }, "smart-artists");
          mount(artistList, a.items.map((x) => h("option", { value: x.name }, plural(x.tracks, "song"))));
        } catch { /* suggestions only */ }
      }, 200);
      artistIn.addEventListener("input", suggest);

      const yearFrom = h("input.input", { type: "number", min: "0", max: "3000", placeholder: "From year", "aria-label": "From year", value: r.year_from ?? "" });
      const yearTo = h("input.input", { type: "number", min: "0", max: "3000", placeholder: "To year", "aria-label": "To year", value: r.year_to ?? "" });
      const rating = select("Rating", [["", "Any rating"], ["3", "3 stars and up"], ["4", "4 stars and up"], ["5", "5 stars"]], r.min_rating);
      const added = select("Added", [["", "Added any time"], ...DAYS.map(([d, w]) => [d, `Added in the last ${w}`])], r.added_days);
      const played = select("Played", [["any", "Played or not"], ["played", "Played in the last…"], ["not_played", "Not played in the last…"], ["never", "Never played"]], r.played);
      const playedDays = select("How long", DAYS.map(([d, w]) => [d, w]), r.played_days);
      const kind = select("Albums or mixes", [["all", "Albums and mixes"], ["album", "Albums only"], ["mix", "Mixes only"]], r.kind);
      const sort = select("Order", SORTS, r.sort);
      const limit = h("input.input", { type: "number", min: "1", max: "1000", "aria-label": "How many songs", value: r.limit });
      const starred = h("input", { type: "checkbox", checked: r.starred || null });
      const lossless = h("input", { type: "checkbox", checked: r.lossless || null });

      const count = h("p.smart-count", { "aria-live": "polite" }, "\u00a0");
      const sample = h("ul.smart-sample");
      const save = h("button.btn.btn-primary", { type: "button" }, icon("check"), p ? "Save rules" : "Make list");

      // The rules as the form says them now, in the shape the server takes.
      const rules = () => {
        const int = (el) => (el.value.trim() === "" ? null : Math.round(Number(el.value)));
        return {
          genres: typedGenres().slice(0, 20), artists: artistIn.value.trim() ? [artistIn.value.trim()] : [],
          year_from: int(yearFrom), year_to: int(yearTo), min_rating: int(rating), starred: starred.checked,
          added_days: int(added), played: played.value, played_days: Number(playedDays.value) || 30,
          lossless: lossless.checked, kind: kind.value, sort: sort.value,
          limit: Math.max(1, Math.min(1000, int(limit) || 100)),
        };
      };
      // Ask the server what the rules give and show it under them.
      const preview = debounce(async () => {
        try {
          const v = await api.post("playlists/smart/preview", { rules: rules() }, "smart-preview");
          note.textContent = "";
          count.textContent = !v.matches ? "No songs match these rules yet."
            : `${plural(v.matches, "song")} match. The list holds ${v.songs < v.matches ? `${num(v.songs)} of them` : "them all"}${v.seconds ? `, ${duration(v.seconds)}` : ""}.`;
          mount(sample, v.sample.map((s) => h("li.ellipsis", `${s.artist} – ${s.title}`)));
          save.disabled = false;
        } catch (err) {
          if (err.name === "AbortError") return;   // a newer preview took over
          note.textContent = err.message;
          save.disabled = true;
        }
      }, 250);

      save.onclick = async () => {
        const n = name?.value.trim();
        if (name && !n) { name.focus(); note.textContent = "Give the playlist a name."; return; }
        save.disabled = true;
        try {
          const saved = p ? await api.put(`playlists/${p.id}/rules`, { rules: rules() })
            : await api.post("playlists/smart", { name: n, rules: rules() });
          changed();
          close(saved);
        } catch (err) {
          note.textContent = err.message;
          save.disabled = false;
        }
      };

      const field = (label, ...els) => h("label.field", h("span", label), ...els);
      const howLong = field("How long", playedDays);
      // "How long" only means something with "played / not played in the last…".
      const paintPlayed = () => { howLong.hidden = !["played", "not_played"].includes(played.value); };
      paintPlayed();
      const body = h("div.dialog-stack.smart-form",
        name ? field("Name", name) : null,
        h("div.field", h("span", "Genres"), chips, genreIn, genreList),
        field("Artist", artistIn, artistList),
        h("div.field-pair", field("From year", yearFrom), field("To year", yearTo)),
        h("div.field-pair", field("Rating", rating), field("Added", added)),
        h("div.field-pair", field("Played", played), howLong),
        h("div.field-pair", field("Albums or mixes", kind), h("div.smart-ticks",
          h("label.smart-tick", starred, "Favourites only"), h("label.smart-tick", lossless, "Lossless only"))),
        h("div.field-pair", field("Order", sort), field("Songs at most", limit)),
        h("div.smart-result", count, sample),
        note);
      body.addEventListener("input", (ev) => { if (ev.target === genreIn) paintChips(); paintPlayed(); preview(); });
      body.addEventListener("change", () => { paintPlayed(); preview(); });
      preview();
      setTimeout(() => (name || genreIn).focus(), 0);
      return { body, actions: [save] };
    },
  });
}
