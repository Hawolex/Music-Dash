"""iPod sync API: the browser does the file work, this server does the database.

The browser (Chrome, File System Access API) holds the iPod's drive. It sends
the iPod's iTunesDB here to be read or changed and fetches the audio files to
copy; this server never sees the iPod itself. That way several Music Dash
servers can fill the same iPod: each one only adds its own songs, and removing
is an explicit list of track ids from the "On iPod" page.

  POST /api/ipod/read   iTunesDB -> its tracks (+ whether the hash checks out)
  POST /api/ipod/plan   library paths -> what would be copied (format, dedupe key)
  GET  /api/ipod/file   the file to put on the iPod (MP3/AAC as is, else AAC)
  POST /api/ipod/write  iTunesDB + files copied + ids removed -> new signed iTunesDB
  POST /api/ipod/upload one song read from the iPod -> a file in this library

The database code is in ipod/ (itunesdb.py, hash58.py).
"""
import base64
from datetime import datetime, timezone
import binascii
import hashlib
import logging
import os
import re
import subprocess
import threading
from pathlib import Path

import mutagen
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import genres, ipodplaylists, podcastipod, settings, sorter
from . import plays as plays_api
from .auth import current_user, require_admin
from .config import CACHE_DIR, MUSIC_ROOT, may_sort, refusal
from .db import fetch_all
from .devices import normal_guid, require_access
from .ipod import hash58
from .ipod.userplaylists import user_playlists
from .ipod.itunesdb import ALBUMARTIST, ARTIST, ITunesDB, MEDIA_PODCAST, NewTrack, TITLE, Editor
from .ipod.itunesdb import MAC_EPOCH, u32
from .names import is_va, norm, row_keys, song_key
from .paths import safe_path
from .guards import json_only

router = APIRouter()
log = logging.getLogger("musicweb.ipod")

IPOD_DIR = CACHE_DIR / "ipod"          # MP3 copies of files the iPod cannot play
MAX_DB = 64 * 1024 * 1024              # an iTunesDB is a few MB at most
IPOD_PATH = re.compile(r"^:iPod_Control:Music:F\d\d:[A-Za-z0-9_]{1,16}\.(mp3|m4a)$")
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()

# mediatype bits (iTunesDB mhit 0xD0)
MEDIA_KINDS = ((0x04, "podcast"), (0x08, "audiobook"), (0x02 | 0x20 | 0x40, "video"), (0x01, "music"))


def _decode(b64: str, what: str) -> bytes:
    """A base64 field of a request as bytes; 400 when it is not valid base64,
    413 when it is larger than MAX_DB. `what` names the field in the error."""
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, f"{what} is not valid base64.")
    if len(data) > MAX_DB:
        raise HTTPException(413, f"{what} is too large.")
    return data


def _guid(text: str | None) -> bytes | None:
    """The FireWire GUID as the 8 bytes the signature needs; None when not given, 400 when malformed."""
    if not text:
        return None
    try:
        return hash58.parse_guid(text)
    except ValueError:
        raise HTTPException(400, "The FireWire GUID must be 16 hex digits.")


def _guid_by_signature(data: bytes, request: Request) -> str | None:
    """The GUID of the iPod a song list comes from, when it is one of my iPods:
    the registered GUID whose signature the list carries. For an iPod that
    does not have its GUID in a file (after a restore in iTunes, say); None
    when the list is not signed or by none of my iPods."""
    rows = fetch_all("SELECT guid FROM ipod_devices WHERE user_id = %(u)s ORDER BY last_seen DESC LIMIT 20",
                     {"u": current_user(request)["id"]})
    for row in rows:
        if hash58.verify(data, hash58.parse_guid(row["guid"])):
            return row["guid"]
    return None


def _own_guid(text: str, request: Request) -> bytes:
    """The GUID of the iPod a writer is about to sign for; 403 when it belongs to another user.

    Every endpoint that returns a signed database (sync, repair, artwork) goes
    through here, so nobody can sync an iPod registered to somebody else.
    """
    require_access(text, current_user(request))
    return _guid(text)


