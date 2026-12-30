// Podcasts: search the iTunes directory (or paste a feed URL) and subscribe;
// per podcast choose how many unplayed episodes to keep ready, in which
// direction (newest first, or forward from a chosen episode) and whether they
// go onto the iPod automatically. With several iPods of my own, each podcast
// also has a line per iPod: whether it goes to that iPod, and how many
// episodes that iPod carries. The detail page lists the episodes with their
// state (next up, downloaded, on the iPod, played) and plays them: the player
// goes on in the podcast's listening order, and the page follows the player
// while it plays (position, "Played", what is next up).
//
// Downloads and feed refreshes run on the server (podcasts.py); the iPod part
// runs in the iPod sync (ipod/sync.js + podcastipod.py).

import { api, isAbort } from "../api.js";
import { currentUser } from "../auth.js";
import { attachMenu } from "../contextmenu.js";
import { confirmBox } from "../dialog.js";
import { emptyState, errorBox, h, icon, longestFitting, mount, skeletonRows, toast } from "../dom.js";
import { ago, bytes, clock, num, plural } from "../format.js";
import { enqueue, playNext, playOrToggle } from "../player.js";
import { isActive, onCleanup, route } from "../router.js";
import * as device from "../ipod/device.js";
import * as devices from "../ipod/devices.js";
import { readTracks } from "../ipod/sync.js";

const KEEP_CHOICES = [1, 2, 3, 5, 10, 20, 50];

/** Square artwork; an icon stands in when there is none. */
function art(src, size = 160) {
  const box = h("div.cover.pod-art", h("span.pod-art-blank", icon("microphone")));
  const img = h("img", { src, alt: "", loading: "lazy", decoding: "async", width: size, height: size });
  img.addEventListener("load", () => { img.classList.add("is-loaded"); box.classList.add("has-art"); }, { once: true });
  img.addEventListener("error", () => img.remove(), { once: true });
  box.append(img);
  return box;
}

/** The podcast's artwork, resized by the server to `size` (feeds ship pictures of several MB). */
const coverOf = (id, size = 640) => `/api/podcasts/${id}/cover?size=${size}`;

/** Save changed settings (`body`) of podcast `p` and pass the server's answer
 *  to `onSaved`. A failure is toasted and `onSaved` is not called. */
async function patch(p, body, onSaved) {
  try {
    onSaved(await api.patch(`podcasts/${p.id}`, body));
  } catch (err) {
    toast(err.message);
  }
}

/** My own iPods as this server knows them; none when the list cannot be
 *  fetched (the per-iPod lines are then left out). */
async function myIpods() {
  const me = currentUser();
  const { devices: all } = await devices.known().catch(() => ({ devices: [] }));
  return all.filter((d) => d.user_id === me?.id);
}

/**
 * One iPod's line under a podcast's settings: a tick for "this podcast goes
 * to this iPod" and how many episodes the iPod carries ("As above" follows
 * the podcast's own number). Saved at once (POST podcasts/{id}/devices/{guid});
 * `onSaved()` after a change, and a failure is toasted and the line put back.
 */
function ipodRule(p, d, onSaved) {
  const rule = (p.devices || []).find((r) => r.guid === d.guid) || { enabled: true, keep: null };
  const on = h("input", { type: "checkbox", "aria-label": `${p.title} goes to ${d.name}` });
  on.checked = rule.enabled;
  const keep = h("select.select.select-small", { "aria-label": `Episodes of ${p.title} on ${d.name}` },
    h("option", { value: "", selected: !rule.keep || null }, `As above (${p.keep})`),
    [...new Set([...KEEP_CHOICES, ...(rule.keep ? [rule.keep] : [])])].sort((a, b) => a - b).map((n) =>
      h("option", { value: n, selected: n === rule.keep || null }, `Next ${plural(n, "episode")}`)));
  keep.disabled = !rule.enabled;
  // Send the line as it stands now; on a failure it goes back to what was saved.
  const save = async () => {
    try {
      await api.post(`podcasts/${p.id}/devices/${d.guid}`, { enabled: on.checked, keep: keep.value ? Number(keep.value) : null });
      onSaved();
    } catch (err) {
      toast(err.message);
      on.checked = rule.enabled;
      keep.value = rule.keep || "";
    }
  };
  on.addEventListener("change", save);
  keep.addEventListener("change", save);
  return h("li.pod-ipod", h("label.pod-ipod-name", on, icon("device-mobile-speaker"), h("span.ellipsis", d.name)), keep);
}

