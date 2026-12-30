"""Smart playlists: lists that fill themselves from rules.

A smart playlist is an ordinary row in `playlists` with `rules` set (a Rules
object as JSON). The server keeps its playlist_items filled from those rules,
so the web app, music apps, the iPod sync, sharing and M3U all see an ordinary
list; people only cannot add, remove or move its songs by hand.

Rules that are about one person (stars, ratings, plays) use the owner's: a list
"my 5 stars" shared with someone shows the owner's 5 stars.

When it fills (fill):
  - when it is made and when its rules change (smartlists.py);
  - when someone opens it and it is older than STALE (not for random order,
    which would reshuffle under them);
  - "Refresh" on the list page;
  - in the background (Refresher): every REFRESH_EVERY, a random-order list
    every REFRESH_RANDOM_EVERY (a new draw once a day).
A fill that gives the same songs in the same order writes nothing but `rules_at`,
so the iPod sync sees no change.
"""
import json
import logging
import threading
from datetime import timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .db import fetch_all, fetch_one, write_tx
from .search import MINE, RATING, STARRED, TIEBREAK
from .sqlparts import LOSSLESS, YEAR, by_name

log = logging.getLogger(__name__)

STALE = timedelta(minutes=2)               # an opened list older than this fills again first
REFRESH_EVERY = timedelta(hours=1)         # background fill
REFRESH_RANDOM_EVERY = timedelta(hours=24) # background fill of a random-order list: a new draw a day
TICK = 600                                 # seconds between background looks
MAX_SONGS = 1000
# One genre or artist folder; no NUL character (the rules are stored as jsonb, which refuses it).
Name = Annotated[str, Field(max_length=200, pattern=r"^[^\x00]*$")]


class Rules(BaseModel):
    """What a smart playlist holds. Every rule given must hold (AND); a list
    rule (genres, artists) holds when any of its values does (OR)."""
    model_config = ConfigDict(extra="forbid")

    genres: list[Name] = Field(default=[], max_length=20)       # any of these genres
    artists: list[Name] = Field(default=[], max_length=50)      # any of these artist folders
    year_from: int | None = Field(default=None, ge=0, le=3000)
    year_to: int | None = Field(default=None, ge=0, le=3000)
    min_rating: int | None = Field(default=None, ge=1, le=5)   # the owner's rating, at least
    starred: bool = False                                      # the owner's favourites only
    added_days: int | None = Field(default=None, ge=1, le=3650)  # added in the last N days
    # Played by the owner in the last `played_days` days, not in them (or never), or never at all.
    played: Literal["any", "played", "not_played", "never"] = "any"
    played_days: int = Field(default=30, ge=1, le=3650)
    lossless: bool = False
    kind: Literal["all", "album", "mix"] = "all"
    sort: Literal["random", "most_played", "last_played", "added", "year", "artist", "rating"] = "random"
    limit: int = Field(default=100, ge=1, le=MAX_SONGS)


def parse(value) -> Rules | None:
    """The Rules stored on a playlist row (jsonb: a dict, or text), or None for an ordinary list."""
    if value is None:
        return None
    return Rules.model_validate(json.loads(value) if isinstance(value, str) else value)


def _plays_join(rules: Rules) -> str:
    """The owner's plays per song, joined as `pl` (n, last) when a rule or the order
    needs them. With "played in the last N days" only those days count, so
    "most played" then means most played in them."""
    if rules.played != "played" and rules.sort not in ("most_played", "last_played"):
        return ""
    window = "AND played_at >= now() - make_interval(days => %(pdays)s)" if rules.played == "played" else ""
    kind = "JOIN" if rules.played == "played" else "LEFT JOIN"
    return f"""{kind} (SELECT path, count(*) AS n, max(played_at) AS last FROM plays
                      WHERE user_id = %(uid)s {window} GROUP BY path) pl ON pl.path = t.path"""


