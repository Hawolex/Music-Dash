"""Song lyrics: from the file itself, else downloaded from LRCLIB and kept.

Where lyrics come from, in order:
  1. the file's own tags: ID3 USLT/SYLT (MP3), LYRICS / UNSYNCEDLYRICS
     (FLAC, Ogg), ©lyr (MP4/M4A);
  2. the `lyrics` table, filled from LRCLIB (https://lrclib.net), a free
     lyrics database with time-synced lines and no API key. A song is looked up
     there once; a miss is remembered too and tried again after MISS_DAYS.

Lyrics are fetched when an app asks for them, and ahead of time when a song is
streamed (prefetch), so they are usually there by the time the app shows the
lyrics screen. Prefetching runs on one background thread with a small queue,
so a long playlist never floods LRCLIB.

Synced lyrics are LRC text ("[01:02.50] line"); parse_lrc turns them into
(milliseconds, line) pairs for the OpenSubsonic structured-lyrics answer.
"""
import json
import logging
import queue
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import mutagen

from . import settings
from .db import fetch_one, write_tx
from .names import norm

log = logging.getLogger("musicweb.lyrics")

LRCLIB = "https://lrclib.net/api"
# LRCLIB asks clients to say who they are.
UA = "MusicDash/1.0 (self-hosted music library; https://lrclib.net)"
TIMEOUT = 8          # seconds for one LRCLIB request
MISS_DAYS = 30       # a song not found is looked up again after this long
DURATION_SLACK = 3   # seconds a search hit may differ from our file's length

LRC_LINE = re.compile(r"^\s*((?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\])+)(.*)$")
LRC_STAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


# --------------------------------------------------------------------------- LRC

def is_synced(text: str | None) -> bool:
    """Whether a lyrics text is LRC (has [mm:ss] time stamps on its lines)."""
    return bool(text) and sum(1 for line in text.splitlines() if LRC_LINE.match(line)) >= 2


def parse_lrc(text: str) -> list[tuple[int, str]]:
    """LRC text as (start ms, line) pairs in time order. A line with several stamps
    appears once per stamp; lines without a stamp (tags like [ar:...]) are dropped."""
    out = []
    for line in (text or "").splitlines():
        m = LRC_LINE.match(line)
        if not m:
            continue
        words = m.group(2).strip()
        for mm, ss, frac in LRC_STAMP.findall(m.group(1)):
            ms = int(frac.ljust(3, "0")[:3]) if frac else 0
            out.append(((int(mm) * 60 + int(ss)) * 1000 + ms, words))
    return sorted(out, key=lambda x: x[0])


def plain_from_lrc(text: str) -> str:
    """The words of LRC text without its time stamps."""
    return "\n".join(words for _, words in parse_lrc(text))


# --------------------------------------------------------------------------- from the file

def embedded(path: Path) -> tuple[str | None, str | None]:
    """(plain, synced) lyrics stored in the file's tags; (None, None) when there are none."""
    try:
        f = mutagen.File(path)
    except Exception:
        return None, None
    if not f or not f.tags:
        return None, None
    texts: list[str] = []
    tags = f.tags
    try:
        if hasattr(tags, "getall"):                      # ID3 (MP3)
            texts += [str(fr.text) for fr in tags.getall("USLT") if str(fr.text).strip()]
            for fr in tags.getall("SYLT"):               # synced frames: (text, ms) pairs
                lines = [f"[{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}]{t}" for t, ms in fr.text]
                if lines:
                    texts.append("\n".join(lines))
        else:                                            # Vorbis comments, MP4 atoms
            for key in ("LYRICS", "lyrics", "UNSYNCEDLYRICS", "unsyncedlyrics", "\xa9lyr"):
                value = tags.get(key)
                if value:
                    texts += [str(v) for v in (value if isinstance(value, list) else [value]) if str(v).strip()]
    except Exception as exc:   # a malformed tag is not worth failing over
        log.debug("lyrics tag unreadable in %s: %s", path, exc)
    synced = next((t for t in texts if is_synced(t)), None)
    plain = next((t for t in texts if not is_synced(t)), None) or (plain_from_lrc(synced) if synced else None)
    return plain, synced


# --------------------------------------------------------------------------- LRCLIB