def _parse(data: bytes) -> ITunesDB:
    """The uploaded bytes as a parsed ITunesDB; 400 when they are not an iTunesDB or it is malformed."""
    if data[:4] != b"mhbd":
        raise HTTPException(400, "This is not an iTunesDB.")
    try:
        return ITunesDB(data)
    except Exception as exc:  # malformed database: report, do not crash
        log.warning("could not parse iTunesDB: %s", exc)
        raise HTTPException(400, "The iTunesDB could not be read.")


def _kind(mediatype: int) -> str:
    """A track's media type bits as "podcast", "audiobook", "video" or "music"
    (the first that matches, in that order); "other" when none does."""
    for bits, name in MEDIA_KINDS:
        if mediatype & bits:
            return name
    return "other"


# --------------------------------------------------------------------------- read

_keys: tuple[float, set[str]] = (0.0, set())


def library_keys() -> set[str]:
    """song_key of every library track (cached briefly), to mark iPod songs this server lacks."""
    import time
    global _keys
    if time.monotonic() - _keys[0] > 60:
        rows = fetch_all("SELECT path, artist, primary_artist, title FROM tracks")
        keys = set()
        for r in rows:
            keys.update(row_keys(r))
        _keys = (time.monotonic(), keys)
    return _keys[1]


def _old_conversions(db: ITunesDB) -> dict[int, str]:
    """Position in db.tracks -> library path, for the songs on the iPod that are
    copies from the earlier AAC encoder: music in an .m4a file whose library
    file is one the iPod cannot play itself (so the .m4a was made here). Those
    copies crackle on some iPods; a sync replaces them with a new MP3 copy."""
    from .ipodplaylistimport import paths_for_keys  # imported here: that module imports this one
    cand = {n: song_key(t.text(ARTIST), t.text(TITLE)) for n, t in enumerate(db.tracks)
            if _kind(t.mediatype) == "music" and (t.summary()["path"] or "").lower().endswith(".m4a")}
    if not cand:
        return {}
    paths = paths_for_keys(list(set(cand.values())))
    out: dict[int, str] = {}
    for n, key in cand.items():
        path = paths.get(key)
        try:
            if path and not _plays_as_is(safe_path(path)):
                out[n] = path
        except (HTTPException, OSError):
            continue  # the library file is gone or unreadable: leave the copy alone
    return out


class ReadRequest(BaseModel):
    """Body of POST /api/ipod/read: the iTunesDB (base64), and optionally the
    iPod's GUID (to check the signature) and its Play Counts file."""
    db: str = Field(min_length=8)
    guid: str | None = Field(default=None, max_length=32)
    # The iPod's "Play Counts" file: merged in memory so play counts and podcast
    # bookmarks are current (they only reach the iTunesDB at a sync).
    playcounts: str | None = None
    playcounts_at: str | None = None   # when the iPod last wrote that file (ISO 8601)


