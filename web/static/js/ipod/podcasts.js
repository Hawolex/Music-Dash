// The podcast step of an iPod sync. The server (podcastipod.py) gets the
// iPod's podcast tracks with their play counts and bookmarks, stores that state
// per episode and answers which downloaded episodes to add and which finished
// episodes to remove. Episodes not finished on the iPod are never removed.

import { api } from "../api.js";
import * as device from "./device.js";

// Podcast settings (keep, direction, start episode, auto-sync) travel with the
// iPod between Music Dash servers in this file (podcastshare.py).
export const SETTINGS_PATH = ["iTunes", "musicdash-podcasts.json"];

/**
 * Read the settings file on the iPod, let this server take over what is newer
 * there, and write the file back with this server's settings merged in.
 * Resolves to { applied: titles of the podcasts whose settings changed here,
 * episodes: how many episode states (played, position) were taken over }.
 */
export async function shareSettings() {
  if (!device.isConnected()) return { applied: [], episodes: 0 };
  let file = null;
  const buf = await device.read(SETTINGS_PATH).catch(() => null);
  if (buf) {
    try { file = JSON.parse(new TextDecoder().decode(buf)); } catch { file = null; }
  }
  const r = await api.post("podcasts/ipod-settings", { file });
  await device.write(SETTINGS_PATH, new TextEncoder().encode(JSON.stringify(r.file, null, 1)));
  return { applied: r.applied || [], episodes: r.episodes || 0 };
}

/** The fields of an iPod track the server needs to match and judge it. */
const slim = (t) => ({
  id: t.id, dbid: t.dbid, title: t.title || "", album: t.album || "", podcast_url: t.podcast_url || "",
  podcast_rss: t.podcast_rss || "", length_ms: t.length_ms || 0, play_count: t.play_count || 0,
  bookmark_ms: t.bookmark_ms || 0, active: !!t.active, episode_id: t.episode_id || null,
});

/**
 * Plan the podcast part of a sync from the tracks of readTracks(). `guid` is
 * the iPod's GUID (null when not known): the server then applies the podcasts'
 * own rules for that iPod and keeps what the iPod holds apart from other iPods.
 * Resolves to { items, remove }: items to copy (shaped like song plan items,
 * with `episode_id`) and iPod track ids to remove. A server without podcasts,
 * or one that fails here, gives an empty plan so the song sync still runs.
 */
export async function planPodcasts(tracks, guid = null) {
  const podcastTracks = tracks.filter((t) => t.kind === "podcast").map(slim);
  try {
    const plan = await api.post("podcasts/ipod-plan", { tracks: podcastTracks, guid });
    const items = plan.episodes.map((e) => ({
      episode_id: e.episode_id, title: e.title, artist: e.podcast, ext: e.ext, size: e.size, convert: false,
    }));
    return { items, remove: plan.remove, push: plan.push || [] };
  } catch (err) {
    console.warn("Podcast sync skipped:", err);
    return { items: [], remove: [], push: [] };
  }
}

/** Fetch the bytes of one episode for the iPod (MP3/M4A, converted by the server when needed). */
export async function fetchEpisode(id, signal) {
  const res = await fetch(`/api/podcasts/episodes/${id}/ipod`, { signal });
  if (!res.ok) {
    let detail = `Could not get podcast episode ${id} (${res.status}).`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* not JSON */ }
    const err = new Error(detail);
    err.songOnly = res.status === 404 || res.status === 500;   // skip this episode, go on (ipod/sync.js)
    throw err;
  }
  return { blob: await res.blob(), ext: (res.headers.get("X-Ipod-Ext") || "").toLowerCase() };
}

/** True when any subscribed podcast syncs to the iPod automatically. */
export async function anyAutoSync() {
  try {
    const r = await api.get("podcasts");
    return r.podcasts.some((p) => p.auto_sync);
  } catch {
    return false;
  }
}
