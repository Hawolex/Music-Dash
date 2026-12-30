// "#/profile": who you are, the iPods registered to you (rename inline, or
// right-click for rename, copy GUID and forget; in the Future theme also the
// drawing of each iPod's model and buttons for rename, model and forget), your
// playlists (right-click for the same menu as on the playlists page) and favourites at a glance, the password form and — for admins —
// the user list. The password form and the admin table live in their own
// modules (profile-security.js, profile-users.js).

import { api } from "../api.js";
import { avatar } from "../avatar.js";
import { currentUser, ssoName } from "../auth.js";
import { attachMenu } from "../contextmenu.js";
import { confirmBox } from "../dialog.js";
import { emptyState, h, icon, mount, skeletonRows, toast } from "../dom.js";
import { ago, driveBytes, duration, num, plural } from "../format.js";
import * as devices from "../ipod/devices.js";
import { chooseModel } from "../ipod/modelpicker.js";
import { askSize } from "../ipod/space.js";
import { loadPlaylists, onPlaylistsChange } from "../playlists.js";
import { href, isActive, onCleanup, refresh, route } from "../router.js";
import { rowMenu } from "./playlists.js";
import { securitySection } from "./profile-security.js";
import { appsSection } from "./profile-apps.js";
import { usersSection } from "./profile-users.js";
import { isShared } from "./playlistshare.js";
import { serverSection, tourSection } from "./profile-server.js";

const longDate = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric" });
const onDate = (iso) => (iso ? longDate.format(new Date(iso)) : null);

route("profile", async (view, { token }) => {
  const me = currentUser();
  if (!me) return;   // the gate shows the login screen

  const body = h("div.profile-body", skeletonRows(4));
  mount(view, h("section.profile-page",
    h("header.page-head",
      h("h1.page-title", "Your profile"),
      h("p.page-sub", "Your iPods, playlists and favourites, and the account you use to get in.")),
    body));

  const [devs, pls, favs, podcasts] = await Promise.all([
    devices.known({ fresh: true }).then((r) => r.devices || []).catch(() => []),
    loadPlaylists().catch(() => []),
    api.get("favorites/keys").catch(() => ({ tracks: [], albums: [], artists: [] })),
    api.get("podcasts").then((r) => (r.podcasts || []).length).catch(() => 0),
  ]);
  if (!isActive(token)) return;

  const mine = devs.filter((d) => d.user_id === me.id);
  const others = devs.filter((d) => d.user_id !== me.id);
  const favCount = (favs.tracks || []).length + (favs.albums || []).length + (favs.artists || []).length;

  // The hero (it counts the playlists) and the playlist panel are painted
  // again when a playlist changes: its right-click menu renames, copies,
  // deletes and switches iPod sync right here.
  const counts = (lists) => ({ playlists: lists.length, favourites: favCount, ipods: mine.length, podcasts });
  let heroEl = hero(me, counts(pls));
  let listsEl = playlistsSection(pls, devs);
  onCleanup(onPlaylistsChange(async () => {
    const fresh = await loadPlaylists().catch(() => null);
    if (!fresh || !isActive(token)) return;
    const [newHero, newLists] = [hero(me, counts(fresh)), playlistsSection(fresh, devs)];
    heroEl.replaceWith(newHero);
    listsEl.replaceWith(newLists);
    [heroEl, listsEl] = [newHero, newLists];
  }));

  mount(body,
    heroEl,
    ipodsSection(mine, others),
    listsEl,
    h("div.ipod-columns", favouritesSection(favs), securitySection(me)),
    appsSection(me),
    me.is_admin ? usersSection(me) : null,
    me.is_admin ? serverSection() : null,
    tourSection(),
  );
});

// ---------------------------------------------------------------- hero

/** Top panel: avatar, name, role and sign-in badges, the "member since / last
 *  login / email" line, and four stat tiles (`counts`: playlists, favourites,
 *  ipods, podcasts) that link to their pages. */