@router.post("/api/ipod/read")
def read(req: ReadRequest, request: Request):
    """The tracks on the iPod, and whether the database signature matches the GUID.

    Without a GUID the signature is tried against my registered iPods; the one
    that matches comes back as `guid_found`."""
    json_only(request)
    data = _decode(req.db, "db")
    db = _parse(data)
    active: set[int] = set()
    fresh: dict[int, int] = {}
    if req.playcounts:
        pc = _decode(req.playcounts, "playcounts")
        active = Editor.playcount_activity(pc, len(db.tracks))
        fresh = Editor.playcount_ratings(pc, db.tracks)
        Editor(db).merge_playcounts(pc)
    guid = _guid(req.guid)
    guid_found = None if guid else _guid_by_signature(data, request)
    tracks = []
    have = library_keys()
    mine = _my_ratings(request)
    redo = _old_conversions(db)
    for n, t in enumerate(db.tracks):
        s = t.summary()
        key = song_key(t.text(ARTIST), t.text(TITLE))
        tracks.append({"id": s["id"], "dbid": s["dbid"], "title": s["title"], "artist": s["artist"],
                       "album": s["album"], "albumartist": t.text(ALBUMARTIST), "genre": s["genre"],
                       "track_nr": s["track_nr"], "cd_nr": s["cd_nr"],
                       "kind": _kind(t.mediatype), "size": s["size"],
                       "length_ms": s["length_ms"], "ipod_path": s["path"],
                       "key": key, "in_library": key in have, "rating": s["rating"],
                       "md_rating": mine.get(key, 0),  # what the signed-in user gave the song here
                       "play_count": u32(t.header, 0x50), "bookmark_ms": u32(t.header, 0x6C),
                       "reencode": redo.get(n),  # library path, when this is a copy from the earlier AAC encoder
                       "active": n in active,  # played on the iPod since the last sync
                       "rating_new": n in fresh,  # rated on the iPod since the last sync
                       "podcast_url": s["podcast_url"], "podcast_rss": s["podcast_rss"]})
    log.info("iPod read: %d tracks, %d rated (%d of them in this library), %d rated on the iPod since the last sync",
             len(tracks), sum(1 for t in tracks if t["rating"]), sum(1 for t in tracks if t["rating"] and t["in_library"]), len(fresh))
    try:
        # episode_id on the podcast tracks of podcasts the iPod's owner (or I) follow here
        who = podcastipod.listener(normal_guid(req.guid) if req.guid else guid_found, current_user(request))
        podcastipod.annotate(tracks, who)
    except Exception as exc:
        log.warning("could not match iPod podcasts to episodes: %s", exc)
    # Podcasts added before the flag4 fix are invisible in the iPod's Podcasts menu
    # until the database is written again; the browser forces a write when > 0.
    unflagged = sum(1 for t in db.tracks if t.mediatype & MEDIA_PODCAST and len(t.header) > 0xA7 and t.header[0xA7] != 1)
    return {"count": len(tracks), "hash_ok": hash58.verify(data, guid) if guid else (True if guid_found else None),
            "guid_found": guid_found, "tracks": tracks,
            "playlists": user_playlists(db), "podcast_fix": unflagged}


# --------------------------------------------------------------------------- plan + files

def _plays_as_is(file: Path) -> bool:
    """MP3 and AAC play on every iPod; FLAC, ALAC, Ogg, Opus, WMA... are converted (to MP3)."""
    ext = file.suffix.lower()
    if ext == ".mp3":
        return True
    if ext in (".m4a", ".mp4", ".aac"):
        try:
            info = mutagen.File(file).info
            return "alac" not in str(getattr(info, "codec", "")).lower()
        except Exception:
            return False
    return False


def _track_rows(paths: list[str]) -> dict[str, dict]:
    """Library path -> its row in the tracks table (tags, length, bitrate, size...);
    paths that are not in the library are absent."""
    rows = fetch_all("""SELECT path, title, artist, albumartist, album, genre, genres, date, tracknumber, discnumber,
                               length_s, bitrate_kbps, sample_rate, size_bytes, ext
                        FROM tracks WHERE path = ANY(%(p)s)""", {"p": paths})
    return {r["path"]: r for r in rows}


class PlanRequest(BaseModel):
    """Body of POST /api/ipod/plan: the library paths to put on the iPod."""
    paths: list[str] = Field(min_length=1, max_length=5000)


@router.post("/api/ipod/plan")
def plan(req: PlanRequest, request: Request):
    """What each library path becomes on the iPod (paths not in the library are left out)."""
    json_only(request)
    rows = _track_rows(req.paths)
    items = []
    for path in dict.fromkeys(req.paths):
        r = rows.get(path)
        if not r:
            continue
        as_is = _plays_as_is(safe_path(path))
        items.append({"path": path, "title": r["title"] or Path(path).stem, "artist": r["artist"] or "",
                      "album": r["album"] or "", "length_ms": int((r["length_s"] or 0) * 1000),
                      "ext": "mp3" if not as_is or path.lower().endswith(".mp3") else "m4a", "convert": not as_is,
                      "size": r["size_bytes"] or 0, "key": song_key(r["artist"], r["title"] or Path(path).stem)})
    return {"items": items}


