"""Song ratings (1-5), per user. Separate from the star, which is "favourite".

  GET  /api/ratings/keys            {ratings: {path: 1..5}} for me
  POST /api/ratings                 {path, rating}  rating 0 clears
  POST /api/ratings/import          {items: [{artist, title, rating, overwrite?, changed_at?}], overwrite?}
                                    ratings read off an iPod, matched to library
                                    songs by artist + title (names.song_key)

Ratings are also written onto the iPod at a sync (ipodsync.write, through
_push_ratings): the rating given here wins and replaces the iPod's, except for
a song whose rating was changed on the iPod since the last sync and later than
the rating here. That one keeps the iPod's rating, which comes back here
through the import above (the iPod page calls it at every read, and from
"Import ratings"). A song that is not rated here keeps whatever the iPod has.
"""
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_user
from .db import execute_write, fetch_all
from .names import row_keys, song_key
from .guards import json_only

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/ratings/keys")
def keys(user: dict = Depends(require_user)):
    """Every rating I gave, as {path: stars}; the page loads this once instead of asking per track."""
    rows = fetch_all("SELECT path, rating FROM ratings WHERE user_id = %(uid)s", {"uid": user["id"]})
    return {"ratings": {r["path"]: r["rating"] for r in rows}}


class Rating(BaseModel):
    """Body of POST /api/ratings: a library path and 1-5 stars, or 0 to clear the rating."""
    path: str = Field(min_length=1, max_length=4096)
    rating: int = Field(ge=0, le=5)


def _set(uid: int, path: str, rating: int) -> None:
    """Store the user's rating of a path (insert, or update with a new updated_at); 0 deletes it."""
    if rating:
        execute_write(
            """INSERT INTO ratings (user_id, path, rating) VALUES (%(uid)s, %(p)s, %(r)s)
               ON CONFLICT (user_id, path) DO UPDATE SET rating = EXCLUDED.rating, updated_at = now()""",
            {"uid": uid, "p": path, "r": rating})
    else:
        execute_write("DELETE FROM ratings WHERE user_id = %(uid)s AND path = %(p)s", {"uid": uid, "p": path})


@router.post("/api/ratings")
def rate(body: Rating, request: Request, user: dict = Depends(require_user)):
    """Set or clear my rating of one track. 404 when rating a path that is not in the library."""
    json_only(request)
    if body.rating and not fetch_all("SELECT 1 FROM tracks WHERE path = %(p)s", {"p": body.path}):
        raise HTTPException(404, "Track not found")
    _set(user["id"], body.path, body.rating)
    return {"path": body.path, "rating": body.rating}



def _newer(iso: str | None, than) -> bool:
    """True when the iPod's change time (ISO 8601) is after the rating's time here; unknown times count as newer."""
    if not iso or than is None:
        return True
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)   # a time without a zone is read as UTC
    return when > than


class ImportItem(BaseModel):
    """One rated song read off an iPod, named by artist + title (it has no library path there)."""
    artist: str = Field(default="", max_length=1000)
    title: str = Field(default="", max_length=1000)
    rating: int = Field(ge=1, le=5)
    overwrite: bool = False   # this one replaces the rating here (changed on the iPod since the last sync)
    changed_at: str | None = None   # when the iPod made that change (ISO 8601); older than the rating here = kept


class ImportRequest(BaseModel):
    """Body of POST /api/ratings/import: the iPod's rated songs."""
    items: list[ImportItem] = Field(min_length=1, max_length=20000)
    overwrite: bool = False   # replace ratings this user already gave here


@router.post("/api/ratings/import")
def import_ratings(body: ImportRequest, request: Request, user: dict = Depends(require_user)):
    """Ratings from an iPod: matched to library songs by artist + title.

    A song I already rated differently here keeps my rating, unless the request
    says overwrite, or the item does and the iPod's change is the newer one
    (_newer). Returns how many were set, kept and not found in the library.
    """
    json_only(request)
    uid = user["id"]
    rows = fetch_all("SELECT path, artist, primary_artist, title FROM tracks")
    by_key: dict[str, str] = {}
    for r in rows:
        for k in row_keys(r):
            by_key.setdefault(k, r["path"])
    rows_mine = fetch_all("SELECT path, rating, updated_at FROM ratings WHERE user_id = %(uid)s", {"uid": uid})
    mine = {r["path"]: r["rating"] for r in rows_mine}
    mine_at = {r["path"]: r["updated_at"] for r in rows_mine}
    done = kept = unknown = 0
    samples: list[str] = []   # a few unmatched artist/title pairs, for the log
    for it in body.items:
        path = by_key.get(song_key(it.artist, it.title))
        if not path:
            unknown += 1
            if len(samples) < 5:
                samples.append(f"{it.artist!r} / {it.title!r}")
            continue
        if path in mine and mine[path] != it.rating and not (body.overwrite or (it.overwrite and _newer(it.changed_at, mine_at.get(path)))):
            kept += 1
            continue
        if mine.get(path) != it.rating:
            _set(uid, path, it.rating)
            mine[path] = it.rating
            done += 1
    log.info("ratings import for user %s: %d set, %d kept, %d unknown%s", uid, done, kept, unknown,
             f" (e.g. {'; '.join(samples)})" if samples else "")
    return {"set": done, "kept": kept, "unknown": unknown}
