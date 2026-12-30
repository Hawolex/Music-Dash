"""Media bytes: stream a song or episode, download it, fetch cover art.

These return the bytes themselves, not a Subsonic envelope, so they are the
"raw" handlers (the router returns their Response as it is). Streaming and
download reuse the web player's serve_audio (range requests, ALAC->FLAC); a
stream request with `maxBitRate` or `format` gets an MP3 copy at that rate
when the file is lossless or above it (stream.wants_mp3), while download
always sends the original. A podcast episode ("e<id>") streams its downloaded
file. Starting a song also queues its lyrics for download (lyrics.prefetch),
so they are ready when the app shows them.

Cover art reuses the web cover pipeline, keyed off the song, album or artist
the id points at: a song gets the cover the web player shows for it, an album
its folder cover or else the first of its songs' own covers (covers.album_cover),
a podcast or episode the podcast's artwork, and anything without art a JPEG
placeholder (apps cannot draw the site's SVG).
"""
import hashlib

from fastapi import HTTPException, Request
from fastapi.responses import Response

from .. import lyrics, podcasts, podcastsapi
from ..covers import CACHE_HEADERS, SIZES, cached, cover_response, placeholder_jpeg
from ..db import fetch_one
from ..paths import safe_path
from ..sqlparts import TRACK_COLUMNS
from ..stream import serve_audio
from . import ids
from .respond import ERR_MISSING_PARAM, ERR_NOT_FOUND, error
from .numbers import to_int


def _int(params, key: str) -> int:
    """A numeric parameter (0 when missing or not a number)."""
    return to_int(params.get(key) or 0)


def _episode_file(token: str, request: Request, params, user: dict) -> Response:
    """A podcast episode's downloaded file (Range supported), or a Subsonic error
    (also for a podcast the user does not follow)."""
    number = ids.number(ids.EPISODE, token)
    try:
        return podcastsapi.episode_file(number, request, user)
    except HTTPException as exc:
        return error(ERR_NOT_FOUND, str(exc.detail), params)


def _prefetch_lyrics(path: str, request: Request) -> None:
    """Queue the song's lyrics for download when playback starts (not on every seek)."""
    if request.method != "GET" or request.headers.get("range", "bytes=0-").strip() not in ("bytes=0-", ""):
        return
    try:
        row = fetch_one(f"SELECT {TRACK_COLUMNS} FROM tracks t WHERE t.path = %(p)s", {"p": path})
        if row:
            lyrics.prefetch(row, safe_path(path))
    except Exception:   # lyrics are a nicety; never let them stop the music
        pass


def stream(params, user, request: Request) -> Response:
    """Stream the song or episode named by `id` (range requests supported). A song is
    sent as an MP3 copy when `maxBitRate` / `format` ask for less than the file."""
    token = params.get("id") or ""
    if ids.kind_of(token) == ids.EPISODE:
        return _episode_file(token, request, params, user)
    path = ids.song_path(token)
    if not path:
        return error(ERR_MISSING_PARAM, "Required parameter 'id' is missing or not a song.", params)
    response = serve_audio(path, request, max_kbps=_int(params, "maxBitRate"), fmt=params.get("format"),
                           exact_length=(params.get("estimateContentLength") or "").lower() == "true")
    _prefetch_lyrics(path, request)
    return response


def download(params, user, request: Request) -> Response:
    """Download the song or episode named by `id`, as the original file."""
    token = params.get("id") or ""
    if ids.kind_of(token) == ids.EPISODE:
        return _episode_file(token, request, params, user)
    path = ids.song_path(token)
    if not path:
        return error(ERR_MISSING_PARAM, "Required parameter 'id' is missing or not a song.", params)
    return serve_audio(path, request, attachment=True)


def _podcast_cover(request: Request, podcast_id: int, size: int) -> Response:
    """A podcast's artwork resized to a JPEG (the placeholder record when it has none)."""
    size = min(SIZES, key=lambda s: abs(s - size))
    art = podcasts.cover_path(podcast_id)
    data = None
    if art.is_file():
        data = cached(f"pod:{art}:{art.stat().st_mtime_ns}", size, art.read_bytes)
    if not data:
        row = fetch_one("SELECT title FROM podcasts WHERE id = %(id)s", {"id": podcast_id})
        return Response(placeholder_jpeg((row or {}).get("title") or "Podcast", size), media_type="image/jpeg",
                        headers={"Cache-Control": "no-cache", "X-Cover-Placeholder": "1"})
    etag = '"' + hashlib.sha1(data).hexdigest()[:20] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={**CACHE_HEADERS, "ETag": etag})
    return Response(data, media_type="image/jpeg", headers={**CACHE_HEADERS, "ETag": etag})


def _cover_size(params) -> int:
    """The requested cover size, defaulting to 320."""
    return to_int(params.get("size", 320), 320)


def get_cover_art(params, user, request: Request) -> Response:
    """Cover art for a song, album, artist, podcast or episode id (falls back to a placeholder)."""
    token = params.get("id") or ""
    size = _cover_size(params)
    kind = ids.kind_of(token)
    if kind == ids.SONG:
        path = ids.song_path(token)
        if path:
            return cover_response(request, track=path, size=size, raster=True)
    elif kind == ids.ALBUM:
        parts = ids.album_parts(token)
        if parts:
            return cover_response(request, album=f"{parts[0]}/{parts[1]}", size=size, raster=True)
    elif kind == ids.ARTIST:
        name = ids.artist_name(token)
        if name:
            return cover_response(request, artist=name, size=size, raster=True)
    elif kind == ids.PODCAST:
        number = ids.number(ids.PODCAST, token)
        if number is not None:
            return _podcast_cover(request, number, size)
    elif kind == ids.EPISODE:
        number = ids.number(ids.EPISODE, token)
        row = fetch_one("SELECT podcast_id FROM episodes WHERE id = %(id)s", {"id": number}) if number else None
        if row:
            return _podcast_cover(request, row["podcast_id"], size)
    return error(ERR_NOT_FOUND, "No cover for that id.", params)