def _prune() -> None:
    """Delete converted copies from the cache, least recently used first, until
    it is within the iPod cache size (setting ipod_cache_mb). The AAC copies of the earlier encoder (.m4a)
    are never served again and go at once."""
    for old in IPOD_DIR.glob("*.m4a"):
        old.unlink(missing_ok=True)
    files = sorted((p.stat().st_atime, p.stat().st_size, p) for p in IPOD_DIR.glob("*.mp3"))
    total = sum(f[1] for f in files)
    limit = settings.get("ipod_cache_mb") * 1024 * 1024
    for _, size, p in files:
        if total <= limit:
            return
        p.unlink(missing_ok=True)
        total -= size


def ipod_copy(file: Path) -> Path:
    """MP3 version of a file the iPod cannot play, made once and cached by path,
    size and mtime.

    MP3 from LAME, not AAC: the copies FFmpeg's own AAC encoder made played with
    a crackling noise at regular intervals on an iPod nano (3rd generation),
    while every MP3 plays cleanly there."""
    st = file.stat()
    bitrate = settings.get("ipod_bitrate")
    key = hashlib.sha1(f"{file}:{st.st_size}:{st.st_mtime_ns}:mp3:{bitrate}".encode()).hexdigest()
    target = IPOD_DIR / f"{key}.mp3"
    if target.exists():
        os.utime(target)
        return target
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        if target.exists():
            return target
        IPOD_DIR.mkdir(parents=True, exist_ok=True)
        tmp = IPOD_DIR / f"{key}.{os.getpid()}.tmp.mp3"
        # 44.1 kHz stereo MP3 at a constant bitrate, with the tags and cover kept; the iPod cannot play hi-res.
        audio = ["-c:a", "libmp3lame", "-b:a", bitrate, "-ar", "44100", "-ac", "2", "-id3v2_version", "3", "-write_id3v1", "0"]
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(file), "-map", "0:a:0", "-map", "0:v?",
               *audio, "-c:v", "copy", "-disposition:v", "attached_pic", str(tmp)]
        try:
            subprocess.run(cmd, check=True, timeout=600, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            # Some cover streams do not fit in an MP3: try again without art.
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(file), "-map", "0:a:0", "-vn", *audio, str(tmp)]
            try:
                subprocess.run(cmd, check=True, timeout=600, capture_output=True)
            except (OSError, subprocess.SubprocessError) as err:
                tmp.unlink(missing_ok=True)
                log.warning("MP3 conversion failed for %s: %s", file, err)
                raise HTTPException(500, "Could not convert this file for the iPod.")
        os.replace(tmp, target)
    _prune()
    return target


@router.get("/api/ipod/file")
def ipod_file(path: str = Query(min_length=1, max_length=4096)):
    """The bytes to copy onto the iPod for one library track."""
    file = safe_path(path)
    if _plays_as_is(file):
        ext = "mp3" if file.suffix.lower() == ".mp3" else "m4a"
        out = file
    else:
        ext, out = "mp3", ipod_copy(file)
    return FileResponse(out, media_type="audio/mpeg" if ext == "mp3" else "audio/mp4",
                        headers={"X-Ipod-Ext": ext, "Cache-Control": "no-store",
                                 "Access-Control-Expose-Headers": "X-Ipod-Ext"})


# --------------------------------------------------------------------------- write

