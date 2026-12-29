"""Genre names as shown: one spelling per genre.

tracks.genres holds each file's genre keys (md_genre_key in db/sql/schema.sql:
"Hip-Hop", "Hip Hop" and "HipHop" are all `hiphop`). The name shown for a key
is the spelling most files use. That map is read once and kept for
REFRESH_SECONDS, so a song list does not pay for it per row.
"""
import threading
import time

from .db import fetch_all

REFRESH_SECONDS = 600

_names: dict[str, str] = {}
_read_at = 0.0
_lock = threading.Lock()


def names() -> dict[str, str]:
    """Genre key -> its most common spelling, over the whole library."""
    global _names, _read_at
    if time.monotonic() - _read_at > REFRESH_SECONDS:
        with _lock:
            if time.monotonic() - _read_at > REFRESH_SECONDS:
                rows = fetch_all("""SELECT md_genre_key(label) AS key, mode() WITHIN GROUP (ORDER BY label) AS label
                                    FROM tracks t, unnest(md_genre_labels(t.genre)) AS label GROUP BY 1""")
                _names = {r["key"]: r["label"] for r in rows}
                _read_at = time.monotonic()
    return _names


def label(key: str) -> str:
    """The name shown for one genre key (the key itself for one not seen yet)."""
    return names().get(key, key)


def labels(keys) -> list[str]:
    """Names for a file's genre keys, in its own order."""
    return [label(k) for k in (keys or []) if k]

