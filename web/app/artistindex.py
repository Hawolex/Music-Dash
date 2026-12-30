"""Every artist folder with its figures, kept in memory until the library changes.

The `artists` view groups all tracks (0.15 s on 55,000 tracks), and the artist
page, music apps' artist list, their search and their starred list all need the
whole of it. It is the same for every user, so it is worked out once (libcache).
Each artist carries its place in two name orders computed by Postgres, so names
sort exactly as in every other list (letters first: by_name):
  name_rank   by folder name
  index_rank  by folder name without a leading "The " (the music apps' A-Z index)
"""
import difflib

from . import libcache
from .db import fetch_all
from .sqlparts import by_name

INDEX_NAME = "regexp_replace(btrim(folder_artist), '^the (?=.)', '', 'i')"

SQL = f"""
SELECT folder_artist AS name, tracks, albums, gb,
       row_number() OVER (ORDER BY {by_name('folder_artist')}, folder_artist) AS name_rank,
       row_number() OVER (ORDER BY {by_name(INDEX_NAME)}, folder_artist) AS index_rank
FROM artists"""


def all_artists() -> list[dict]:
    """Every artist folder (name, tracks, albums, gb, name_rank, index_rank), by name."""
    return libcache.remember(("artist-index",), lambda: sorted(fetch_all(SQL), key=lambda r: r["name_rank"]))


def stars(uid: int) -> dict:
    """This user's artist stars: folder name -> time starred."""
    rows = fetch_all("SELECT ref, created_at FROM favorites WHERE user_id = %(uid)s AND kind = 'artist'", {"uid": uid})
    return {r["ref"]: r["created_at"] for r in rows}


def close_to(text: str, n: int = 3) -> list[str]:
    """Up to `n` artist names spelt nearly like `text` ("linkn park" -> Linkin Park),
    for a search that found nothing. 10-30 ms over 13,000 names (difflib)."""
    names: dict[str, str] = {}
    for a in all_artists():
        names.setdefault(a["name"].lower(), a["name"])
    return [names[k] for k in difflib.get_close_matches(text.strip().lower(), list(names), n=n, cutoff=0.8)]


def matching(text: str) -> list[dict]:
    """The artists whose folder name contains `text` (case ignored), by name. With
    two words or more, an artist named in full at the start or end of the text
    comes first: "linkin park numb" gives Linkin Park."""
    needle = text.strip().lower()
    words = needle.split()
    named = {" ".join(words[:i]) for i in range(1, len(words))} | {" ".join(words[i:]) for i in range(1, len(words))}
    first = [a for a in all_artists() if a["name"].lower() in named]
    return first + [a for a in all_artists() if needle in a["name"].lower() and a["name"].lower() not in named]
