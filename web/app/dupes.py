"""Duplicate groups from the `duplicates` view, with per-copy detail.

Within each group the copies are ranked by quality (lossless first, then a copy
on a real album over one in a Mix/singles folder, then bit depth, sample rate,
bitrate) so the UI can mark the copy worth keeping and show how much space the
others take. When deleting is switched on (Server settings), the extra copies can be deleted from
disk; the ranking is always recomputed here, never taken from the client.
"""
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .auth import require_admin
from .config import MIX_DIR, MUSIC_ROOT, may_delete, refusal
from .db import fetch_all, fetch_one
from .paths import safe_path
from .search import _escape_like
from .sqlparts import LOSSLESS, TRACK_COLUMNS

router = APIRouter()
log = logging.getLogger("musicweb.dupes")

QUALITY = (f"{LOSSLESS} DESC, (t.album_dir IS DISTINCT FROM '{MIX_DIR}') DESC, "
           "t.bits_per_sample DESC NULLS LAST, t.sample_rate DESC NULLS LAST, "
           "t.bitrate_kbps DESC NULLS LAST, t.path")  # path last: equal copies keep one folder whole


VIEWS = {"same": "duplicates", "versions": "versions"}  # whitelisted view names


def same_song(copies: list[dict], tolerance: int = 15) -> list[dict]:
    """The copies that are one song: the biggest run of lengths within `tolerance`
    seconds of each other, best first (by "rank"). Other lengths are other versions.

    Picking the best copy first and then its neighbours would go wrong when the
    best-ranked file is itself another version (an intro edit): the real copies
    would be hidden, or the wrong one kept.
    """
    ranked = sorted(copies, key=lambda c: c["rank"])
    by_len = sorted(ranked, key=lambda c: c["length_s"] or 0)
    clusters, cur = [], []
    for c in by_len:
        if cur and (c["length_s"] or 0) - (cur[-1]["length_s"] or 0) > tolerance:
            clusters.append(cur)
            cur = []
        cur.append(c)
    if cur:
        clusters.append(cur)
    # Largest cluster; on a tie the one holding the better-ranked copy.
    best = max(clusters, key=lambda cl: (len(cl), -min(c["rank"] for c in cl)), default=[])
    return sorted(best, key=lambda c: c["rank"])


@router.get("/api/duplicates", dependencies=[Depends(require_admin)])
def duplicates(
    q: str = Query("", max_length=200),   # ILIKE with a long pattern costs length x length
    mode: str = Query("same", pattern="^(same|versions)$"),
    page: int = Query(1, ge=1, le=10000),
    size: int = Query(40, ge=1, le=200),
):
    """Groups of copies of one song. mode=same: lengths within 15 s (safe to clean
    up); mode=versions: same artist + title but different lengths (edits, live...)."""
    view = VIEWS[mode]
    params = {"limit": size, "offset": (page - 1) * size}
    where = "TRUE"
    if q.strip():
        params["q"] = f"%{_escape_like(q.strip())}%"
        where = "(d.norm_artist ILIKE %(q)s OR d.song_key ILIKE %(q)s)"

    groups = fetch_all(
        f"""SELECT d.norm_artist, d.song_key, d.copies, count(*) OVER () AS total
            FROM {view} d WHERE {where}
            ORDER BY d.copies DESC, d.norm_artist, d.song_key
            LIMIT %(limit)s OFFSET %(offset)s""",
        params,
    )
    total = groups[0]["total"] if groups else 0

    if groups:
        keys = [(g["norm_artist"], g["song_key"]) for g in groups]
        copies = fetch_all(
            f"""SELECT t.norm_artist, t.song_key, {TRACK_COLUMNS},
                       row_number() OVER (PARTITION BY t.norm_artist, t.song_key
                                          ORDER BY {QUALITY}) AS rank
                FROM dupe_candidates t
                WHERE (t.norm_artist, t.song_key) IN (SELECT * FROM unnest(%(a)s::text[], %(t)s::text[]))""",
            {"a": [k[0] for k in keys], "t": [k[1] for k in keys]},
        )
        by_key: dict = {}
        for c in copies:
            by_key.setdefault((c.pop("norm_artist"), c.pop("song_key")), []).append(c)
        for g in groups:
            g.pop("total", None)
            items = sorted(by_key.get((g["norm_artist"], g["song_key"]), []), key=lambda c: c["rank"])
            if mode == "same":
                # Only the copies that really are the same song (a group can also hold another version).
                items = same_song(items)
            g["items"] = items
            g["reclaimable"] = sum(c["size_bytes"] or 0 for c in items[1:]) if mode == "same" else 0

    summary = fetch_one(f"SELECT count(*) AS groups, coalesce(sum(copies - 1), 0) AS extra_copies FROM {view}")
    if mode == "same":
        reclaim = fetch_one(
            f"""SELECT coalesce(sum(size_bytes), 0) AS bytes FROM (
                  SELECT t.size_bytes, row_number() OVER (PARTITION BY t.norm_artist, t.song_key
                                                          ORDER BY {QUALITY}) AS rank
                  FROM tracks t JOIN duplicates d USING (norm_artist, song_key)) x
                WHERE rank > 1"""
        )
        summary["reclaimable_bytes"] = reclaim["bytes"]
    else:
        summary["reclaimable_bytes"] = 0
    other = fetch_one(f"SELECT count(*) AS n FROM {VIEWS['versions' if mode == 'same' else 'same']}")
    return {"total": total, "page": page, "size": size, "mode": mode, "summary": summary,
            "other_groups": other["n"], "items": groups, "can_delete": may_delete()}


