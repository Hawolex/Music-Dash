"""Keep references to library files right when Music Dash moves the files.

Playlists, favourites, ratings and the "Add to iPod" queue all name a song by
its library path. When the Sort page moves a file, `relink` re-points those
references to the new path in the same breath and notes the move in
`path_moves`, so a reference the server cannot reach (the play queue a browser
remembers) can still be followed later with `follow`.

The rule itself is the SQL function `md_relink` in db/sql/schema.sql, which
the indexer calls as well for files moved by anything else (a script, a file
manager), so there is one definition of "what follows a moved file".

Without this a moved song could only be found again by its artist + title
tags, which fails for untagged files, and a rating (keyed by path alone) was
simply lost.
"""
import logging

from .db import execute_write, fetch_all

log = logging.getLogger("musicweb.relink")


def relink(moves: list[tuple[str, str]]) -> None:
    """Re-point every stored reference from each old library path to its new one.

    `moves` holds (old, new) paths relative to the library root. All of it
    happens in one transaction. A failure is logged and swallowed: the files
    have already moved, and the caller's job (sorting) must not fail over
    bookkeeping; songs with tags are still found by artist + title.
    """
    moves = [(old, new) for old, new in dict(moves).items() if old != new]
    if not moves:
        return
    try:
        execute_write("SELECT md_relink(%(old)s::text[], %(new)s::text[])",
                      {"old": [old for old, _new in moves], "new": [new for _old, new in moves]})
        log.info("relinked %d moved files", len(moves))
    except Exception:  # noqa: BLE001 - see the docstring: never fail the move itself
        log.exception("could not relink %d moved files", len(moves))


def follow(paths: list[str]) -> dict[str, str]:
    """Old path -> where that file is now, for the given paths that were moved here."""
    if not paths:
        return {}
    rows = fetch_all("SELECT old_path, new_path FROM path_moves WHERE old_path = ANY(%(p)s)", {"p": paths})
    return {r["old_path"]: r["new_path"] for r in rows}