/** A labelled on/off switch (same look as the iPod page's). */
function toggle(label, checked, onChange, title) {
  const input = h("input.switch-input", { type: "checkbox", "aria-label": label });
  input.checked = !!checked;
  input.addEventListener("change", () => onChange(input.checked));
  return h("label.switch", { title: title || null }, input, h("span.switch-track", { "aria-hidden": "true" }), h("span.switch-label", label));
}

/**
 * The podcast's settings: how many unplayed episodes to keep ready, in which
 * direction, and auto-sync. With auto-sync on and several iPods of my own
 * (`ipods`), a line per iPod follows (ipodRule). `onSaved(row)` after a change.
 */
function settings(p, onSaved, ipods = []) {
  const keep = h("select.select.select-small", { "aria-label": `Episodes to keep ready of ${p.title}` },
    [...new Set([...KEEP_CHOICES, p.keep])].sort((a, b) => a - b).map((n) =>
      h("option", { value: n, selected: n === p.keep || null }, `Next ${plural(n, "episode")}`)));
  keep.addEventListener("change", () => patch(p, { keep: Number(keep.value) }, onSaved));
  const dir = h("select.select.select-small", { "aria-label": `Listening order of ${p.title}` },
    h("option", { value: "newest", selected: p.direction !== "forward" || null }, "Newest first, then older"),
    h("option", { value: "forward", selected: p.direction === "forward" || null },
      p.start_title ? `Forward from “${p.start_title}”, then newer` : "Forward from the first episode, then newer"));
  dir.addEventListener("change", () => patch(p, { direction: dir.value }, onSaved));
  return h("div.pod-settings",
    h("span.pod-setting", icon("list-numbers"), keep),
    h("span.pod-setting", icon(p.direction === "forward" ? "arrow-fat-line-right" : "clock-counter-clockwise"), dir),
    toggle("Auto-sync to iPod", p.auto_sync, (on) => patch(p, { auto_sync: on }, onSaved),
      "Put the next episodes on the iPod at each sync and take finished ones off"),
    p.auto_sync && ipods.length > 1
      ? h("ul.pod-ipods", { "aria-label": `Which iPods ${p.title} goes to` }, ipods.map((d) => ipodRule(p, d, onSaved)))
      : null,
  );
}

/** "Check the feed now": have the server read the podcast's feed again, toast
 *  how many new episodes it found and call `done` when that worked. `btn` is
 *  disabled while it runs. */
async function refresh(p, btn, done) {
  btn.disabled = true;
  try {
    const r = await api.post(`podcasts/${p.id}/refresh`, {});
    toast(r.new ? `${plural(r.new, "new episode")} in ${p.title}` : `No new episodes in ${p.title}`);
    done();
  } catch (err) {
    toast(err.message);
  }
  btn.disabled = false;
}

/** After a confirm, delete the subscription on the server and call `done`.
 *  A failure is toasted and `done` is not called. */
async function unsubscribe(p, done) {
  if (!await confirmBox({ title: `Unsubscribe from ${p.title}?`,
    text: "It leaves your list, with where you were in each episode. Others who follow it keep it. "
      + "Episodes already on your iPod stay there.",
    okLabel: "Unsubscribe", danger: true })) return;
  try {
    await api.del(`podcasts/${p.id}`);
    toast(`Unsubscribed from ${p.title}`);
    done();
  } catch (err) {
    toast(err.message);
  }
}

/** "n episodes · 3 downloaded (120 MB) · 2 on iPod" as chips. */
function chips(p) {
  return h("div.pod-chips",
    h("span.pod-chip", icon("list-bullets"), plural(p.episodes, "episode")),
    h("span.pod-chip", icon("download-simple"), `${num(p.downloaded)} downloaded`, p.bytes ? h("span.pod-chip-sub", bytes(p.bytes)) : null),
    p.on_ipod ? h("span.pod-chip.is-ipod", icon("device-mobile-speaker"), `${num(p.on_ipod)} on iPod`) : null,
    p.unplayed ? h("span.pod-chip.is-next", icon("play-circle"), `${num(p.unplayed)} next up`) : null,
    p.latest ? h("span.pod-chip", icon("calendar-blank"), `latest ${ago(p.latest)}`) : null,
  );
}

