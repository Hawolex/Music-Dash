"""Pictures kept in the cache volume, keyed by tags instead of by folder:
album art for loose singles, a song's own release cover, and artist pictures.

When a compilation is split into each artist's Mix folder, its folder cover
would be lost and the tracks would share a folder with unrelated songs. So
album art is kept here under the album it belongs to:

  key = normalised album + "|" + normalised artist

where the artist part is empty for compilations (Various Artists), so every
track of "Boombox 90s" finds the same picture wherever it now lives.

Two more kinds live in the same folder: the cover of one song's own release
(key "track|artist|title") and an artist's picture (key "artist|name").

All pictures get here from coverfetch.py, which looks them up online: "Find
covers" for a list of songs, "Find cover" on the artist page, and in the
background after the Sort page splits an album. covers.py reads them.
"""
import hashlib
import os
import re
from pathlib import Path

from .config import CACHE_DIR
from .names import is_va, norm

ROOT = CACHE_DIR / "albumart"

# Album tags that name no release: singles filed under an
# artist's "Mix" folder carry the album tag "Mix". A picture stored under such a
# name would be handed to every loose single in the library (2,900 Mix folders
# once all showed one unrelated sleeve), so these never get or find album art.
NOT_AN_ALBUM = {"mix"}


def real_album(album: str | None) -> bool:
    """Whether an album tag names an actual release (not empty, not a placeholder like "Mix")."""
    key = norm(album)
    return bool(key) and key not in NOT_AN_ALBUM


def _file(album: str, artist: str) -> Path:
    """Where an album's picture is stored: a hash of the key from the module docstring
    (a Various Artists credit counts as no artist), fanned out by its first two characters."""
    digest = hashlib.sha1(f"{norm(album)}|{'' if is_va(artist) else norm(artist)}".encode()).hexdigest()
    return ROOT / digest[:2] / f"{digest}.jpg"


def save(album: str, artist: str, data: bytes) -> None:
    """Store the picture for an album ("" or Various Artists as artist = a compilation).
    Does nothing for a placeholder album tag such as "Mix" (NOT_AN_ALBUM)."""
    if not real_album(album) or not data:
        return
    target = _file(album, artist)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


def find(album: str | None, albumartist: str | None, artist: str | None) -> Path | None:
    """The stored picture for a track: by album artist, then track artist, then as a compilation.
    None for a placeholder album tag such as "Mix" (NOT_AN_ALBUM)."""
    if not real_album(album):
        return None
    for who in (albumartist, artist, ""):
        if who is None or (who and (is_va(who) or not norm(who))):
            continue
        f = _file(album, who)
        if f.exists():
            return f
    return None


# Songs whose album has no art (or no album tag): the cover of the song's own
# release, keyed by artist + title.

def _track_file(artist: str, title: str) -> Path:
    """Where one song's picture is stored: a hash of normalised artist + title."""
    digest = hashlib.sha1(f"track|{norm(artist)}|{norm(title)}".encode()).hexdigest()
    return ROOT / digest[:2] / f"{digest}.jpg"


def save_track(artist: str, title: str, data: bytes) -> None:
    """Store the picture of one song's own release. Does nothing without an artist, a title or data."""
    if not norm(artist) or not norm(title) or not data:
        return
    target = _track_file(artist, title)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


def find_track(artist: str | None, title: str | None) -> Path | None:
    """The picture stored for this song (artist + title), or None."""
    if not norm(artist) or not norm(title):
        return None
    f = _track_file(artist, title)
    return f if f.exists() else None


# Artist pictures (the artist page image, and the last resort for their songs).

def _artist_file(artist: str) -> Path:
    """Where an artist's picture is stored: a hash of the normalised name."""
    digest = hashlib.sha1(f"artist|{norm(artist)}".encode()).hexdigest()
    return ROOT / digest[:2] / f"{digest}.jpg"


def save_artist(artist: str, data: bytes) -> None:
    """Store an artist's picture. Does nothing without a name or data."""
    if not norm(artist) or not data:
        return
    target = _artist_file(artist)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


def find_artist(artist: str | None) -> Path | None:
    """The picture stored for this artist, or None."""
    if not norm(artist):
        return None
    f = _artist_file(artist)
    return f if f.exists() else None
