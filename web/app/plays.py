"""Plays from the web player.

  POST /api/plays          {path}   the signed-in user listened to this song
  GET  /api/plays/recent   ?n=8     my latest played albums (the start page's row)
  POST /api/plays/counts   {paths}  how often I played each of these songs (the Plays column)
  GET  /api/plays/top      ?n=50    my most played songs (Library stats)

The web player sends this once per song, after half of it (or four minutes)
has been heard, the rule Last.fm uses. The plays table is the one music apps
fill through Subsonic `scrobble`, so "most played" and "recently played" in
the apps count listening in the browser too. A second post for the same song
within MIN_GAP_SECONDS is ignored (a double send, not a second listen).

An iPod sync adds the plays counted on the iPod since the last sync
(add_ipod_plays, called from ipodsync.write), for the iPod's owner.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_user
from .db import execute_write, fetch_all, fetch_one
from .sqlparts import TRACK_COLUMNS
from .guards import json_only

router = APIRouter()

MIN_GAP_SECONDS = 30


class Play(BaseModel):
    """Body of POST /api/plays: the library path of the song that was heard."""
    path: str = Field(min_length=1, max_length=4096)


@router.post("/api/plays")
def record(body: Play, request: Request, user: dict = Depends(require_user)):
    """Count one play of a library song for me. 404 for a path that is not in the library."""
    json_only(request)
    if not fetch_one("SELECT 1 FROM tracks WHERE path = %(p)s", {"p": body.path}):
        raise HTTPException(404, "Track not found")
    added = execute_write(
        """INSERT INTO plays (user_id, path)
           SELECT %(uid)s, %(p)s
           WHERE NOT EXISTS (SELECT 1 FROM plays WHERE user_id = %(uid)s AND path = %(p)s
                             AND played_at > now() - make_interval(secs => %(gap)s))""",
        {"uid": user["id"], "p": body.path, "gap": MIN_GAP_SECONDS})
    return {"recorded": bool(added)}


# My albums by when I last played a song of them, newest first, from my last
# LATEST_PLAYS plays only (index plays_user_latest), so a long history costs
# nothing. Loose singles (album folder "Mix") make one entry per artist;
# first_path gives a Mix entry its cover.
LATEST_PLAYS = 500
RECENT_SQL = f"""
    WITH latest AS (SELECT path, played_at FROM plays WHERE user_id = %(uid)s
                    ORDER BY played_at DESC LIMIT {LATEST_PLAYS})
    SELECT t.folder_artist AS artist, t.album_dir AS dir,
           mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')) AS album,
           max(p.played_at) AS played, min(t.path) AS first_path
    FROM latest p JOIN tracks t ON t.path = p.path
    WHERE t.album_dir <> ''
    GROUP BY 1, 2 ORDER BY played DESC LIMIT %(n)s"""


@router.get("/api/plays/recent")
def recent(n: int = 8, user: dict = Depends(require_user)):
    """The albums I played last (with the time of the last play), newest first."""
    return fetch_all(RECENT_SQL, {"uid": user["id"], "n": max(1, min(n, 40))})


class Paths(BaseModel):
    """Body of POST /api/plays/counts: the library paths of the songs a list shows."""
    paths: list[str] = Field(max_length=5000)


@router.post("/api/plays/counts")
def counts(body: Paths, request: Request, user: dict = Depends(require_user)):
    """{counts: {path: n}} of the given songs I played at least once (index plays_user_path)."""
    json_only(request)
    if not body.paths:
        return {"counts": {}}
    rows = fetch_all("""SELECT path, count(*) AS n FROM plays
                        WHERE user_id = %(uid)s AND path = ANY(%(p)s) GROUP BY path""",
                     {"uid": user["id"], "p": body.paths})
    return {"counts": {r["path"]: r["n"] for r in rows}}


# My songs by how often I played them, then by the last play. The top list is
# cut before the join, so the track columns are worked out for those rows only
# (660 -> 70 ms for 60,000 plays); the spare rows cover songs gone from the
# library, which drop out in the join.
TOP_SPARE = 50
TOP_SQL = f"""
    WITH c AS (SELECT path, count(*) AS plays, max(played_at) AS last_played
               FROM plays WHERE user_id = %(uid)s GROUP BY path
               ORDER BY plays DESC, last_played DESC LIMIT %(n)s + {TOP_SPARE})
    SELECT {TRACK_COLUMNS}, c.plays, c.last_played
    FROM c JOIN tracks t ON t.path = c.path
    ORDER BY c.plays DESC, c.last_played DESC LIMIT %(n)s"""


@router.get("/api/plays/top")
def top(n: int = 50, user: dict = Depends(require_user)):
    """My most played songs (track rows plus plays and last_played), most played first."""
    return fetch_all(TOP_SQL, {"uid": user["id"], "n": max(1, min(n, 200))})


# Most plays one iPod song can bring in one sync: a higher count is a broken file.
MAX_IPOD_PLAYS = 500


def add_ipod_plays(uid: int, items: list[tuple[str, int, datetime]]) -> int:
    """Add plays counted on an iPod: (library path, plays, last played) per song,
    `plays` rows at the last-played time. Safe to run twice for the same Play
    Counts file (a sync that failed after the server's part): a song that
    already has a play at exactly that time is left out. Returns rows added."""
    items = [(p, min(n, MAX_IPOD_PLAYS), at) for p, n, at in items if n > 0]
    if not items:
        return 0
    return execute_write(
        """INSERT INTO plays (user_id, path, played_at)
           SELECT %(uid)s, x.path, x.at
           FROM unnest(%(paths)s::text[], %(ns)s::int[], %(ats)s::timestamptz[]) AS x(path, n, at)
           CROSS JOIN LATERAL generate_series(1, x.n)
           WHERE EXISTS (SELECT 1 FROM tracks t WHERE t.path = x.path)
             AND NOT EXISTS (SELECT 1 FROM plays p WHERE p.user_id = %(uid)s
                             AND p.path = x.path AND p.played_at = x.at)""",
        {"uid": uid, "paths": [i[0] for i in items], "ns": [i[1] for i in items], "ats": [i[2] for i in items]})