// ------------------------------------------------------------------ list page

/**
 * "#/podcasts": the search form (words search the directory and list what was
 * found; a pasted http(s) URL subscribes to that feed at once), "Import from
 * iPod", and the subscriptions with their settings.
 */
function listPage(view, token) {
  const input = h("input.input.pod-search-input", {
    type: "search", placeholder: "Podcast name or feed URL", "aria-label": "Search podcasts or feed URL",
  });
  const form = h("form.pod-search", h("div.filter-wrap", icon("magnifying-glass"), input),
    h("button.btn.btn-primary", { type: "submit" }, "Search"));
  const results = h("div.pod-results");
  const subsPanel = h("section.pod-subs");
  let subs = [];
  let ipods = [];   // my own iPods, for the per-iPod lines of each podcast

  mount(view, h("section.pod-page",
    h("header.page-head",
      h("h1.page-title", "Podcasts"),
      h("p.page-sub", "Each podcast keeps its next unplayed episodes downloaded and, with auto-sync, on the iPod. " +
        "Finish one and the next takes its place; an episode you are in the middle of is never taken off."),
    ),
    h("div.pod-search-row", form, device.supported() ? h("button.btn.btn-ghost", {
      type: "button", title: "Subscribe to the podcasts that are on the connected iPod",
      onclick: (ev) => importFromIpod(ev.currentTarget),
    }, icon("device-mobile-speaker"), "Import from iPod") : null),
    results, subsPanel));
  input.placeholder = longestFitting(input, ["Podcast name or feed URL", "Name or feed URL", "Name or URL"]);
  document.title = "Podcasts · Music Dash";

  // Subscribe to every podcast found on the iPod (each episode carries its feed URL).
  // Their episodes on the iPod are matched by URL at the next sync, so play
  // positions carry over and nothing is copied twice.
  async function importFromIpod(btn) {
    btn.disabled = true;
    try {
      const status = await device.restore({ ask: true });
      if (status !== "ready") {
        toast("Connect the iPod on the iPod page first (pick its drive once).");
        return;
      }
      const info = await readTracks();
      const feeds = new Map();
      for (const t of info.tracks) {
        if (t.kind !== "podcast" || !/^https?:\/\//i.test(t.podcast_rss || "")) continue;
        const f = feeds.get(t.podcast_rss) || { url: t.podcast_rss, title: t.album || t.artist || t.podcast_rss, n: 0 };
        f.n++;
        feeds.set(t.podcast_rss, f);
      }
      const have = new Set(subs.map((p) => p.feed_url));
      const todo = [...feeds.values()].filter((f) => !have.has(f.url));
      if (!todo.length) {
        toast(feeds.size ? "Every podcast on the iPod is already subscribed." : "No podcasts with a feed address on the iPod.");
        return;
      }
      if (!await confirmBox({ title: `Subscribe to ${plural(todo.length, "podcast")} from the iPod?`,
        text: todo.map((f) => `• ${f.title} (${plural(f.n, "episode")})`).join("\n"), okLabel: "Subscribe" })) return;
      const failed = [];
      for (let i = 0; i < todo.length; i++) {
        btn.textContent = `Subscribing ${i + 1}/${todo.length}…`;
        try { await api.post("podcasts", { feed_url: todo[i].url }); } catch (err) { failed.push(`${todo[i].title}: ${err.message}`); }
      }
      toast(`Subscribed to ${plural(todo.length - failed.length, "podcast")}` +
        (failed.length ? `; ${failed.length} failed (${failed[0]})` : ""));
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = false;
      mount(btn, icon("device-mobile-speaker"), "Import from iPod");
    }
  }

  // Subscribe to a feed URL, then reload the subscriptions and repaint the
  // search results so the entry shows "Subscribed". `btn` (optional) is
  // disabled meanwhile and enabled again only when it failed.
  async function subscribe(feedUrl, btn) {
    if (btn) btn.disabled = true;
    try {
      const p = await api.post("podcasts", { feed_url: feedUrl });
      toast(`Subscribed to ${p.title}`);
      await load();
      paintResults(lastResults);
    } catch (err) {
      toast(err.message);
      if (btn) btn.disabled = false;
    }
  }

  let lastResults = null;
  // Draw the search results: null clears the block, an empty list says that
  // nothing was found. Feeds already subscribed get a tag instead of the
  // button. The list is kept in `lastResults` for a repaint after subscribing.
  function paintResults(list) {
    lastResults = list;
    if (!list) { mount(results); return; }
    const have = new Set(subs.map((s) => s.feed_url));
    mount(results, list.length
      ? h("section.pod-found",
          h("h2.section-title", "Found", h("span.count", num(list.length)),
            h("button.btn.btn-ghost.btn-small.pod-found-close", { type: "button", onclick: () => paintResults(null) }, icon("x"), "Close")),
          h("div.pod-result-grid", list.map((r) => h("div.pod-result",
            art(r.image_url ? `/api/podcasts/art?url=${encodeURIComponent(r.image_url)}` : "", 120),
            h("div.pod-result-meta",
              h("span.pod-title.ellipsis", r.title),
              h("span.pod-sub.ellipsis", r.author),
              h("span.pod-sub", [r.genre, r.episodes ? plural(r.episodes, "episode") : null].filter(Boolean).join(" · ")),
              have.has(r.feed_url)
                ? h("span.pod-tag", icon("check"), "Subscribed")
                : h("button.btn.btn-ghost.btn-small", { type: "button", onclick: (ev) => subscribe(r.feed_url, ev.currentTarget) },
                    icon("plus"), "Subscribe"))))))
      : emptyState("magnifying-glass", "No podcasts found", "Try other words, or paste the podcast's RSS feed URL."));
  }

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const q = input.value.trim();
    if (!q) return;
    if (/^https?:\/\//i.test(q)) { subscribe(q); return; }
    mount(results, skeletonRows(4));
    try {
      const r = await api.get("podcasts/search", { q }, "podcast-search");
      if (isActive(token)) paintResults(r.results);
    } catch (err) {
      if (!isAbort(err) && isActive(token)) mount(results, errorBox(err));
    }
  });

  // Draw the subscriptions from `subs`: the heading with totals, and one card
  // per podcast with its art, chips, last feed error, settings, the refresh
  // and unsubscribe buttons and a right-click menu.
  function paintSubs() {
    const onIpod = subs.reduce((n, p) => n + (p.on_ipod || 0), 0);
    const next = subs.reduce((n, p) => n + (p.unplayed || 0), 0);
    mount(subsPanel,
      h("div.section-head",
        h("h2.section-title", "Subscriptions", h("span.count", num(subs.length))),
        subs.length ? h("span.pod-sub", `${plural(next, "episode")} next up · ${num(onIpod)} on the iPod`) : null),
      subs.length
        ? h("ul.pod-list", subs.map((p) => {
            const refreshBtn = h("button.icon-btn", { type: "button", title: "Check the feed now", "aria-label": `Refresh ${p.title}`,
              onclick: () => refresh(p, refreshBtn, load) }, icon("arrow-clockwise"));
            const card = h("li.pod-card",
              h("a.pod-card-art", { href: `#/podcasts/${p.id}`, "aria-label": p.title }, art(coverOf(p.id, 320), 112)),
              h("div.pod-card-main",
                h("div.pod-card-title",
                  h("a.pod-title.ellipsis", { href: `#/podcasts/${p.id}` }, p.title || p.feed_url),
                  h("div.pod-card-actions", refreshBtn,
                    h("button.icon-btn", { type: "button", title: "Unsubscribe", "aria-label": `Unsubscribe from ${p.title}`,
                      onclick: () => unsubscribe(p, load) }, icon("trash")))),
                h("span.pod-sub.ellipsis", p.author || ""),
                chips(p),
                p.error ? h("span.pod-error", icon("warning-circle"), p.error) : null,
                settings(p, load, ipods)));
            // Right-click (long-press on touch) on the card.
            return attachMenu(card, () => [
              { label: "Open", icon: "arrow-square-out", onclick: () => { location.hash = `#/podcasts/${p.id}`; } },
              { label: "Check the feed now", icon: "arrow-clockwise", onclick: () => refresh(p, refreshBtn, load) },
              { sep: true },
              { label: "Unsubscribe", icon: "trash", note: "only for you", onclick: () => unsubscribe(p, load) },
            ], { title: p.title });
          }))
        : emptyState("microphone", "No subscriptions yet", "Search for a podcast above, or paste its RSS feed URL."));
  }

  // Fetch the subscriptions into `subs` (and my iPods into `ipods`) and paint
  // them; a failure shows an error box with a retry.
  async function load() {
    try {
      const [r, mine] = await Promise.all([api.get("podcasts"), myIpods()]);
      if (!isActive(token)) return;
      subs = r.podcasts;
      ipods = mine;
      paintSubs();
    } catch (err) {
      if (isActive(token)) mount(subsPanel, errorBox(err, load));
    }
  }

  mount(subsPanel, skeletonRows(4));
  load();
}

