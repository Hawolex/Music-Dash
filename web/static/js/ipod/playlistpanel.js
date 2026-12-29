// iPod page panel: which Music Dash playlists go along with the next sync, and
// which of this server's playlists will be taken off the iPod (deleted here or
// switched off). The sync itself is in sync.js + playlists.js.

import { h, icon, mount } from "../dom.js";
import { num, plural } from "../format.js";
import * as device from "./device.js";
import * as devices from "./devices.js";
import { foreignPlaylists, importFromIpod, keyFor, planPlaylists, readMap, wanted } from "./playlists.js";
import { toast } from "../dom.js";

/**
 * The panel element. onCount(n) is called after each refresh with the number
 * of playlist changes the next sync makes (lists to write + lists to drop).
 * panel.refresh() reloads it (cheap; overlapping calls are merged).
 */
export function playlistPanel(onCount = () => {}, onImported = () => {}) {
  const panel = h("section.ipod-panel");
  const onIpod = h("div");  // playlists on the iPod that this Music Dash does not have
  let pending = null;
  let info = null;
  let target = null;   // GUID planned for while no iPod is read (views/ipod.js)

  /** "On the iPod, not here": each with Import to this MD. */
  async function paintForeign() {
    if (!info || !device.isConnected()) { mount(onIpod); return; }
    const lists = await foreignPlaylists(info).catch(() => []);
    if (!lists.length) { mount(onIpod); return; }
    // Import one iPod playlist into this Music Dash. `btn` is disabled and
    // shows the progress text meanwhile. A toast says what happened, the panel
    // is refreshed and onImported() called; on failure the button is put back.
    const run = async (pl, btn) => {
      btn.disabled = true;
      const label = btn.lastChild.textContent;
      try {
        const r = await importFromIpod(pl, info.tracks, (text) => { btn.lastChild.textContent = text; });
        toast(`"${r.name}": ${plural(r.added, "song")}${r.reused ? " (the list here was refilled)" : ""}` +
          (r.copied.added ? ` (${plural(r.copied.added, "song")} copied from the iPod)` : "") +
          (r.missing.length ? `; ${plural(r.missing.length, "song")} could not be added, so it is not linked to the iPod list`
            : ", kept in sync with the iPod") +
          (r.copied.failed.length ? `. Failed: ${r.copied.failed.slice(0, 3).join("; ")}` : ""));
        panel.refresh();
        onImported();  // songs may have been copied: the iPod page re-reads the iPod
      } catch (err) {
        toast(err.message);
        btn.disabled = false;
        btn.lastChild.textContent = label;
      }
    };
    const fresh = lists.filter((pl) => !pl.here);
    const all = h("button.btn.btn-ghost.btn-small", { type: "button" }, icon("download-simple"), "Import all");
    all.onclick = async () => { all.disabled = true; for (const pl of fresh) await run(pl, all); };
    mount(onIpod,
      h("h3.section-title", "On the iPod, not in this Music Dash", h("span.count", num(lists.length)), fresh.length > 1 ? all : null),
      h("ul.ipod-playlists", lists.map((pl) => {
        const lacking = new Set(pl.track_ids.filter((id) => info.tracks.some((t) => t.id === id && !t.in_library)));
        const btn = h("button.btn.btn-ghost.btn-small", { type: "button",
          title: lacking.size ? "Songs this library lacks are copied from the iPod first" : "" },
          icon("download-simple"), pl.here ? "Import again"
            : lacking.size ? `Import (copies ${plural(lacking.size, "song")})` : "Import to this MD");
        btn.onclick = () => run(pl, btn);
        return h("li", icon("playlist"), h("span", pl.name),
          h("span.ipod-muted", plural(pl.count, "song") + (pl.here ? " · already here" : "")), btn);
      })),
      h("p.ipod-muted", "Made in iTunes or by another Music Dash server. Imported lists stay in sync with the same iPod playlist."),
    );
  }

  /** Called by the iPod page after each read of the iPod. */
  panel.setDevice = (next) => { info = next; paintForeign(); };
  /** Without an iPod: show the lists for this GUID (null = every list set to sync). */
  panel.setTarget = (guid) => { if (guid !== target) { target = guid; if (!info) panel.refresh(); } };

  /** Fetch the playlists set to sync and repaint the panel: each list as "up
   *  to date" or "to update" (compared with the mapping file when an iPod is
   *  connected; all "to update" without one), the lists the next sync takes
   *  off the iPod, and the "On the iPod" block. onCount gets the number of
   *  changes, or 0 when the playlists could not be loaded. */
  async function load() {
    let lists, known = [];
    try {
      // With an iPod read: only the lists for it. Without: the lists for the
      // iPod planned for, or every list set to sync.
      [lists, known] = await Promise.all([
        wanted(info ? info.guid || null : target || undefined),
        devices.known().then((k) => k.devices).catch(() => []),
      ]);
    } catch (err) {
      mount(panel, h("h2.section-title", "Playlists"), h("p.ipod-muted", `Could not load the playlists: ${err.message}`));
      onCount(0);
      return;
    }
    const map = device.isConnected() ? await readMap().catch(() => null) : null;
    const onDevice = info ? new Set((info.playlists || []).map((p) => p.id)) : null;
    const plan = map ? planPlaylists(lists, map, { onDevice, deviceLists: info?.playlists || [] }) : { send: lists, keys: lists.map((p) => keyFor(p.id)), drop: [], dropKeys: [] };
    const toUpdate = new Set(plan.keys);
    const dropNames = map ? plan.dropKeys.map((k) => map.playlists[k]?.name || "Playlist") : [];
    mount(panel,
      h("h2.section-title", icon("playlist"), "Playlists", h("span.count", num(lists.length))),
      lists.length
        ? h("ul.ipod-playlists", lists.map((p) => h("li", icon("playlist"),
            h("a", { href: `#/playlist/${p.id}` }, p.name),
            h("span.ipod-muted", `${plural(p.paths.length, "song")} · ${map && !toUpdate.has(keyFor(p.id)) ? "up to date" : "to update"}` +
              (p.devices.length ? ` · for ${p.devices.map((g) => devices.nameOf(g, known)).join(", ")}` : "")))))
        : h("p.ipod-muted", "No playlists are set to sync. Switch on \"iPod\" for a list on the Playlists page."),
      dropNames.length
        ? h("p.ipod-muted", `Taken off the iPod on the next sync: ${dropNames.join(", ")}.`) : null,
      lists.length ? h("p.ipod-muted", "Their songs are copied when missing; on the iPod they appear under Playlists.") : null,
    );
    panel.append(onIpod);
    paintForeign();
    onCount(plan.send.length + dropNames.length);
  }

  panel.refresh = () => {
    pending ||= load().finally(() => { pending = null; });
    return pending;
  };
  panel.refresh();
  return panel;
}