def _int(text: str | None) -> tuple[int, int]:
    """"3/12" -> (3, 12)."""
    m = re.match(r"\s*(\d+)(?:\s*/\s*(\d+))?", text or "")
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def _new_track(add: "AddItem", r: dict) -> NewTrack:
    """NewTrack for a library file copied to the iPod, with the tags of its
    library row `r`. When the copy was converted (its extension differs from
    the library file's) it gets the MP3 copy's bitrate and 44.1 kHz. A Various
    Artists album artist (names.is_va) marks it as a compilation track."""
    ext = add.ipod_path.rsplit(".", 1)[-1].lower()
    converted = not add.path.lower().endswith(f".{ext}")
    nr, total = _int(r["tracknumber"])
    cd, cds = _int(r["discnumber"])
    year = re.match(r"\s*((?:1[89]|20)\d\d)", r["date"] or "")
    va = is_va(r["albumartist"])
    return NewTrack(
        ipod_path=add.ipod_path, size=add.size, title=r["title"] or Path(add.path).stem,
        artist=r["artist"] or "", album=r["album"] or "", albumartist=r["albumartist"] or "",
        genre=next(iter(genres.labels(r["genres"])), ""), year=int(year.group(1)) if year else 0,
        track_nr=nr, tracks=total, cd_nr=cd, cds=cds, length_ms=int((r["length_s"] or 0) * 1000),
        bitrate=int(settings.get("ipod_bitrate").rstrip("k")) if converted else (r["bitrate_kbps"] or 0),
        samplerate=44100 if converted else (r["sample_rate"] or 44100),
        codec="mp3" if ext == "mp3" else "aac", compilation=va)


class AddItem(BaseModel):
    """A library track the browser has copied to the iPod: its library path,
    where the copy is on the iPod, and the copy's size in bytes."""
    path: str = Field(min_length=1, max_length=4096)
    ipod_path: str = Field(min_length=1, max_length=64)
    size: int = Field(gt=0, lt=4 * 1024 ** 3)


class EpisodeItem(BaseModel):
    """A podcast episode copied to the iPod (see podcastipod.py)."""
    episode_id: int
    ipod_path: str = Field(min_length=1, max_length=64)
    size: int = Field(gt=0, lt=4 * 1024 ** 3)


class TrackState(BaseModel):
    """A listening position to push onto a track already on the iPod (see podcastipod.decide)."""
    id: int
    bookmark_ms: int = Field(default=0, ge=0)
    played: bool = False


class WriteRequest(BaseModel):
    """Body of POST /api/ipod/write: the iTunesDB, the iPod's GUID and everything
    one sync changes (tracks and episodes added, track ids removed, playlists,
    listening positions, the Play Counts file to merge)."""
    db: str = Field(min_length=8)
    guid: str = Field(min_length=16, max_length=32)
    add: list[AddItem] = Field(default_factory=list, max_length=5000)
    remove: list[int] = Field(default_factory=list, max_length=20000)
    playcounts: str | None = None
    # Music Dash playlists to (re)write, and iPod playlist ids to drop (see ipodplaylists.py).
    playlists: list[ipodplaylists.PlaylistSync] = Field(default_factory=list, max_length=500)
    drop_playlist_ids: list[str] = Field(default_factory=list, max_length=500)
    episodes: list[EpisodeItem] = Field(default_factory=list, max_length=500)
    states: list[TrackState] = Field(default_factory=list, max_length=5000)
    playcounts_at: str | None = None   # when the iPod last wrote the Play Counts file


