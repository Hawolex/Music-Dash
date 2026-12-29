// Undo for playlist removals. The last removal is remembered; the toast's
// "Undo" button or Ctrl+Z puts the songs back at the positions they had.
// Putting back is: append the songs again, then reorder so they land where
// they were (the server renumbers positions 0..n-1 after every change).

import { api } from "./api.js";
import { toast, toastAction } from "./dom.js";
import { plural } from "./format.js";
import { addPaths, changed } from "./playlists.js";

let last = null;   // { id, items: [{ path, position }] }

/** Remember what just left playlist `id` and offer to undo it. */
export function rememberRemoval(id, items) {
  if (!items.length) return;
  last = { id, items: items.map((t) => ({ path: t.path, position: t.position })) };
  toastAction(`Removed ${plural(items.length, "song")}`, "Undo", () => undoRemoval(), 6000);
}

/** Put the last removal back; resolves to false when there is none (or it was another list's). */
export async function undoRemoval(id = null) {
  if (!last || (id !== null && last.id !== id)) return false;
  const { id: pid, items } = last;
  last = null;
  try {
    await addPaths(pid, items.map((it) => it.path));
    const p = await api.get(`playlists/${pid}`);
    const back = new Set(items.map((it) => it.path));
    const order = p.tracks.filter((t) => !back.has(t.path)).map((t) => t.position);
    const where = new Map(p.tracks.filter((t) => back.has(t.path)).map((t) => [t.path, t.position]));
    for (const it of [...items].sort((a, b) => a.position - b.position)) {
      const pos = where.get(it.path);
      if (pos !== undefined) order.splice(Math.min(it.position, order.length), 0, pos);
    }
    await api.post(`playlists/${pid}/order`, { positions: [...order, ...p.missing.map((m) => m.position)] });
    changed();
    toast(`${plural(items.length, "song")} put back`);
  } catch (err) {
    toast(`Undo: ${err.message}`);
  }
  return true;
}

/** Ctrl+Z / Cmd+Z outside inputs undoes the last removal; returns the unhook function. */
export function undoOnKey(id) {
  // Ctrl+Z / Cmd+Z puts the last removal back when it was from this playlist.
  const onKey = (ev) => {
    // In a field with text, Ctrl+Z is the field's own undo; an empty field (the
    // editor's search box has focus after loading) passes it on.
    const field = ev.target instanceof Element ? ev.target.closest("input, textarea, select") : null;
    if (field && (field.value || field.tagName === "SELECT")) return;
    if ((ev.ctrlKey || ev.metaKey) && !ev.shiftKey && ev.key.toLowerCase() === "z") {
      if (last && last.id === id) { ev.preventDefault(); undoRemoval(id); }
    }
  };
  document.addEventListener("keydown", onKey);
  return () => document.removeEventListener("keydown", onKey);
}