class DeleteRequest(BaseModel):
    """What to clean up: [norm_artist, song_key] groups (keep the best copy),
    all groups, or explicit copies by path (Other versions)."""
    groups: list[tuple[str, str]] = Field(default_factory=list, max_length=500)
    paths: list[str] = Field(default_factory=list, max_length=200)
    all: bool = False


def _extra_copies(req: DeleteRequest) -> list[dict]:
    """Rows of every copy in the requested groups, ranked best first (rank 1 = keep)."""
    if req.all:
        where, params = "TRUE", {}
    else:
        where = "(t.norm_artist, t.song_key) IN (SELECT * FROM unnest(%(a)s::text[], %(t)s::text[]))"
        params = {"a": [g[0] for g in req.groups], "t": [g[1] for g in req.groups]}
    return fetch_all(
        f"""SELECT t.path, t.size_bytes, t.length_s, t.norm_artist, t.song_key,
                   row_number() OVER (PARTITION BY t.norm_artist, t.song_key ORDER BY {QUALITY}) AS rank
            FROM tracks t JOIN duplicates d USING (norm_artist, song_key)
            WHERE {where}""",
        params,
    )


def _prune_empty_dirs(path) -> None:
    """Remove the file's album/artist folders if deleting it left them without any files."""
    for folder in (path.parent, path.parent.parent):
        if folder == MUSIC_ROOT or MUSIC_ROOT not in folder.parents:
            return
        try:
            folder.rmdir()  # only succeeds when empty
        except OSError:
            return


@router.post("/api/duplicates/delete", dependencies=[Depends(require_admin)])
def delete_duplicates(req: DeleteRequest, request: Request):
    """Delete every copy except the best one in the given groups (or in all groups)."""
    if not may_delete():
        raise HTTPException(403, refusal("Deleting", "allow_delete"))
    # A JSON body forces a CORS preflight, which this app never grants, so other
    # sites cannot trigger this from a visitor's browser.
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    if not req.all and not req.groups and not req.paths:
        raise HTTPException(400, "Nothing to delete given.")
    if req.paths:
        return _delete_paths(req.paths)

    rows = _extra_copies(req)
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["norm_artist"], r["song_key"]), []).append(r)

    deleted, freed, skipped, errors = [], 0, 0, []
    for copies in groups.values():
        # A group can also hold another version (other length): never delete that.
        copies = same_song(copies)
        if len(copies) < 2:
            continue
        keep = copies[0]
        try:
            safe_path(keep["path"])  # the copy we keep must really be there
        except HTTPException:
            skipped += 1
            continue
        for c in copies[1:]:
            try:
                p = safe_path(c["path"])
                os.remove(p)
                _prune_empty_dirs(p)
            except HTTPException:
                continue  # already gone; the indexer will drop the row
            except OSError as e:
                errors.append(f"{c['path']}: {e.strerror}")
                continue
            deleted.append(c["path"])
            freed += c["size_bytes"] or 0
            log.info("deleted duplicate %s (kept %s)", c["path"], keep["path"])

    return {"deleted": len(deleted), "freed_bytes": freed, "skipped_groups": skipped,
            "errors": errors[:20], "paths": deleted[:500]}


def _delete_paths(paths: list[str]) -> dict:
    """Delete explicit copies, but only ones that have another copy of the same song left."""
    rows = fetch_all(
        """SELECT t.path, t.size_bytes, t.norm_artist, t.song_key,
                  (SELECT count(*) FROM tracks o WHERE o.norm_artist = t.norm_artist
                     AND o.song_key = t.song_key AND o.path <> ALL(%(p)s)) AS others
           FROM tracks t WHERE t.path = ANY(%(p)s)""", {"p": paths})
    deleted, freed, errors = [], 0, []
    for r in rows:
        if not r["others"] or not r["song_key"]:
            errors.append(f"{r['path']}: no other copy of this song would be left")
            continue
        try:
            p = safe_path(r["path"])
            os.remove(p)
            _prune_empty_dirs(p)
        except HTTPException:
            continue
        except OSError as e:
            errors.append(f"{r['path']}: {e.strerror}")
            continue
        deleted.append(r["path"])
        freed += r["size_bytes"] or 0
        log.info("deleted copy %s", r["path"])
    return {"deleted": len(deleted), "freed_bytes": freed, "skipped_groups": 0,
            "errors": errors[:20], "paths": deleted}