def _from_where(rules: Rules, uid: int) -> tuple[str, dict]:
    """`FROM tracks t ... WHERE ...` for the songs the rules hold, and its parameters."""
    where, params = [], {"uid": uid, "pdays": rules.played_days}
    genres = [g.strip() for g in rules.genres if g.strip()]
    if genres:
        params["genres"] = genres
        # Any of the genres; served by the GIN index on tracks.genres.
        where.append("t.genres && ARRAY(SELECT md_genre_key(g) FROM unnest(%(genres)s::text[]) g)")
    artists = [a for a in rules.artists if a.strip()]
    if artists:
        params["artists"] = artists
        where.append("t.folder_artist = ANY(%(artists)s)")
    if rules.year_from is not None:
        params["yf"] = rules.year_from
        where.append(f"{YEAR} >= %(yf)s")
    if rules.year_to is not None:
        params["yt"] = rules.year_to
        where.append(f"{YEAR} <= %(yt)s")
    if rules.min_rating:
        params["minr"] = rules.min_rating
        where.append(f"COALESCE({RATING}, 0) >= %(minr)s")
    if rules.starred:
        where.append(STARRED)
    if rules.added_days:
        params["adays"] = rules.added_days
        where.append("t.mtime >= now() - make_interval(days => %(adays)s)")
    if rules.played == "not_played":
        where.append("""NOT EXISTS (SELECT 1 FROM plays x WHERE x.user_id = %(uid)s AND x.path = t.path
                                    AND x.played_at >= now() - make_interval(days => %(pdays)s))""")
    elif rules.played == "never":
        where.append("NOT EXISTS (SELECT 1 FROM plays x WHERE x.user_id = %(uid)s AND x.path = t.path)")
    if rules.lossless:
        where.append(LOSSLESS)
    if rules.kind == "mix":
        where.append("t.album_dir = 'Mix'")
    elif rules.kind == "album":
        where.append("t.album_dir <> 'Mix'")
    mine = MINE if (rules.min_rating or rules.starred or rules.sort == "rating") else ""
    return f"FROM tracks t {mine} {_plays_join(rules)} WHERE {' AND '.join(where) or 'TRUE'}", params


# The order of the songs, by Rules.sort; the tiebreak keeps it the same between fills.
ORDERS = {
    "random": "random()",
    "most_played": f"coalesce(pl.n, 0) DESC, pl.last DESC NULLS LAST, {TIEBREAK}",
    "last_played": f"pl.last DESC NULLS LAST, {TIEBREAK}",
    "added": f"t.mtime DESC NULLS LAST, {TIEBREAK}",
    "year": f"{YEAR} DESC NULLS LAST, {TIEBREAK}",
    "artist": f"{by_name('t.folder_artist')}, {by_name('t.album_dir')}, t.path",
    "rating": f"COALESCE({RATING}, 0) DESC, random()",
}


def songs(conn, rules: Rules, uid: int) -> list[str]:
    """The paths the rules give for this owner, in order, at most rules.limit."""
    sql, params = _from_where(rules, uid)
    params["limit"] = rules.limit
    return [r["path"] for r in conn.execute(
        f"SELECT t.path {sql} ORDER BY {ORDERS[rules.sort]} LIMIT %(limit)s", params).fetchall()]


def preview(rules: Rules, uid: int) -> dict:
    """What the rules would give: how many songs match in all, how many the list
    holds (the limit), their length, and the first few, for the rule editor."""
    sql, params = _from_where(rules, uid)
    params["limit"] = rules.limit
    total = fetch_one(f"SELECT count(*) AS n {sql}", params)["n"]
    rows = fetch_all(
        f"""SELECT t.path, t.length_s, COALESCE(NULLIF(t.title, ''), t.filename) AS title,
                   COALESCE(NULLIF(t.artist, ''), t.folder_artist) AS artist
            {sql} ORDER BY {ORDERS[rules.sort]} LIMIT %(limit)s""", params)
    return {"matches": total, "songs": len(rows), "seconds": sum(r["length_s"] or 0 for r in rows),
            "sample": [{"title": r["title"], "artist": r["artist"]} for r in rows[:6]]}


