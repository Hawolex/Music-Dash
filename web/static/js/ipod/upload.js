// "Add to this MD": copy songs from the iPod into this server's library. The
// file is read from the iPod drive and sent as the request body; the server
// files it under Artist/Album and never overwrites anything.

import { forgetKept } from "../api.js";
import * as device from "./device.js";

/** Upload one iPod track (as listed by /api/ipod/read). Resolves to the server's answer. */
export async function uploadTrack(t, signal) {
  const parts = device.ipodPathParts(t.ipod_path);
  const data = parts.length ? await device.read(parts) : null;
  if (!data) throw new Error(`File missing on the iPod: ${t.ipod_path}`);
  const ext = (t.ipod_path.split(".").pop() || "").toLowerCase();
  const usp = new URLSearchParams({
    title: t.title || "Unknown", artist: t.artist || "", album: t.album || "",
    albumartist: t.albumartist || "", track: String(t.track_nr || 0), disc: String(t.cd_nr || 0),
    ext: ext === "mp3" ? "mp3" : "m4a",
  });
  const res = await fetch(`/api/ipod/upload?${usp}`, {
    method: "POST", body: data, signal,
    headers: { "Content-Type": "application/octet-stream", "X-MD-Upload": "1" },
  });
  if (!res.ok) {
    let detail = `Upload failed (${res.status}).`;
    try { const b = await res.json(); if (typeof b.detail === "string") detail = b.detail; } catch { /* not JSON */ }
    throw new Error(detail);
  }
  forgetKept();   // new songs: lists kept for Back are out of date
  return res.json();
}

/** Upload several tracks one by one; onProgress(n, total, track). Returns counts. */
export async function uploadTracks(tracks, onProgress = () => {}) {
  const out = { added: 0, already: 0, failed: [] };
  for (let i = 0; i < tracks.length; i++) {
    onProgress(i + 1, tracks.length, tracks[i]);
    try {
      const r = await uploadTrack(tracks[i]);
      out[r.status === "added" ? "added" : "already"]++;
    } catch (err) {
      out.failed.push(`${tracks[i].artist} – ${tracks[i].title}: ${err.message}`);
    }
  }
  return out;
}