// ------------------------------------------------------------------ detail page

/** The state tags of one episode: "Next up" (numbered after the first), "Played",
 *  "On iPod", and "Downloaded" or, for an unplayed episode the server is going
 *  to fetch (kept or buffered), "Downloading soon". */
function episodeTags(e) {
  const tags = [];
  if (e.kept) tags.push(h("span.pod-tag.is-next", icon("play-circle"), e.rank === 1 ? "Next up" : `Next up #${e.rank}`));
  if (e.played) tags.push(h("span.pod-tag.is-done", icon("check"), "Played"));
  if (e.on_ipod) tags.push(h("span.pod-tag.is-ipod", icon("device-mobile-speaker"), "On iPod"));
  if (e.downloaded) tags.push(h("span.pod-tag", icon("download-simple"), "Downloaded"));
  else if ((e.kept || e.buffered) && !e.played) tags.push(h("span.pod-tag.is-wait", icon("hourglass"), "Downloading soon"));
  return tags;
}

/** The line under an episode's title: date, length, size and, for a started
 *  episode, where the listener is. */
const episodeSub = (e) => [e.published ? new Date(e.published).toLocaleDateString() : null,
  e.duration_s ? clock(e.duration_s) : null, e.size ? bytes(e.size) : null,
  !e.played && e.position_ms > 0 ? `at ${clock(e.position_ms / 1000)}` : null].filter(Boolean).join(" · ");