def _get(endpoint: str, query: dict):
    """One LRCLIB request: parsed JSON, or None for 404. Other errors are raised."""
    url = f"{LRCLIB}/{endpoint}?" + urllib.parse.urlencode({k: v for k, v in query.items() if v not in (None, "")})
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def lrclib(artist: str, title: str, album: str | None, seconds: int | None) -> tuple[str | None, str | None] | None:
    """(plain, synced) from LRCLIB, (None, None) for a song it marks instrumental,
    or None when it has nothing. Exact match first (artist, title, album, length),
    then a search whose hit must have the same artist and title and about the same length."""
    hit = _get("get", {"artist_name": artist, "track_name": title, "album_name": album,
                       "duration": int(seconds) if seconds else None})
    if not hit:
        found = _get("search", {"artist_name": artist, "track_name": title}) or []
        for cand in found:
            if norm(cand.get("artistName")) != norm(artist) or norm(cand.get("trackName")) != norm(title):
                continue
            if seconds and cand.get("duration") and abs(cand["duration"] - seconds) > DURATION_SLACK:
                continue
            hit = cand
            break
    if not hit:
        return None
    if hit.get("instrumental"):
        return None, None
    plain, synced = hit.get("plainLyrics") or None, hit.get("syncedLyrics") or None
    if not plain and synced:
        plain = plain_from_lrc(synced)
    return (plain, synced) if (plain or synced) else None


# --------------------------------------------------------------------------- cache

def cached(artist: str, title: str) -> dict | None:
    """The stored LRCLIB answer for a song ({plain, synced, found, fresh}), or None when never looked up.
    `fresh` is False for a miss older than MISS_DAYS (worth asking again)."""
    return fetch_one(
        f"""SELECT plain, synced, found,
                   (found OR fetched_at > now() - interval '{MISS_DAYS} days') AS fresh
            FROM lyrics WHERE norm_artist = %(a)s AND norm_title = %(t)s""",
        {"a": norm(artist), "t": norm(title)})


def _store(artist: str, title: str, result) -> None:
    """Remember what LRCLIB said for a song (a miss too)."""
    plain, synced = result if result else (None, None)
    with write_tx() as conn:
        conn.execute(
            """INSERT INTO lyrics (norm_artist, norm_title, plain, synced, source, found, fetched_at)
               VALUES (%(a)s, %(t)s, %(p)s, %(s)s, 'lrclib', %(f)s, now())
               ON CONFLICT (norm_artist, norm_title) DO UPDATE
               SET plain = excluded.plain, synced = excluded.synced, found = excluded.found,
                   source = excluded.source, fetched_at = now()""",
            {"a": norm(artist), "t": norm(title), "p": plain, "s": synced, "f": result is not None})


def online(artist: str, title: str, album: str | None = None, seconds: int | None = None) -> tuple[str | None, str | None]:
    """(plain, synced) for a song from the cache, else from LRCLIB (and stored).
    (None, None) when there are none or LRCLIB cannot be reached."""
    if not norm(artist) or not norm(title):
        return None, None
    row = cached(artist, title)
    if row and row["fresh"]:
        return row["plain"], row["synced"]
    if not settings.online("lyrics"):   # switched off: only what is already stored
        return (row["plain"], row["synced"]) if row else (None, None)
    try:
        result = lrclib(artist, title, album, seconds)
    except Exception as exc:   # network trouble: not remembered, tried again next time
        log.info("LRCLIB lookup failed for %s - %s: %s", artist, title, exc)
        return (row["plain"], row["synced"]) if row else (None, None)
    _store(artist, title, result)
    return result if result else (None, None)


def for_track(row: dict, path: Path | None) -> tuple[str | None, str | None, str]:
    """(plain, synced, source) for a library track row (artist, title, album, length_s):
    the file's own lyrics first, else online. source is "file", "lrclib" or ""."""
    if path is not None:
        plain, synced = embedded(path)
        if plain or synced:
            return plain, synced, "file"
    plain, synced = online(row.get("artist") or "", row.get("title") or "", row.get("album"), row.get("length_s"))
    return plain, synced, ("lrclib" if (plain or synced) else "")


# --------------------------------------------------------------------------- prefetch

_queue: queue.Queue = queue.Queue(maxsize=200)
_worker: threading.Thread | None = None
_worker_guard = threading.Lock()


def _work() -> None:
    """Background thread: look up queued songs one at a time (a failure is only logged)."""
    while True:
        artist, title, album, seconds = _queue.get()
        try:
            online(artist, title, album, seconds)
        except Exception as exc:
            log.info("lyrics prefetch failed for %s - %s: %s", artist, title, exc)
        finally:
            _queue.task_done()


def prefetch(row: dict, path: Path | None) -> None:
    """Have the lyrics of a track ready before they are asked for: queue an LRCLIB lookup
    unless the file has its own or the cache already answers. Never blocks; a full queue drops it."""
    global _worker
    artist, title = row.get("artist") or "", row.get("title") or ""
    if not norm(artist) or not norm(title) or not settings.online("lyrics"):
        return
    try:
        row_c = cached(artist, title)
        if row_c and row_c["fresh"]:
            return
        if path is not None and any(embedded(path)):
            return
    except Exception:
        return
    with _worker_guard:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="lyrics-prefetch", daemon=True)
            _worker.start()
    try:
        _queue.put_nowait((artist, title, row.get("album"), row.get("length_s")))
    except queue.Full:
        pass