function hero(me, counts) {
  // One stat tile: label, number and a sub line; the whole tile links to `to`.
  const stat =(label, value, sub, to) => h("a.ipod-stat.profile-stat", { href: to },
    h("span.ipod-stat-label", label),
    h("span.ipod-stat-value.num", num(value)),
    h("span.ipod-stat-sub", sub));
  const since = onDate(me.created_at);
  const meta = [
    since ? `Member since ${since}` : null,
    me.last_login ? `Last login ${ago(me.last_login)}` : "First login",
    me.email || null,
  ].filter(Boolean);

  return h("section.ipod-panel.profile-hero",
    h("div.profile-hero-row",
      avatar(me.name, "lg"),
      h("div.profile-hero-text",
        h("div.profile-hero-title",
          h("h2.ipod-hero-name", me.name),
          h(`span.role-badge${me.is_admin ? ".is-admin" : ""}`, icon(me.is_admin ? "shield-check" : "user"), me.is_admin ? "Admin" : "Member"),
          me.sso ? h("span.role-badge.is-sso", icon("key"), `Signed in with ${ssoName()}`) : null),
        h("p.profile-meta", meta.join(" · ")))),
    h("div.ipod-stats",
      stat("Playlists", counts.playlists, "yours", "#/playlists"),
      stat("Favourites", counts.favourites, "tracks, albums and artists", "#/favorites"),
      stat("iPods", counts.ipods, "registered to you", "#/ipod"),
      stat("Podcasts", counts.podcasts, "you follow", "#/podcasts")));
}

// ---------------------------------------------------------------- iPods

/** Menu "Copy GUID": put an iPod's FireWire GUID on the clipboard. */
const copyGuid = (d) => ({ label: "Copy GUID", icon: "copy", note: d.guid,
  onclick: () => navigator.clipboard.writeText(d.guid).then(() => toast("GUID copied")) });

/** Menu "Forget this iPod": ask, drop the iPod from the server's list (its
 *  queue goes with it) and paint the profile again. */
async function forgetDevice(d) {
  if (!await confirmBox({ title: `Forget ${d.name}?`, text: "Songs queued for it are dropped, and it is registered again the next time it is connected.",
    okLabel: "Forget", danger: true })) return;
  try {
    await devices.forget(d.guid);
    toast(`${d.name} forgotten`);
    refresh();
  } catch (err) {
    toast(err.message);
  }
}

/** The drawing of an iPod's model for its row, no larger than 60 x 76; null
 *  when the model has no drawing (or is not known). */
function deviceArt(d) {
  const src = devices.imageUrl(d);
  if (!src) return null;
  const scale = Math.min(1.5, 60 / d.image.width, 76 / d.image.height);
  return h("span.profile-device-art", h("img", { src, alt: "", decoding: "async",
    width: Math.round(d.image.width * scale), height: Math.round(d.image.height * scale) }));
}

/** One of my iPods: name (pencil renames it in place), GUID, drive, tracks,
 *  last seen; right-click (long-press on touch) for rename, model, copy GUID
 *  and forget. In the Future theme the row also has the drawing of the model,
 *  the model in words, and Rename, the model and Forget as buttons. */
