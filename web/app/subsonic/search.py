"""Search: artists, albums and songs matching a query (search3 and search2).

A query matches an artist folder name, an album's title, folder or artist
folder (case-insensitive substring), or songs that have every word of it in their
title, artist or album, as the web search finds them. An empty query means "all"
(some clients fetch the whole library that way), bounded by the counts. search3
returns the id3 shapes, search2 the legacy directory shapes.
"""
from .. import artistindex
from ..db import fetch_all
from ..search import _escape_like, _relevance_hits, build_filters
from ..sqlparts import by_name
from . import albumlist
from .catalog import album_tree, artist_tree
from .lists import _directory_album, _int
from .models import SONG_COLUMNS, song_tree


def _artists(uid: int, text: str, count: int, offset: int) -> list[dict]:
    """Artists whose folder name contains `text` (all for ""), as <artist> nodes."""
    stars = artistindex.stars(uid)
    found = artistindex.matching(text)[offset:offset + count]
    return [artist_tree({"name": a["name"], "albums": a["albums"], "starred_at": stars.get(a["name"])}) for a in found]


def _albums(uid: int, text: str, count: int, offset: int) -> list[dict]:
    """Albums whose title, folder or artist folder contains `text` (all for ""), as <album> nodes."""
    return [album_tree(r) for r in albumlist.search_rows(uid, text, count, offset)]


def _songs(uid: int, text: str, count: int, offset: int) -> list[dict]:
    """Songs matching every word of `text` (all for ""), as <song> nodes.

    First the page's paths: for a search in the web search's relevance order (an
    artist named with a song or album first, then what starts with the text), for
    "" in folder order (index tracks_by_folder; apps that copy the whole library page
    through it). Then the full rows of just that page: the star and rating look-ups
    never run for the rows the offset skips.
    """
    if text:
        paths = _relevant_paths(uid, text, count, offset)
    else:
        paths = [r["path"] for r in fetch_all(
            f"""SELECT t.path FROM tracks t
                ORDER BY {by_name('t.folder_artist')}, {by_name('t.album_dir')}, t.mtime, t.path
                LIMIT %(lim)s OFFSET %(off)s""", {"lim": count, "off": offset})]
    if not paths:
        return []
    rows = {r["path"]: r for r in fetch_all(
        f"SELECT {SONG_COLUMNS} FROM tracks t WHERE t.path = ANY(%(paths)s)", {"uid": uid, "paths": paths})}
    return [song_tree(rows[p]) for p in paths if p in rows]


def _relevant_paths(uid: int, text: str, count: int, offset: int) -> list[str]:
    """One page of song paths for `text`, words in any order, as the web search
    finds and orders them: "linkin park numb" is Linkin Park's Numb first. A fixed
    order for the same text, so an app can page through it."""
    where, params = build_filters(q=text, ext="", lossless=False, hires=False, min_bitrate=None,
                                  sample_rate=None, artist="", album="", genre="", year_from=None,
                                  year_to=None, len_min=None, len_max=None, kind="all")
    params.update(uid=uid, exact=text, prefix=_escape_like(text) + "%", limit=count, offset=offset)
    return [h["path"] for h in _relevance_hits(where, params)]


def _results(uid: int, params) -> tuple[list[dict], list[dict], list[dict]]:
    """(artists, albums, songs) for the request's query and count/offset parameters."""
    text = (params.get("query") or "").strip()
    if text == '""':  # some apps send two quotes for "everything"
        text = ""
    def num(name: str, default: int) -> int:
        """A count or offset parameter; never below 0 (a negative one would slice from the end)."""
        return max(0, _int(params, name, default))

    artists = _artists(uid, text, num("artistCount", 20), num("artistOffset", 0))
    albums = _albums(uid, text, num("albumCount", 20), num("albumOffset", 0))
    songs = _songs(uid, text, num("songCount", 20), num("songOffset", 0))
    return artists, albums, songs


def search3(params, user) -> dict:
    """Search, id3 shapes."""
    artists, albums, songs = _results(user["id"], params)
    return {"searchResult3": {"artist": artists, "album": albums, "song": songs}}


def search2(params, user) -> dict:
    """Search, legacy directory shapes."""
    artists, albums, songs = _results(user["id"], params)
    return {"searchResult2": {"artist": artists, "album": [_directory_album(a) for a in albums], "song": songs}}
