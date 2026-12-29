"""Music Dash playlists in an iPod sync (the playlist part of POST /api/ipod/write).

The browser sends, with the sync, each playlist to put on the iPod as
{name, ipod_playlist_id, paths} plus the iPod playlist ids of lists to drop
(lists that were deleted or switched off here). It keeps the mapping from
"this server + playlist id" to the 64-bit iPod playlist id in
iPod_Control/iTunes/musicdash-playlists.json, so this server only ever changes
the iPod playlists it made itself.

Library paths are matched to iPod tracks the way the sync dedupes songs: the
track added for that path in this sync, else any iPod track with the same
song_key (artist + title), which is how a song already on the iPod is found.
"""
import logging
from pathlib import Path

from pydantic import BaseModel, Field

from .db import fetch_all
from .ipod.itunesdb import ARTIST, TITLE, Editor, Track
from .names import song_key

log = logging.getLogger("musicweb.ipod")

HEX_ID = "^[0-9a-fA-F]{1,16}$"


class PlaylistSync(BaseModel):
    """One Music Dash playlist to write to the iPod: its name, its library paths
    in order, and the iPod playlist id it already has there (none: a new list)."""
    name: str = Field(min_length=1, max_length=200)
    ipod_playlist_id: str | None = Field(default=None, pattern=HEX_ID)
    paths: list[str] = Field(default_factory=list, max_length=20000)


def _keys(paths: list[str]) -> dict[str, list[str]]:
    """Library path -> the song_keys it may have on the iPod (artist and primary artist)."""
    if not paths:
        return {}
    rows = fetch_all("SELECT path, artist, primary_artist, title FROM tracks WHERE path = ANY(%(p)s)", {"p": paths})
    out = {}
    for r in rows:
        title = r["title"] or Path(r["path"]).stem
        out[r["path"]] = list(dict.fromkeys(k for k in (song_key(r["artist"], title),
                                                         song_key(r["primary_artist"], title)) if k != "|"))
    return out


def _device_keys(ed: Editor) -> dict[str, int]:
    """song_key -> iPod track id (the first track with that key)."""
    out: dict[str, int] = {}
    for t in ed.db.tracks:
        out.setdefault(song_key(t.text(ARTIST), t.text(TITLE)), t.id)
    return out


def apply(ed: Editor, playlists: list[PlaylistSync], drop_ids: list[str],
          added: list[tuple[str, Track]]) -> list[dict]:
    """Drop and (re)write the given playlists; call after the tracks are added/removed.

    `added` pairs each library path added in this sync with its new iPod track.
    Returns, in request order, {name, ipod_playlist_id (16 hex digits), tracks, missing}.
    """
    keep = {int(p.ipod_playlist_id, 16) for p in playlists if p.ipod_playlist_id}
    dropped = ed.drop_playlists({int(x, 16) for x in drop_ids if _is_hex(x)} - keep)
    if not playlists:
        if dropped:
            log.info("iPod sync: %d playlists dropped", dropped)
        return []
    by_path = {path: t.id for path, t in added}
    keys = _keys(list({p for pl in playlists for p in pl.paths if p not in by_path}))
    device = _device_keys(ed)
    out = []
    for pl in playlists:
        ids, missing = [], 0
        for path in pl.paths:
            tid = by_path.get(path) or next((device[k] for k in keys.get(path, []) if k in device), None)
            if tid:
                ids.append(tid)
            else:
                missing += 1
        pid = ed.set_playlist(pl.name.strip() or "Playlist", ids,
                              int(pl.ipod_playlist_id, 16) if pl.ipod_playlist_id else None)
        out.append({"name": pl.name, "ipod_playlist_id": f"{pid:016x}", "tracks": len(ids), "missing": missing})
    log.info("iPod sync: %d playlists written, %d dropped", len(out), dropped)
    return out


def _is_hex(text: str) -> bool:
    """True when the text is 1 to 16 characters that read as a non-negative hex
    number (an iPod playlist id); ids to drop that fail this are ignored."""
    try:
        return 0 < len(text) <= 16 and int(text, 16) >= 0
    except ValueError:
        return False