function deviceRow(d) {
  const nameEl = h("span.profile-row-title", d.name);
  const model = devices.modelText(d);
  const modelLabel = !model.title ? "Set model" : !d.order_number ? "Choose colour" : "Change model";
  const art = deviceArt(d);

  /** Open the model picker for this iPod (modelpicker.js) and paint the profile again. */
  async function setModel() {
    try {
      const saved = await chooseModel(d);
      if (saved) toast(`${d.name}: ${[devices.modelText(saved).title, ...devices.modelText(saved).facts].join(", ")}`);
    } catch (err) {
      toast(err.message);
    }
    refresh();
  }
  /** Ask for this iPod's size (space.js), save it and paint the profile again. */
  async function editSize() {
    try {
      if (await askSize(d)) refresh();
    } catch (err) {
      toast(err.message);
    }
  }
  // The grey line under the name: drive, set size, track count and when the iPod was
  // last seen, as far as they are known.
  const facts = () => [
    d.drive ? `Drive ${d.drive}` : null,
    d.size_bytes ? `${driveBytes(d.size_bytes)} usable` : null,
    d.tracks != null ? plural(d.tracks, "track") : null,
    d.last_seen ? `last seen ${ago(d.last_seen)}` : null,
  ].filter(Boolean).join(" · ");

  // The pencil: swap the name for a text field. Enter or leaving the field
  // saves, Escape cancels.
  function edit() {
    const input = h("input.input.profile-rename", { type: "text", value: d.name, "aria-label": "iPod name", maxlength: "60" });
    let done = false;
    // Put the name back in place of the field and, when `save` is set and the
    // name is new and not empty, rename the iPod on the server. Acts only the
    // first time it is called (Enter, Escape or blur, whichever comes first).
    const finish = async (save) => {
      if (done) return;
      done = true;
      const name = input.value.trim();
      input.replaceWith(nameEl);
      if (!save || !name || name === d.name) return;
      try {
        await devices.rename(d.guid, name);
        d.name = name;
        nameEl.textContent = name;
        toast(`Renamed to ${name}`);
      } catch (err) {
        toast(err.message);
      }
    };
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
      else if (ev.key === "Escape") finish(false);
    });
    input.addEventListener("blur", () => finish(true));
    nameEl.replaceWith(input);
    input.focus();
    input.select();
  }

  const li = h(`li.profile-device`,
    h(`div.profile-device-main${art ? ".has-art" : ""}`,
      art,
      h("div.profile-device-name",
        icon("device-mobile-speaker"),
        nameEl,
        h("button.icon-btn.profile-pencil", { type: "button", title: "Rename this iPod", "aria-label": `Rename ${d.name}`, onclick: edit }, icon("pencil-simple"))),
      h("span.profile-device-model", model.title ? [model.title, ...model.facts].join(", ") : "Model not identified"),
      h("span.profile-guid", { title: "FireWire GUID" }, d.guid),
      h("span.ipod-muted", facts())),
    h("a.btn.btn-ghost.btn-small", { href: "#/ipod" }, "Open iPod page", icon("arrow-right")),
    h("div.profile-device-tools",
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: edit }, icon("pencil-simple"), "Rename"),
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: setModel }, icon("device-mobile-speaker"), modelLabel),
      h("button.btn.btn-ghost.btn-small", { type: "button", onclick: editSize }, icon("hard-drives"), "Set size"),
      h("button.btn.btn-ghost.btn-small.profile-forget", { type: "button", onclick: () => forgetDevice(d),
        title: "Remove this iPod from your list, with the songs queued for it. It is registered again when it is connected." }, icon("trash"), "Forget")));
  return attachMenu(li, () => [
    { label: "Rename…", icon: "pencil-simple", onclick: edit },
    { label: `${modelLabel}…`, icon: "device-mobile-speaker", onclick: setModel },
    { label: "Set size…", icon: "hard-drives", onclick: editSize },
    { label: "Open iPod page", icon: "device-mobile-speaker", onclick: () => { location.hash = "#/ipod"; } },
    navigator.clipboard ? copyGuid(d) : null,
    { sep: true },
    { label: "Forget this iPod", icon: "trash", note: "it is registered again when connected", onclick: () => forgetDevice(d) },
  ], { title: d.name });
}

/** "Your iPods" panel: my iPods as rows (or an empty state that points to the
 *  iPod page), with the other iPods in the server's list folded away under
 *  "Other people's iPods". */
