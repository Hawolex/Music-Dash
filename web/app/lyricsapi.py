"""GET /api/lyrics: the lyrics of a library song, for the "Lyrics" pane of the
Now playing page (static/js/views/nowplaying.js).

Same lookup as the music apps get (lyrics.for_track): the file's own lyrics
first, else LRCLIB, kept in the `lyrics` table. Time-synced lyrics come as
(ms, line) pairs so the page can follow the song; plain lyrics as lines.
"""
from fastapi import APIRouter, Depends, HTTPException, Query

from . import lyrics
from .auth import require_user
from .db import fetch_one
from .paths import safe_path

router = APIRouter()


@router.get("/api/lyrics")
def song_lyrics(path: str = Query(..., max_length=4096), user: dict = Depends(require_user)):
    """{source, synced: [{ms, text}], plain: [line]} for a library path; empty lists when none are found.
    source is "file" (the song's own tags), "lrclib" (downloaded) or "" (none)."""
    row = fetch_one("SELECT artist, title, album, length_s FROM tracks WHERE path = %(p)s", {"p": path})
    if not row:
        raise HTTPException(404, "That song is not in the library.")
    try:
        file = safe_path(path)
    except Exception:   # in the index but gone from disk: the downloaded lyrics may still do
        file = None
    plain, synced, source = lyrics.for_track(row, file)
    timed = [{"ms": ms, "text": words} for ms, words in lyrics.parse_lrc(synced)] if synced else []
    return {"source": source, "synced": timed, "plain": plain.splitlines() if plain else []}