@router.post("/api/ipod/write")
def write(req: WriteRequest, request: Request):
    """Apply one sync to the iPod's database and return it signed for this iPod."""
    json_only(request)
    guid = _own_guid(req.guid, request)
    ipod = normal_guid(req.guid)   # the same GUID as text: which iPod the podcast marks below are for
    who = podcastipod.listener(ipod, current_user(request))   # whose podcast state this sync uses
    db = _parse(_decode(req.db, "db"))
    for a in [*req.add, *req.episodes]:
        if not IPOD_PATH.match(a.ipod_path):
            raise HTTPException(400, f"Bad iPod path: {a.ipod_path}")
    ep_rows = podcastipod.episode_rows([e.episode_id for e in req.episodes], who) if req.episodes else {}
    if any(e.episode_id not in ep_rows for e in req.episodes):
        raise HTTPException(400, "Unknown podcast episode.")
    rows = _track_rows([a.path for a in req.add])
    missing = [a.path for a in req.add if a.path not in rows]
    if missing:
        raise HTTPException(400, f"Not in the library: {missing[0]}")
    if db.dataset(1) is None:
        raise HTTPException(400, "The iTunesDB has no track list.")
    ed = Editor(db)
    fresh: set[int] = set()   # positions whose rating changed on the iPod since the last sync
    merged = 0
    heard = 0
    if req.playcounts:
        counts = _decode(req.playcounts, "playcounts")
        fresh = set(Editor.playcount_ratings(counts, db.tracks))
        heard = _add_plays(db, counts, who, _when(req.playcounts_at))
        merged = ed.merge_playcounts(counts)
    before = {t.id for t in db.tracks}
    gone_dbids = [f"{t.dbid:016x}" for t in db.tracks if t.id in set(req.remove)]
    removed = ed.remove(set(req.remove)) if req.remove else 0
    removed_ids = sorted(before - {t.id for t in db.tracks})
    podcastipod.mark_removed(gone_dbids, who, ipod)   # the Podcasts page stops showing them as on the iPod
    dbid_of = {t.id: f"{t.dbid:016x}" for t in db.tracks}
    pushed = sum(ed.set_state(s.id, s.bookmark_ms, s.played) for s in req.states)
    podcastipod.confirm_pushed(ipod, [(dbid_of[s.id], 0 if s.played else max(0, s.bookmark_ms), s.played)
                                      for s in req.states if s.id in dbid_of])
    added = ed.add([_new_track(a, rows[a.path]) for a in req.add])
    ep_added = ed.add([podcastipod.new_track(ep_rows[e.episode_id], e.ipod_path, e.size) for e in req.episodes])
    lists = ipodplaylists.apply(ed, req.playlists, req.drop_playlist_ids, [(a.path, t) for a, t in zip(req.add, added)])
    fixed = ed.fix_podcast_flags()
    rated = _push_ratings(db, request, fresh, _when(req.playcounts_at))
    ed.rebuild_master()
    out = bytearray(db.to_bytes())
    hash58.sign(out, guid)
    log.info("iPod sync: %d added, %d removed, %d play counts merged (%d plays into this library), "
             "%d positions pushed, %d podcasts flagged, %d ratings pushed",
             len(added), removed, merged, heard, pushed, fixed, rated)
    # removed_ids: the browser deletes only the files of tracks that really left the database.
    return {"db": base64.b64encode(bytes(out)).decode(), "removed": removed, "removed_ids": removed_ids,
            "pushed": pushed, "playcounts": merged, "podcast_fix": fixed, "ratings": rated,
            "added": [{"path": a.path, "id": t.id} for a, t in zip(req.add, added)], "playlists": lists,
            "episodes": _episodes_added(req.episodes, ep_added, who, ipod)}


def _add_plays(db: ITunesDB, counts: bytes, uid: int, file_at: datetime | None) -> int:
    """Count the songs played on the iPod since the last sync as plays of user
    `uid` (the iPod's owner) here, matched to the library by artist + title.
    Podcasts keep their own state and are left out. A song without a last-played
    time gets the Play Counts file's time, so a second run finds it again."""
    from .ipodplaylistimport import paths_for_keys  # imported here: that module imports this one
    heard = Editor.playcount_plays(counts, len(db.tracks))
    songs = {n: song_key(db.tracks[n].text(ARTIST), db.tracks[n].text(TITLE)) for n in heard
             if _kind(db.tracks[n].mediatype) == "music"}
    if not songs:
        return 0
    paths = paths_for_keys(list(set(songs.values())))
    fallback = file_at or datetime.now(timezone.utc)
    items = []
    for n, key in songs.items():
        if key in paths:
            plays, last = heard[n]
            at = (datetime.fromtimestamp(last - MAC_EPOCH - db.tz_offset, timezone.utc)
                  if last > MAC_EPOCH else fallback)
            items.append((paths[key], plays, at))
    try:
        return plays_api.add_ipod_plays(uid, items)
    except Exception:   # noqa: BLE001 - a failed count must not fail the sync
        log.exception("could not add the iPod's plays")
        return 0


