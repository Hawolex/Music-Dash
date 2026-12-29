// "Add to iPod" buttons. They only add to the pending queue; the iPod page
// writes the queue to the device on "Sync now". With several iPods the songs
// go to the active one (active.js); with none active the button asks.

import { h, icon, toast } from "../dom.js";
import { plural } from "../format.js";
import * as active from "./active.js";
import * as devices from "./devices.js";
import { pickMenu } from "./pickmenu.js";
import * as queue from "./queue.js";

/**
 * Where "Add to iPod" can send songs: "any iPod" plus every iPod this server
 * knows, as { device: GUID | null, label, note, active }. The active iPod
 * comes first and says so in its note. With fewer than two iPods there is
 * nothing to choose, and only the "any" target is returned.
 */
async function targets() {
  const { devices: list } = await devices.known().catch(() => ({ devices: [] }));
  if (list.length < 2) return [{ device: null, label: "Add to iPod", note: "" }];
  const now = active.activeOf(list);
  const one = (d) => ({ device: d.guid, label: d.name, note: d === now ? "active" : d.user || "", active: d === now });
  return [
    ...(now ? [one(now)] : []),
    { device: null, label: "Any iPod", note: "whichever syncs next" },
    ...list.filter((d) => d !== now).map(one),
  ];
}

/** Which iPod the songs of a button are for. With several iPods known to this
 *  server: the active one without asking; with none active the menu "Add to
 *  which iPod?", and the iPod picked there becomes the active one. Undefined
 *  when that menu is closed. */
async function chooseDevice(anchor) {
  const all = await targets();
  if (all.length < 2) return all[0];
  const now = all.find((t) => t.active);
  if (now) return now;
  const picked = await pickMenu(anchor, all.map((t) => ({ value: t.device, label: t.label, note: t.note, icon: "device-mobile-speaker" })),
    { title: "Add to which iPod?" });
  if (picked === undefined) return undefined;
  if (picked) active.choose(picked);
  return all.find((t) => t.device === picked);
}

/** Add songs to a target picked by hand from `all` (the context menu's list).
 *  With no active iPod yet, an iPod picked by name becomes the active one. */
function addPicked(tracks, target, all) {
  if (target.device && !all.some((t) => t.active)) active.choose(target.device);
  addAndTell(tracks, target);
}

/** Put the tracks in the iPod queue for a target from targets() (one iPod, or
 *  any when `device` is null) and say in a toast how many were new. */
function addAndTell(tracks, { device, label }) {
  const added = queue.add(tracks, { device });
  const where = device ? ` for ${label}` : "";
  toast(added
    ? `Added ${plural(added, "song")} to the iPod queue${where}`
    : `Already in the iPod queue${where}`);
}

/** For the context menu (contextmenu.js): the targets, and adding to one of them. */
export const queueForIpod = { targets, add: addAndTell, addPicked };

/** Hero/toolbar button. getTracks may be async (the artist page loads all albums). */
export function addToIpodButton(getTracks, { label = "Add to iPod" } = {}) {
  return h("button.btn.btn-ghost", {
    type: "button",
    title: "Queue for the iPod; copied on the iPod page with \"Sync now\"",
    onclick: async (ev) => {
      const btn = ev.currentTarget;
      const target = await chooseDevice(btn);
      if (!target) return;
      btn.disabled = true;
      try {
        addAndTell(await getTracks(), target);
      } catch (err) {
        toast(err.message);
      }
      btn.disabled = false;
    },
  }, icon("device-mobile-speaker"), label);
}

/** Small icon button for one track row. */
export function ipodRowButton(track) {
  return h("button.ipod-row-btn", {
    type: "button",
    title: "Add to the iPod queue",
    "aria-label": `Add ${track.title || "song"} to the iPod queue`,
    onclick: async (ev) => {
      ev.stopPropagation();
      const target = await chooseDevice(ev.currentTarget);
      if (target) addAndTell([track], target);
    },
  }, icon("plus-circle"));
}
