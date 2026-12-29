"""Turn one audio file into a `tracks` row.

Field for field the same as the original load_musicdb.py `read()`: tags via
mutagen's "easy" interface (first value, stripped), audio properties, size and
mtime. Text values have tabs/newlines collapsed to a space (the old loader did
this for its TSV) and NUL bytes removed (Postgres text cannot hold them).
"""
import datetime
import logging
import os
import re

import mutagen
from mutagen.easyid3 import EasyID3
from mutagen.easymp4 import EasyMP4Tags

from .normalize import norm, primary

log = logging.getLogger(__name__)

# The organiser stores the original album and album artist in these custom tags.
for _key in ("origalbum", "origalbumartist"):
    EasyID3.RegisterTXXXKey(_key, _key.upper())
    EasyMP4Tags.RegisterFreeformKey(_key, _key.upper())

# Column order of the rows this module produces (and the indexer writes).
FIELDS = ("path", "folder_artist", "album_dir", "filename", "ext", "artist", "albumartist",
          "album", "title", "tracknumber", "discnumber", "date", "genre", "origalbum",
          "origalbumartist", "primary_artist", "norm_artist", "norm_title", "length_s",
          "bitrate_kbps", "sample_rate", "bits_per_sample", "channels", "size_bytes", "mtime")

_CONTROL = re.compile(r"[\t\r\n]+")


def clean(value) -> str:
    """Text as the old TSV loader stored it: tabs/newlines folded to one space."""
    if value is None:
        return ""
    return _CONTROL.sub(" ", str(value)).replace("\x00", "")


def mtime_utc(st: os.stat_result) -> datetime.datetime:
    """File modification time as an aware UTC datetime."""
    return datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc)


def path_columns(rel: str) -> dict:
    """Columns that depend only on the path (used for rows and for moved files)."""
    parts = rel.split("/")
    return {"path": clean(rel), "folder_artist": clean(parts[0]),
            "album_dir": clean(parts[1]) if len(parts) >= 3 else "", "filename": clean(parts[-1])}


def _open(path: str):
    """The file opened with mutagen's "easy" interface; None when mutagen cannot read it."""
    try:
        return mutagen.File(path, easy=True)
    except Exception as exc:  # unreadable or corrupt file: keep the row, without tags
        log.debug("cannot read tags of %s: %s", path, exc)
        return None


def read_row(root: str, rel: str, st: os.stat_result) -> tuple:
    """Build the row for library-relative path `rel` (stat result `st`)."""
    f = _open(os.path.join(root, rel))

    def tag(key: str) -> str:
        """First value of tag `key`, cleaned and stripped; "" when the file has no such tag."""
        if f is None or f.tags is None:
            return ""
        try:
            return clean((f.get(key) or [""])[0]).strip()
        except Exception:
            return ""

    info = getattr(f, "info", None)
    artist = tag("artist") or tag("albumartist")
    prim = primary(artist)
    row = {
        **path_columns(rel),
        "ext": os.path.splitext(rel)[1].lower().lstrip("."),
        "artist": tag("artist"), "albumartist": tag("albumartist"), "album": tag("album"),
        "title": tag("title"), "tracknumber": tag("tracknumber"), "discnumber": tag("discnumber"),
        "date": tag("date"), "genre": tag("genre"), "origalbum": tag("origalbum"),
        "origalbumartist": tag("origalbumartist"), "primary_artist": prim,
        "norm_artist": norm(prim), "norm_title": norm(tag("title")),
        "length_s": round(getattr(info, "length", 0) or 0, 2),
        "bitrate_kbps": (getattr(info, "bitrate", 0) or 0) // 1000,
        "sample_rate": getattr(info, "sample_rate", 0) or 0,
        "bits_per_sample": getattr(info, "bits_per_sample", 0) or 0,
        "channels": getattr(info, "channels", 0) or 0,
        "size_bytes": st.st_size,
        "mtime": mtime_utc(st),
    }
    return tuple(row[k] for k in FIELDS)