function ipodsSection(mine, others) {
  const list = mine.length
    ? h("ul.profile-devices", mine.map(deviceRow))
    : emptyState("device-mobile-speaker", "No iPod registered to you yet",
      "Connect an iPod on the iPod page; once it is registered to you it shows up here.",
      h("a.btn.btn-ghost.btn-small", { href: "#/ipod" }, icon("device-mobile-speaker"), "Open iPod page"));

  const foreign = others.length ? h("details.fold",
    h("summary", icon("caret-right"), "Other people's iPods", h("span.count", num(others.length))),
    h("ul.profile-list", others.map((d) => attachMenu(h("li.profile-row",
      icon("device-mobile-speaker"),
      h("span.profile-row-main",
        h("span.profile-row-title.ellipsis", d.name),
        h("span.profile-guid", d.guid)),
      h("span.ipod-muted", d.user ? `owned by ${d.user}` : "nobody's yet"),
      d.tracks != null ? h("span.ipod-muted.num", plural(d.tracks, "track")) : null),
    () => [
      { label: "Open iPod page", icon: "device-mobile-speaker", onclick: () => { location.hash = "#/ipod"; } },
      navigator.clipboard ? copyGuid(d) : null,
    ], { title: d.name })))) : null;

  return h("section.ipod-panel",
    h("h2.section-title", icon("device-mobile-speaker"), "Your iPods", h("span.count", num(mine.length))),
    list, foreign);
}

// ---------------------------------------------------------------- playlists

/** "Your playlists" panel: every playlist as a link (right-click for the
 *  playlist menu) with its song count and length (and who shared it, for a
 *  list that is not mine), tagged when it syncs to the iPod. `devs` (the known iPods) gives
 *  the names for that tag. */
function playlistsSection(pls, devs) {
  const facts = (p) => [plural(p.tracks, "song"), p.seconds ? duration(p.seconds) : null, p.mine ? null : `by ${p.owner}`].filter(Boolean).join(" · ");
  // The tag of a playlist with iPod sync on: the names of the iPods it is
  // limited to, or just "iPod" when it goes to every iPod. Null when sync is off.
  const ipodTag = (p) => {
    if (!p.ipod) return null;
    const names = (p.devices || []).map((g) => devices.nameOf(g, devs));
    return h("span.pod-tag.is-ipod", { title: names.length ? `Synced to ${names.join(", ")}` : "Synced to every iPod" },
      icon("device-mobile-speaker"), names.length ? names.join(", ") : "iPod");
  };
  const rows = pls.map((p) => attachMenu(h("li", h("a.profile-row", { href: href("playlist", [String(p.id)]) },
    icon(isShared(p) ? "users-three" : "playlist"),
    h("span.profile-row-main",
      h("span.profile-row-title.ellipsis", p.name),
      h("span.ipod-muted", facts(p))),
    ipodTag(p),
    icon("caret-right"))), () => rowMenu(p), { title: p.name }));

  return h("section.ipod-panel",
    h("div.section-head",
      h("h2.section-title", icon("playlist"), "Your playlists", h("span.count", num(pls.length))),
      pls.length ? h("a.btn.btn-ghost.btn-small", { href: "#/playlists" }, "All playlists") : null),
    pls.length ? h("ul.profile-list", rows)
      : emptyState("playlist", "No playlists yet", "Start one from any album or artist page, or on the playlists page.",
        h("a.btn.btn-ghost.btn-small", { href: "#/playlists" }, icon("playlist"), "Open playlists")));
}

// ---------------------------------------------------------------- favourites

/** "Favourites" panel: how many tracks, albums and artists are starred, with a
 *  link to the favourites page. */
function favouritesSection(favs) {
  const mini = (label, n) => h("div.ipod-stat", h("span.ipod-stat-label", label), h("span.ipod-stat-value.num", num(n)));
  return h("section.ipod-panel",
    h("div.section-head",
      h("h2.section-title", icon("star"), "Favourites"),
      h("a.btn.btn-ghost.btn-small", { href: "#/favorites" }, "Open favourites")),
    h("div.ipod-stats.profile-favs",
      mini("Tracks", (favs.tracks || []).length),
      mini("Albums", (favs.albums || []).length),
      mini("Artists", (favs.artists || []).length)));
}