/** Thin bar of how far into the episode the listener is. */
function progressBar(e) {
  if (e.played || !e.position_ms || !e.duration_s) return null;
  const pct = Math.min(100, Math.round(e.position_ms / 10 / e.duration_s));
  return h("div.pod-progress", { title: `At ${clock(e.position_ms / 1000)} of ${clock(e.duration_s)}` },
    h("span", { style: `width:${pct}%` }));
}

/** "#/podcasts/<id>": one podcast with its stats and settings, and its episodes
 *  (play, mark played, "Start here"; played ones can be hidden). While the
 *  player plays one of them the page follows it: the position moves on the
 *  row, and a pause or the end of an episode fetches the list again. */
function detailPage(view, token, id) {
  const head = h("div");
  const list = h("div");
  const state = { hidePlayed: localStorage.getItem("md.podcasts.hidePlayed") === "1" };
  const rows = new Map();   // episode id -> { e, sub, bar } of the rows on the page, for the live position
  mount(view, h("section.pod-page",
    h("a.text-link.pod-back", { href: "#/podcasts" }, icon("arrow-left"), "All podcasts"), head, list));

  // The player saved a position (player.js, every few seconds): move it on the row.
  const onProgress = (ev) => {
    const r = rows.get(ev.detail?.episode_id);
    if (!r || ev.detail.played) return;
    r.e.position_ms = ev.detail.position_ms;
    r.sub.textContent = episodeSub(r.e);
    const bar = progressBar(r.e);
    if (r.bar && bar) r.bar.replaceWith(bar); else if (bar) r.sub.after(bar); else r.bar?.remove();
    r.bar = bar;
  };
  let again = 0;
  // A pause or the end of an episode is saved: fetch the list again (Played,
  // what is next up, what was downloaded). Two saves close together are one fetch.
  const onState = (ev) => {
    if (!rows.has(ev.detail?.episode_id)) return;
    clearTimeout(again);
    again = setTimeout(load, 400);
  };
  window.addEventListener("md:episode-progress", onProgress);
  window.addEventListener("md:episode-state", onState);
  onCleanup(() => {
    clearTimeout(again);
    window.removeEventListener("md:episode-progress", onProgress);
    window.removeEventListener("md:episode-state", onState);
  });

  // Fetch the podcast with its episodes and redraw the page: the header (art,
  // stats, settings, refresh, unsubscribe) and the episode list. Called again
  // after every change. A 404 shows "Podcast not found" instead of a retry.
  async function load() {
    let r;
    let ipods = [];
    try {
      [r, ipods] = await Promise.all([api.get(`podcasts/${id}/episodes`), myIpods()]);
    } catch (err) {
      if (!isActive(token)) return;
      // A gone podcast (unsubscribed, or a stale link) is not a failure to retry.
      mount(list, err.status === 404
        ? emptyState("microphone", "Podcast not found", "It may have been unsubscribed.",
            h("a.btn.btn-ghost.btn-small", { href: "#/podcasts" }, "All podcasts"))
        : errorBox(err, load));
      return;
    }
    if (!isActive(token)) return;
    const p = r.podcast;
    const eps = r.episodes;
    p.start_title = eps.find((e) => e.id === p.start_episode_id)?.title || null;
    document.title = `${p.title} · Podcasts · Music Dash`;
    const counts = {
      episodes: eps.length,
      downloaded: eps.filter((e) => e.downloaded).length,
      onIpod: eps.filter((e) => e.on_ipod).length,
      played: eps.filter((e) => e.played).length,
      next: eps.filter((e) => e.kept).length,
    };
    const refreshBtn = h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => refresh(p, refreshBtn, load) },
      icon("arrow-clockwise"), "Refresh");
    const stat = (label, value, sub) => h("div.ipod-stat", h("span.ipod-stat-label", label),
      h("span.ipod-stat-value.num", value), sub ? h("span.ipod-stat-sub", sub) : null);
    mount(head, h("header.pod-hero",
      art(coverOf(p.id, 640), 240),
      h("div.pod-hero-main",
        h("h1.pod-hero-title", p.title),
        h("p.pod-sub", [p.author, p.checked_at ? `checked ${ago(p.checked_at)}` : "not checked yet"].filter(Boolean).join(" · ")),
        p.description ? h("p.pod-desc", p.description) : null,
        p.error ? h("p.pod-error", icon("warning-circle"), p.error) : null,
        h("div.ipod-stats.pod-stats",
          stat("Episodes", num(counts.episodes), `${num(counts.played)} played`),
          stat("Next up", num(counts.next), p.direction === "forward" ? "forward from start" : "newest first"),
          stat("Downloaded", num(counts.downloaded), bytes(eps.filter((e) => e.downloaded).reduce((n, e) => n + (e.size || 0), 0))),
          stat("On iPod", num(counts.onIpod), p.auto_sync ? "auto-sync on" : "auto-sync off"),
        ),
        settings(p, load, ipods),
        h("div.pod-actions", refreshBtn,
          h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => unsubscribe(p, () => { location.hash = "#/podcasts"; }) },
            icon("trash"), "Unsubscribe")))));

    // The player item of an episode.
    const itemOf = (e) => ({
      path: `podcast:${e.id}`, url: `/api/podcasts/episodes/${e.id}/file`, cover: coverOf(p.id), href: `#/podcasts/${p.id}`,
      title: e.title, artist: p.title, album: p.title, label: "Podcast",
      episode_id: e.id, position_ms: e.played ? 0 : e.position_ms || 0,  // resume point; saved back by the player
    });
    // The downloaded episodes in listening order (the list itself is newest
    // first): "Newest first" goes on to older episodes, "Forward" to newer ones.
    const inOrder = (p.direction === "forward" ? eps.slice().reverse() : eps).filter((e) => e.downloaded);
    // Play episode `e` (or pause it when it is the one playing). The player
    // then goes on through the unplayed episodes in listening order.
    const play = (e) => {
      const line = inOrder.filter((x) => !x.played || x.id === e.id);
      playOrToggle(line.map(itemOf), line.indexOf(e));
    };

    // Set episode `e` as played or unplayed on the server and reload the page.
    const mark = async (e, played) => {
      try {
        await api.post(`podcasts/episodes/${e.id}`, { played });
        load();
      } catch (err) {
        toast(err.message);
      }
    };
    // "Start here": listen forward from this episode; it and the next ones become next up.
    const startHere = (e) => patch(p, { direction: "forward", start_episode_id: e.id }, () => {
      toast(`${p.title}: listening forward from “${e.title}”`);
      load();
    });

    const shown = state.hidePlayed ? eps.filter((e) => !e.played) : eps;
    const hideBtn = h("button.btn.btn-ghost.btn-small", {
      type: "button", "aria-pressed": String(state.hidePlayed),
      onclick: () => { state.hidePlayed = !state.hidePlayed; localStorage.setItem("md.podcasts.hidePlayed", state.hidePlayed ? "1" : "0"); load(); },
    }, icon(state.hidePlayed ? "eye" : "eye-slash"), state.hidePlayed ? `Show played (${num(counts.played)})` : "Hide played");

    // Show notes that are open stay open when the list is drawn again.
    const openNotes = new Set([...list.querySelectorAll("details[open]")].map((d) => Number(d.closest("li.pod-ep")?.dataset.id)));
    rows.clear();
    mount(list,
      h("div.section-head",
        h("h2.section-title", "Episodes", h("span.count", num(shown.length))),
        h("div.toolbar", hideBtn)),
      shown.length
        ? h("ol.pod-episodes", shown.map((e) => {
            const isStart = p.direction === "forward" && e.id === p.start_episode_id;
            const item = e.downloaded ? itemOf(e) : null;
            const sub = h("span.pod-sub", episodeSub(e));
            const bar = progressBar(e);
            rows.set(e.id, { e, sub, bar });
            const row = h(`li.pod-ep${e.kept ? ".is-next" : ""}${e.played ? ".is-played" : ""}`, { dataset: { id: e.id } },
              h("button.icon-btn.pod-play", {
                type: "button", disabled: !item || null,
                "aria-label": item ? `Play ${e.title}` : "Not downloaded",
                onclick: () => play(e),
              }, icon("play", "fill")),
              h("div.pod-ep-main",
                h("span.pod-title", e.title, isStart ? h("span.pod-start-mark", { title: "Listening forward from here" }, icon("flag", "fill")) : null),
                sub,
                bar,
                e.description ? h("details.pod-notes", { open: openNotes.has(e.id) || null }, h("summary", "Show notes"), h("p", e.description)) : null),
              h("div.pod-ep-side",
                h("div.pod-tags", episodeTags(e)),
                h("div.pod-ep-actions",
                  isStart ? null : h("button.btn.btn-ghost.btn-small", {
                    type: "button", title: "Listen forward from this episode: it and the next ones go to the iPod, earlier ones are left out",
                    onclick: () => startHere(e),
                  }, icon("flag"), "Start here"),
                  h("button.btn.btn-ghost.btn-small", { type: "button", onclick: () => mark(e, !e.played) },
                    icon(e.played ? "arrow-u-up-left" : "check"), e.played ? "Unplayed" : "Played"))));
            // Right-click (long-press on touch) on the episode: the row buttons plus queueing.
            return attachMenu(row, () => [
              { label: "Play", icon: "play", iconWeight: "fill", disabled: !item || null, note: item ? null : "not downloaded", onclick: () => play(e) },
              { label: "Play next", icon: "skip-forward", disabled: !item || null, onclick: () => { playNext([item]); toast(`Next: ${e.title}`); } },
              { label: "Play later", icon: "list-plus", disabled: !item || null, onclick: () => { enqueue([item]); toast(`Queued: ${e.title}`); } },
              { sep: true },
              isStart ? null : { label: "Start here", icon: "flag", note: "listen forward from this one", onclick: () => startHere(e) },
              { label: e.played ? "Mark unplayed" : "Mark played", icon: e.played ? "arrow-u-up-left" : "check", onclick: () => mark(e, !e.played) },
            ], { title: e.title });
          }))
        : emptyState("microphone", state.hidePlayed ? "Everything is played" : "No episodes",
            state.hidePlayed ? "Show the played episodes with the button above." : "The feed has no audio episodes yet."));
  }

  mount(list, skeletonRows(6));
  load();
}

route("podcasts", (view, { args, token }) => {
  const id = Number(args[0]);
  if (args[0] && Number.isInteger(id) && id > 0) detailPage(view, token, id);
  else listPage(view, token);
});