def fill(conn, pid: int, rules: Rules, uid: int) -> bool:
    """Fill playlist `pid` from its rules inside the caller's transaction.
    Writes the items (and updated_at) only when the songs or their order
    changed; always stamps rules_at. True when the songs changed."""
    paths = songs(conn, rules, uid)
    old = [r["ref"] for r in conn.execute(
        "SELECT ref FROM playlist_items WHERE playlist_id = %(id)s ORDER BY position", {"id": pid}).fetchall()]
    changed = paths != old
    if changed:
        conn.execute("DELETE FROM playlist_items WHERE playlist_id = %(id)s", {"id": pid})
        conn.execute(
            """INSERT INTO playlist_items (playlist_id, position, ref, norm_artist, norm_title)
               SELECT %(id)s, o.n - 1, t.path, t.norm_artist, t.norm_title
               FROM unnest(%(paths)s::text[]) WITH ORDINALITY o(path, n) JOIN tracks t ON t.path = o.path""",
            {"id": pid, "paths": paths})
    conn.execute(f"UPDATE playlists SET rules_at = now(){', updated_at = now()' if changed else ''} WHERE id = %(id)s",
                 {"id": pid})
    return changed


def refresh(pid: int, older_than: timedelta | None = None) -> bool:
    """Fill a smart playlist now, or only when it last filled more than
    `older_than` ago. Another worker filling the same list at this moment wins
    (SKIP LOCKED): this one then does nothing. True when the songs changed."""
    with write_tx() as conn:
        row = conn.execute(
            """SELECT user_id, rules, rules_at, rules_at IS NULL OR rules_at < now() - %(age)s AS due
               FROM playlists WHERE id = %(id)s AND rules IS NOT NULL FOR UPDATE SKIP LOCKED""",
            {"id": pid, "age": older_than or timedelta(0)}).fetchone()
        if not row or (older_than is not None and not row["due"]):
            return False
        return fill(conn, pid, parse(row["rules"]), row["user_id"])


def refresh_if_stale(head: dict) -> bool:
    """Before showing a smart list: fill it when it is older than STALE (random
    order excepted, so it does not reshuffle while someone looks at it)."""
    rules = parse(head.get("rules"))
    if rules is None or rules.sort == "random":
        return False
    return refresh(head["id"], older_than=STALE)


def refresh_due() -> int:
    """Background: fill every smart list whose last fill is too old. How many changed."""
    due = fetch_all(
        """SELECT id FROM playlists WHERE rules IS NOT NULL AND (rules_at IS NULL OR rules_at < now() -
               CASE WHEN rules->>'sort' = 'random' THEN %(rnd)s ELSE %(every)s END::interval)
           ORDER BY rules_at NULLS FIRST LIMIT 200""",
        {"rnd": REFRESH_RANDOM_EVERY, "every": REFRESH_EVERY})
    changed = 0
    for r in due:
        try:
            # Re-checked under the row lock: skipped when the other worker has just filled it.
            changed += refresh(r["id"], older_than=timedelta(minutes=5))
        except Exception as err:   # one bad list must not stop the others
            log.info("smart playlist %s not filled: %s", r["id"], err)
    return changed


class Refresher:
    """The background thread of one web worker: every TICK seconds, fill the
    smart lists that are due. Both workers run one; SKIP LOCKED and the age
    check keep a list from being filled twice."""

    def __init__(self) -> None:
        """Not started yet; start() runs the thread."""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the thread (once)."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="smart-lists", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Ask the thread to end; it stops at its next tick."""
        self._stop.set()

    def _run(self) -> None:
        """After a short wait (let the worker finish starting), fill what is due
        every TICK seconds until stopped."""
        if self._stop.wait(30):
            return
        while True:
            try:
                refresh_due()
            except Exception as err:   # the DB being away must not end the thread
                log.info("smart playlists skipped: %s", err)
            if self._stop.wait(TICK):
                return


refresher = Refresher()