def _when(iso: str | None):
    """An ISO 8601 time from the browser as an aware datetime, or None."""
    if not iso:
        return None
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _my_ratings(request: Request) -> dict[str, tuple[int, datetime]]:
    """song_key -> (stars, when it was set) of every song the signed-in user rated here."""
    user = current_user(request)
    if not user:
        return {}
    rows = fetch_all(
        """SELECT t.path, t.artist, t.primary_artist, t.title, r.rating, r.updated_at
           FROM ratings r JOIN tracks t ON t.path = r.path WHERE r.user_id = %(uid)s""", {"uid": user["id"]})
    by_key: dict[str, tuple[int, datetime]] = {}
    for r in rows:
        for k in row_keys(r):
            by_key[k] = (r["rating"], r["updated_at"])
    return by_key


def _push_ratings(db: ITunesDB, request: Request, fresh: set[int], ipod_at) -> int:
    """Put the ratings the signed-in user gave here onto the matching iPod songs
    (artist + title). The server's rating wins, except for a song whose rating
    was changed on the iPod since the last sync (`fresh`) and later than the
    rating here (`ipod_at`, the Play Counts file time): that one keeps the
    iPod's, and comes into the server at the next read. A song unrated here
    keeps the iPod's rating."""
    by_key = _my_ratings(request)
    if not by_key:
        return 0
    n = 0
    for pos, t in enumerate(db.tracks):
        if len(t.header) <= 0x1F or t.mediatype & MEDIA_PODCAST:
            continue
        found = by_key.get(song_key(t.text(ARTIST), t.text(TITLE)))
        if not found:
            continue
        stars, set_at = found
        if pos in fresh and (ipod_at is None or set_at is None or ipod_at > set_at):
            continue   # the iPod's change is the newer one
        if t.header[0x1F] != stars * 20:
            t.header[0x1F] = stars * 20
            n += 1
    return n


def _episodes_added(items: list[EpisodeItem], tracks: list, uid: int, ipod: str) -> list[dict]:
    """Episode id -> new iPod track id; remembered in user `uid`'s episode state and
    for the iPod with GUID `ipod` (the next read confirms)."""
    pairs = [(e.episode_id, f"{t.dbid:016x}") for e, t in zip(items, tracks)]
    if pairs:
        podcastipod.mark_added(pairs, uid, ipod)
    return [{"episode_id": e.episode_id, "id": t.id} for e, t in zip(items, tracks)]


# --------------------------------------------------------------------------- iPod -> library

