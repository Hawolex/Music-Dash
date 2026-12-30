"""Changing things: star/unstar, set a rating, scrobble a play.

star and unstar take any mix of song, album and artist ids (in `id`, `albumId`
and `artistId`, each repeatable) and set the favourite the same way the web app
does. setRating rates a song 1-5 (0 clears).

scrobble with submission=true (the default) means "played to the end": a song
gets a row in `plays` (for Most played, Recently played and top songs), a
podcast episode is marked played for that user (as on the site and their iPod).
submission=false means "playing now": one row per user in `now_playing`, shown
by getNowPlaying for NOW_PLAYING_SECONDS (in the database, so every web worker
sees it).
"""
from datetime import datetime, timezone

from fastapi import HTTPException

from ..db import fetch_all, fetch_one, write_tx
from .podcasts import mark_played

from ..favorites import set_star
from ..ratings import _set as store_rating
from . import ids
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_FOUND


def _ref(token: str):
    """(kind, ref) for a Subsonic id, in the favourites vocabulary, or None when unreadable."""
    kind = ids.kind_of(token)
    if kind == ids.SONG:
        path = ids.song_path(token)
        return ("track", path) if path else None
    if kind == ids.ALBUM:
        parts = ids.album_parts(token)
        return ("album", f"{parts[0]}/{parts[1]}") if parts else None
    if kind == ids.ARTIST:
        name = ids.artist_name(token)
        return ("artist", name) if name else None
    return None


def _all_ids(params) -> list[str]:
    """Every id in a star/unstar request: `id`, `albumId` and `artistId` together."""
    return [*params.getlist("id"), *params.getlist("albumId"), *params.getlist("artistId")]


def _set_stars(uid: int, tokens: list[str], on: bool) -> None:
    """Star or unstar each id; ids that name nothing in the library are skipped."""
    for token in tokens:
        ref = _ref(token)
        if not ref:
            continue
        try:
            set_star(uid, ref[0], ref[1], on)
        except HTTPException:
            pass   # unknown id: leave it, the rest still apply


def star(params, user) -> dict:
    """Star songs, albums and/or artists."""
    _set_stars(user["id"], _all_ids(params), True)
    return {}


def unstar(params, user) -> dict:
    """Unstar songs, albums and/or artists."""
    _set_stars(user["id"], _all_ids(params), False)
    return {}


def set_rating(params, user) -> dict:
    """Rate a song 1-5 (0 clears). Only songs are rated here."""
    token = params.get("id")
    if not token:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing.")
    path = ids.song_path(token)
    if not path:
        raise ApiError(ERR_NOT_FOUND, "Only songs can be rated.")
    try:
        rating = max(0, min(int(params.get("rating", 0)), 5))
    except (TypeError, ValueError):
        rating = 0
    store_rating(user["id"], path, rating)
    return {}


NOW_PLAYING_SECONDS = 15 * 60


def _played_at(params, i: int) -> datetime:
    """When the i-th scrobbled id was played: its `time` (ms since 1970) or now."""
    times = params.getlist("time")
    try:
        return datetime.fromtimestamp(int(times[i]) / 1000, tz=timezone.utc)
    except (IndexError, TypeError, ValueError, OverflowError, OSError):
        return datetime.now(timezone.utc)


def scrobble(params, user) -> dict:
    """Record plays (submission=true, the default) or what is playing now (false)."""
    tokens = params.getlist("id")
    if not tokens:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing.")
    if (params.get("submission") or "true").lower() == "false":
        with write_tx() as conn:
            conn.execute("""INSERT INTO now_playing (user_id, item, player) VALUES (%(u)s, %(i)s, %(c)s)
                            ON CONFLICT (user_id) DO UPDATE
                            SET item = EXCLUDED.item, player = EXCLUDED.player, started_at = now()""",
                         {"u": user["id"], "i": tokens[-1][:200], "c": (params.get("c") or "")[:100] or None})
        return {}
    for i, token in enumerate(tokens):
        if ids.kind_of(token) == ids.EPISODE:
            number = ids.number(ids.EPISODE, token)
            if number is not None:
                mark_played(user["id"], number)
            continue
        path = ids.song_path(token)
        if not path or not fetch_one("SELECT 1 FROM tracks WHERE path = %(p)s", {"p": path}):
            continue
        with write_tx() as conn:
            conn.execute("INSERT INTO plays (user_id, path, played_at) VALUES (%(u)s, %(p)s, %(t)s)",
                         {"u": user["id"], "p": path, "t": _played_at(params, i)})
    return {}


def playing_now() -> list[tuple[str, str, str, int]]:
    """(Subsonic id, user name, player, minutes ago) of what each user is playing, recent ones only."""
    rows = fetch_all(
        """SELECT n.item, u.name, n.player,
                  floor(extract(epoch FROM now() - n.started_at) / 60)::int AS minutes
           FROM now_playing n JOIN users u ON u.id = n.user_id
           WHERE n.started_at > now() - make_interval(secs => %(s)s)
           ORDER BY n.started_at DESC""", {"s": NOW_PLAYING_SECONDS})
    return [(r["item"], r["name"], r["player"] or "", r["minutes"]) for r in rows]
