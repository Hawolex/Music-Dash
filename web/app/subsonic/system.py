"""System calls: ping, license, OpenSubsonic extensions, user, lyrics, scan status.

These tell a client the server is alive, that it speaks OpenSubsonic (and with
which extensions), and what the signed-in user may do. getLyrics (by artist and
title) and getLyricsBySongId (OpenSubsonic songLyrics, with time-synced lines)
answer from the file's own lyrics or the ones downloaded from LRCLIB
(web/app/lyrics.py). getScanStatus reports the library size and whether the
indexer is scanning; startScan (admins) asks it for a full re-check, as "Sync
now" in the web app does. Internet radio and shares are not offered: their
lists answer empty, so an app shows an empty section instead of an error.
"""
from .. import libcache, lyrics
from ..db import execute_write, fetch_one
from ..names import norm
from ..paths import safe_path
from . import ids
from .models import SONG_COLUMNS, iso
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_AUTHORIZED, ERR_NOT_FOUND


def ping(params, user) -> dict:
    """Liveness check: an empty ok."""
    return {}


def get_license(params, user) -> dict:
    """The server has no licensing: always valid."""
    return {"license": {"valid": True}}


def get_open_subsonic_extensions(params, user) -> dict:
    """The OpenSubsonic extensions this server supports: API keys, form POSTs, structured lyrics."""
    return {"openSubsonicExtensions": [{"name": "apiKeyAuthentication", "versions": [1]},
                                       {"name": "formPost", "versions": [1]},
                                       {"name": "songLyrics", "versions": [1]}]}


def get_user(params, user) -> dict:
    """The signed-in user and what they may do (admins may change the library)."""
    admin = bool(user["is_admin"])
    return {"user": {
        "username": user["name"],
        "scrobblingEnabled": True,
        "adminRole": admin,
        "settingsRole": admin,
        "downloadRole": True,
        "uploadRole": admin,
        "playlistRole": True,
        "coverArtRole": True,
        "commentRole": False,
        "podcastRole": True,
        "streamRole": True,
        "jukeboxRole": False,
        "shareRole": False,
    }}


def _track(uid: int, path: str) -> tuple[dict, object] | None:
    """(song row, resolved file) for a library path, or None when it is not in the library."""
    row = fetch_one(f"SELECT {SONG_COLUMNS} FROM tracks t WHERE t.path = %(p)s", {"uid": uid, "p": path})
    if not row:
        return None
    try:
        return row, safe_path(path)
    except Exception:   # in the index but gone from disk: the online lyrics may still do
        return row, None


def get_lyrics(params, user) -> dict:
    """Plain lyrics for `artist` + `title`: from the library's copy of the song when
    there is one (its own lyrics first), else looked up online."""
    artist, title = (params.get("artist") or "").strip(), (params.get("title") or "").strip()
    text = None
    if artist and title:
        hit = fetch_one("SELECT path FROM tracks WHERE norm_artist = %(a)s AND norm_title = %(t)s LIMIT 1",
                        {"a": norm(artist), "t": norm(title)})
        found = _track(user["id"], hit["path"]) if hit else None
        if found:
            plain, synced, _ = lyrics.for_track(found[0], found[1])
        else:
            plain, synced = lyrics.online(artist, title)
        text = plain or (lyrics.plain_from_lrc(synced) if synced else None)
    return {"lyrics": {"artist": artist or None, "title": title or None, "_value": text or ""}}


def get_lyrics_by_song_id(params, user) -> dict:
    """OpenSubsonic structured lyrics for a song id: the time-synced version when
    there is one, and the plain text; an empty list when the song has none."""
    path = ids.song_path(params.get("id") or "")
    if not path:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing or not a song.")
    found = _track(user["id"], path)
    if not found:
        raise ApiError(ERR_NOT_FOUND, "Song not found.")
    row, file = found
    plain, synced, _ = lyrics.for_track(row, file)
    head = {"displayArtist": row["artist"], "displayTitle": row["title"], "lang": "und", "offset": 0}
    out = []
    if synced:
        out.append({**head, "synced": True,
                    "line": [{"start": ms, "value": words} for ms, words in lyrics.parse_lrc(synced)]})
    if plain:
        out.append({**head, "synced": False, "line": [{"value": line} for line in plain.splitlines()]})
    return {"lyricsList": {"structuredLyrics": out}}


def get_scan_status(params, user) -> dict:
    """Whether the indexer scans now (or was asked to), the song count and the last sync."""
    row = fetch_one(
        """SELECT s.scanning, s.last_sync_at,
                  -- asked for and not started yet (for a minute at most: the indexer may be stopped)
                  s.sync_requested_at > greatest(s.scan_started_at, now() - interval '1 minute') AS asked
           FROM (SELECT 1) one LEFT JOIN index_status s ON s.id = 1""")
    status = {"scanning": bool(row["scanning"] or row["asked"]), "count": libcache.track_count()}
    if row["last_sync_at"]:
        status["lastScan"] = iso(row["last_sync_at"])
    return {"scanStatus": status}


def start_scan(params, user) -> dict:
    """Ask the indexer for a full re-check now (admins only); answers the scan status."""
    if not user["is_admin"]:
        raise ApiError(ERR_NOT_AUTHORIZED, "Only an admin can start a scan.")
    execute_write("UPDATE index_status SET sync_requested_at = now() WHERE id = 1")
    return get_scan_status(params, user)


def get_internet_radio_stations(params, user) -> dict:
    """Internet radio is not offered: an empty list."""
    return {"internetRadioStations": {}}


def get_shares(params, user) -> dict:
    """Shares are not offered: an empty list."""
    return {"shares": {}}