@router.post("/api/ipod/upload", dependencies=[Depends(require_admin)])
async def upload(request: Request, title: str = Query(min_length=1, max_length=300),
                 artist: str = Query("", max_length=300), album: str = Query("", max_length=300),
                 albumartist: str = Query("", max_length=300), track: int = Query(0, ge=0, le=999),
                 disc: int = Query(0, ge=0, le=99), ext: str = Query(pattern="^(mp3|m4a)$")):
    """Copy one song from the iPod into this library ("Add to this MD").

    The browser sends the file body; it lands where upload_target() says (see
    there), and gets the tags the iPod listed when the file itself has none.
    Never overwrites: an existing file of the same name counts as already there.
    """
    if not may_sort():
        raise HTTPException(403, refusal("Adding files", "allow_sort"))
    # A custom header forces a CORS preflight, which this app never grants.
    if request.headers.get("x-md-upload") != "1":
        raise HTTPException(415, "Missing upload header.")
    rel, tags = upload_target(title, artist, album, albumartist, track, disc, ext)
    target = MUSIC_ROOT / rel
    if not sorter._inside(target.parent):
        raise HTTPException(400, "Bad target.")
    if target.exists():
        return {"path": rel, "status": "already"}
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.upload")
    size = 0
    try:
        with open(tmp, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > 2 * 1024 ** 3:
                    raise HTTPException(413, "File too large.")
                fh.write(chunk)
        if size < 1024:
            raise HTTPException(400, "Empty file.")
        tag_if_untagged(tmp, tags)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    global _keys
    _keys = (0.0, set())
    log.info("added from iPod: %s (%d bytes)", rel, size)
    return {"path": rel, "status": "added", "size": size}


# "Compilation - NN - Artist - Title": the title iTunes gives an untagged rip of a compilation.
COMPILATION_TITLE = re.compile(r"^(?P<album>.+?)\s*-\s*(?P<nr>\d{1,3})\s*-\s*(?P<artist>.+?)\s*-\s+(?P<title>.+)$")
ARTIST_TITLE = re.compile(r"^(?P<artist>.+?)\s+-\s+(?P<title>.+)$")


def upload_target(title: str, artist: str, album: str, albumartist: str, track: int, disc: int, ext: str) -> tuple[str, dict]:
    """(library path, tags) for a song copied from the iPod.

    Tagged songs land in <Artist>/<Album>/"NN - Title.ext", a various-artists
    album under Various Artists, a song without an album in <Artist>/Mix/.
    An untagged rip has only a title made from its file name: "Absolute Music 28
    - 13 - Tommy Tee - Crossing borders" becomes Various Artists/Absolute Music
    28/"13 - Tommy Tee - Crossing borders.mp3" with the tags filled in, and
    "Artist - Title" becomes <Artist>/Mix/"Artist - Title.ext"."""
    if not norm(artist) and not norm(album):
        m = COMPILATION_TITLE.match(title.strip())
        if m:
            album, artist, title, track = m.group("album").strip(), m.group("artist").strip(), m.group("title").strip(), int(m.group("nr"))
            albumartist = sorter.VA
        else:
            m = ARTIST_TITLE.match(title.strip())
            if m:
                artist, title = m.group("artist").strip(), m.group("title").strip()
    who = albumartist if norm(albumartist) and not is_va(albumartist) else artist
    va = is_va(albumartist) and norm(album)
    if va:
        # A numbered series with its own folder in the library collects its editions there.
        folder = sorter.series_home(album, sorter._library_folder) or sorter.VA
    else:
        folder = sorter._artist_folder_name(sorter.primary(who) or who or "Unknown Artist")
    if norm(album):
        name = (f"{disc}-" if disc > 1 else "") + (f"{track:02d} - " if track else "") + (f"{artist} - {title}" if va and artist else title)
        rel = f"{folder}/{sorter.clean_name(album)}/{sorter.clean_name(name)}.{ext}"
    else:
        rel = f"{folder}/{sorter.MIX_DIR}/{sorter.clean_name(f'{artist} - {title}' if artist else title)}.{ext}"
    tags = {"title": title, "artist": artist, "album": album, "albumartist": albumartist,
            "tracknumber": str(track) if track else "", "discnumber": str(disc) if disc else ""}
    return rel, {k: v for k, v in tags.items() if v}


def tag_if_untagged(path: Path, tags: dict) -> bool:
    """Write `tags` into the file when it has no title and no artist of its own.
    A copy from the iPod is a fresh file, so writing to it touches nothing else."""
    try:
        f = mutagen.File(path, easy=True)
        if f is None:
            return False
        if f.get("title") or f.get("artist"):
            return False
        if f.tags is None:
            f.add_tags()
        for k, v in tags.items():
            f[k] = v
        f.save()
        return True
    except Exception as exc:
        log.warning("could not tag %s: %s", path, exc)
        return False
