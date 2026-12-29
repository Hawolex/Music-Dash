"""Normal (user) playlists in an iTunesDB: create, replace and drop.

A playlist lives twice in the database: once in mhsd 2 and once in mhsd 3
(where only the podcast playlist differs), so every change here is applied to
both. A playlist is an mhyp header, an mhod 1 (title), the playlist view
preferences iTunes writes (mhod 100, and 102 when present), then one mhip per
song, each followed by an mhod 100 holding its position.

Only playlists named by their 64-bit id are touched. The master playlist, the
podcast playlist and smart playlists are never changed or removed, so lists
made in iTunes or by another Music Dash server stay as they are. Which ids
belong to which Music Dash list is kept by the browser on the iPod
(iPod_Control/iTunes/musicdash-playlists.json), not here.

Layouts follow libgpod src/itdb_itunesdb.c write_playlist / mk_mhyp / mk_mhip
(LGPL-2.1+; layouts only, no code copied) and what iTunes itself writes.
"""
from __future__ import annotations

import random
import struct
from typing import TYPE_CHECKING

from .itunesdb import PLAYLIST_PREFS, TITLE, Dataset, Playlist, mhod_position, mhod_string, mhod_type

if TYPE_CHECKING:
    from .itunesdb import Editor

PLAYLIST_DATASETS = (2, 3)
SMART_MHODS = (50, 51)       # smart playlist prefs / rules
SETTINGS_MHOD = 102          # playlist settings blob iTunes 7+ writes
SORT_MANUAL = 1              # mhyp sort order: as listed
MHYP_LEN = 184               # header length iTunes writes


def playlist_id(p: Playlist) -> int:
    """The persistent 64-bit playlist id (mhyp 0x1C)."""
    return struct.unpack_from("<Q", p.header, 0x1C)[0]


def is_user_playlist(p: Playlist) -> bool:
    """A plain playlist: not the master, not the podcast list, not smart."""
    return not p.is_master and not p.is_podcast and not any(mhod_type(m) in SMART_MHODS for m in p.mhods)


def _template(ds: Dataset) -> tuple[bytes, list[bytes]]:
    """Header bytes and view-preference mhods to copy for a new playlist.

    Taken from an existing plain playlist when there is one (so the layout is
    whatever this iTunes wrote), else from the master playlist.
    """
    src = next((p for p in ds.playlists if is_user_playlist(p)), None) or ds.playlists[0]
    prefs = [m for m in src.mhods if mhod_type(m) in (PLAYLIST_PREFS, SETTINGS_MHOD)]
    return bytes(src.header), prefs


def _header(template: bytes, pid: int, stamp: int) -> bytearray:
    """mhyp for a visible, manually sorted playlist with id `pid`."""
    head = bytearray(max(len(template), MHYP_LEN))
    head[:0x30] = template[:0x30]
    head[0:4] = b"mhyp"
    struct.pack_into("<I", head, 4, len(head))
    head[0x14:0x18] = b"\0\0\0\0"                     # type 0 (not master), flags 0
    struct.pack_into("<I", head, 0x18, stamp)
    struct.pack_into("<Q", head, 0x1C, pid)
    struct.pack_into("<I", head, 0x24, 0)
    struct.pack_into("<HH", head, 0x28, 1, 0)        # one string mhod, not a podcast list
    struct.pack_into("<I", head, 0x2C, SORT_MANUAL)
    return head                                       # 0x30.. stays zero, as libgpod writes it


def _items(ed: "Editor", track_ids: list[int], stamp: int) -> list[bytes]:
    """One mhip per track id, in the order given, each with its position mhod (0, 1, 2...)."""
    return [ed._mhip(0, ed._new_id(), tid, stamp, 0, mhod_position(pos)) for pos, tid in enumerate(track_ids)]


def _find(ds: Dataset, pid: int) -> Playlist | None:
    """The playlist with 64-bit id `pid` in this dataset, or None."""
    return next((p for p in ds.playlists if playlist_id(p) == pid), None)


def _new_pid(ed: "Editor") -> int:
    """A random playlist id (odd, below 2^63) that no playlist in the database has."""
    used = {playlist_id(p) for d in ed.db.datasets for p in d.playlists}
    while True:
        pid = random.getrandbits(63) | 1
        if pid not in used:
            return pid


def set_playlist(ed: "Editor", name: str, track_ids: list[int], pid: int | None = None) -> int:
    """Create or replace the plain playlist `pid` (a new id when None) in mhsd 2 and 3.

    Track ids that are not on the iPod are left out. If `pid` names the master,
    podcast or a smart playlist, a new playlist (with a new id) is made instead.
    Returns the playlist's id.
    """
    on_ipod = {t.id for t in ed.db.tracks}
    ids = [tid for tid in track_ids if tid in on_ipod]
    if pid:
        clash = [p for kind in PLAYLIST_DATASETS if (d := ed.db.dataset(kind)) for p in d.playlists
                 if playlist_id(p) == pid and not is_user_playlist(p)]
        if clash:
            pid = None
    pid = pid or _new_pid(ed)
    stamp = ed.db.mac_now()
    for kind in PLAYLIST_DATASETS:
        ds = ed.db.dataset(kind)
        if ds is None or not ds.playlists:
            continue
        title = mhod_string(TITLE, name)
        p = _find(ds, pid)
        if p is not None:
            p.mhods = [title] + [m for m in p.mhods if mhod_type(m) != TITLE]
            p.items = _items(ed, ids, stamp)
            struct.pack_into("<I", p.header, 0x18, stamp)
        else:
            template, prefs = _template(ds)
            ds.playlists.append(Playlist(_header(template, pid, stamp), [title] + prefs, _items(ed, ids, stamp)))
    return pid


def drop_playlists(ed: "Editor", pids: set[int]) -> int:
    """Remove the plain playlists with these ids from mhsd 2 and 3; returns how many lists went."""
    gone = set()
    for kind in PLAYLIST_DATASETS:
        ds = ed.db.dataset(kind)
        if ds is None:
            continue
        keep = []
        for p in ds.playlists:
            if playlist_id(p) in pids and is_user_playlist(p):
                gone.add(playlist_id(p))
            else:
                keep.append(p)
        ds.playlists = keep
    return len(gone)


def user_playlists(db) -> list[dict]:
    """Plain playlists of mhsd 2 (id as 16 hex digits, name, song count, track ids in order), for the UI."""
    ds = db.dataset(2)
    return [{"id": f"{playlist_id(p):016x}", "name": p.name, "count": len(p.track_ids()), "track_ids": p.track_ids()}
            for p in (ds.playlists if ds else []) if is_user_playlist(p)]
