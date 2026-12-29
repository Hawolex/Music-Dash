"""Repair an iPod whose database and music files have drifted apart.

The iPod page checks, after every read, that each track's file exists and
that every file under Music/Fxx is in the database. When they disagree
(an interrupted or overlapping sync), the browser sends the ids of the tracks
whose file is missing and the files that no track refers to; this module
relinks a track to a stray file of exactly the same size (unique on the
iPod), drops the tracks that cannot be relinked, and answers which stray
files are left for the browser to delete.
"""

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .ipod import hash58
from .ipod.itunesdb import PATH, Editor, mhod_string, mhod_type, u32
from .ipodsync import IPOD_PATH, _decode, _own_guid, _parse
from .guards import json_only

router = APIRouter()


class Orphan(BaseModel):
    """A file under the iPod's Music folders that no track refers to: its iPod path and size in bytes."""
    path: str = Field(min_length=1, max_length=64)   # ":iPod_Control:Music:F10:ABCD.m4a"
    size: int = Field(ge=0)


class RepairRequest(BaseModel):
    """Body of POST /api/ipod/repair: the iTunesDB, the iPod's GUID, the ids of
    the tracks whose file is missing and the stray files found on the iPod."""
    db: str = Field(min_length=8)
    guid: str = Field(min_length=16, max_length=32)
    missing: list[int] = Field(default_factory=list, max_length=50000)   # track ids without a file
    orphans: list[Orphan] = Field(default_factory=list, max_length=50000)


def unique_by_size(orphans: list[Orphan]) -> dict[int, Orphan]:
    """Stray files whose size no other stray file has: the only safe relink key."""
    seen: dict[int, list[Orphan]] = {}
    for o in orphans:
        if IPOD_PATH.match(o.path):
            seen.setdefault(o.size, []).append(o)
    return {size: group[0] for size, group in seen.items() if len(group) == 1}


def relink(ed: Editor, missing: set[int], orphans: list[Orphan]) -> tuple[list[dict], list[int], set[str]]:
    """Point each file-less track at the stray file of its size; returns
    (relinked [{id, path}], ids to drop, paths of the stray files used)."""
    by_size = unique_by_size(orphans)
    relinked, drop, used = [], [], set()
    for t in ed.db.tracks:
        if t.id not in missing:
            continue
        match = by_size.pop(u32(t.header, 0x12C), None)
        if match is None:
            drop.append(t.id)
            continue
        t.mhods = [mhod_string(PATH, match.path) if mhod_type(m) == PATH else m for m in t.mhods]
        relinked.append({"id": t.id, "path": match.path})
        used.add(match.path)
    return relinked, drop, used


@router.post("/api/ipod/repair")
def repair(req: RepairRequest, request: Request):
    """Relink or drop tracks without a file; returns the signed database and the
    stray files that are still unreferenced (safe to delete)."""
    json_only(request)
    guid = _own_guid(req.guid, request)
    db = _parse(_decode(req.db, "db"))
    ed = Editor(db)
    relinked, drop, used = relink(ed, set(req.missing), req.orphans)
    dropped = ed.remove(set(drop)) if drop else 0
    ed.fix_podcast_flags()
    ed.rebuild_master()
    out = bytearray(db.to_bytes())
    hash58.sign(out, guid)
    leftover = [o.path for o in req.orphans if o.path not in used]
    import base64
    return {"db": base64.b64encode(bytes(out)).decode(), "relinked": relinked,
            "dropped": dropped, "delete": leftover, "tracks": len(db.tracks)}
