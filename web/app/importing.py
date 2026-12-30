"""HTTP endpoints for the Import page: list download/rip/upload folders, preview, import.

The plan is always rebuilt on the server from the folder name the client sends,
and only folders found by the scanner are accepted, so a request can never
reach outside a source. See importer.py for the rules.
"""
import logging
import os
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import importer, sorter
from .auth import require_admin
from .config import may_sort, refusal

router = APIRouter()
scanner = importer.Scanner()
log = logging.getLogger("musicweb.importing")

MAX_FOLDERS = 50
# One import at a time: two runs into the same target could otherwise both see a
# free name and race for it. A second request waits for the first.
_run_lock = threading.Lock()
NEED_TARGET = "Could not work out Artist/Album from the tags or the folder name. Give the target by hand."


def _source(key: str) -> importer.Source:
    """The configured import source with this key; 404 when the server has none."""
    src = importer.source(key)
    if not src:
        raise HTTPException(404, "This import source is not configured on this server.")
    return src


def _known(src: importer.Source, folders=()) -> set[str]:
    """The scanned folders of a source. A full scan of a large downloads folder
    takes many seconds, so the cached list is used and only rescanned when one of
    the given folders is not in it (a folder that appeared since)."""
    known = {u["folder"] for u in scanner.units(src)}
    if any(f not in known for f in folders):
        known = {u["folder"] for u in scanner.units(src, fresh=True)}
    return known


def _iso(ts: float) -> str | None:
    """A file timestamp as an ISO 8601 string in UTC; None for 0 (no timestamp)."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else None


def _public(item: dict) -> dict:
    """A plan item without the bulky parts, plus a few example destination paths."""
    return ({k: v for k, v in item.items() if k not in ("moves", "tags")}
            | {"examples": [m[1] for m in item["moves"][:3]]})


@router.get("/api/import/sources", dependencies=[Depends(require_admin)])
def list_sources():
    """The import sources this server has, for the Import page: key, label, mode (link
    or move), the host folder and whether hard links into the library work (None
    when importing is off or it could not be probed)."""
    out = [{"key": s.key, "label": s.label, "mode": s.mode, "host_dir": s.host_dir,
            "can_link": importer.can_link(s) if may_sort() else None}
           for s in importer.sources().values()]
    return {"sources": out, "can_import": may_sort()}


@router.get("/api/import/list", dependencies=[Depends(require_admin)])
def list_units(source: str = Query(min_length=1, max_length=32), q: str = "",
               status: str = Query("new", pattern="^(new|imported|skipped|all)$"),
               page: int = Query(1, ge=1, le=10000), size: int = Query(50, ge=1, le=200),
               fresh: bool = False):
    """One page of a source's folders, newest first, each with a status; `q` filters
    by text in the folder or its target.

    "imported": recorded in the imports table; "library": not imported from here but
    already in the library (same file sizes, or the same album by name); "skipped":
    the user chose to hide it; else "new". The `status` filter "imported" shows the
    first two, "skipped" the skipped ones. The summary counts the whole source;
    `fresh` forces a rescan.
    """
    src = _source(source)
    done = importer.imported(src.key)
    skips = importer.skipped(src.key)
    lib = importer.library_sizes()
    albums = importer.library_albums()
    units = []
    for u in scanner.units(src, fresh=fresh):
        rec = done.get(u["folder"])
        # "library": not imported from here, but the files are in the library already
        # (same sizes), or the library has that album from another rip (same name).
        how = ("size" if importer.in_library(u, lib)
               else "name" if importer.same_album_in_library(u["folder"], albums) else None)
        state = ("imported" if rec else "skipped" if u["folder"] in skips
                 else "library" if how else "new")
        units.append({k: v for k, v in u.items() if k != "sizes"}
                     | {"modified": _iso(u["mtime"]), "status": state, "library_how": how,
                        "target": rec["target"] if rec else None,
                        "imported_at": rec["imported_at"] if rec else None})
    summary = {"total": len(units), "new": 0, "imported": 0, "skipped": 0}
    for u in units:
        bucket = "new" if u["status"] == "new" else "skipped" if u["status"] == "skipped" else "imported"
        summary[bucket] += 1
    if status == "new":
        units = [u for u in units if u["status"] == "new"]
    elif status == "imported":
        units = [u for u in units if u["status"] in ("imported", "library")]
    elif status == "skipped":
        units = [u for u in units if u["status"] == "skipped"]
    if q.strip():
        ql = q.strip().lower()
        units = [u for u in units if ql in u["folder"].lower() or ql in (u["target"] or "").lower()]
    return {"total": len(units), "page": page, "size": size, "summary": summary,
            "items": units[(page - 1) * size: page * size],
            "source": source, "mode": src.mode, "can_import": may_sort()}


@router.get("/api/import/preview", dependencies=[Depends(require_admin)])
def preview(source: str = Query(min_length=1, max_length=32), folder: str = Query(max_length=4096)):
    """Where one folder would be imported to, without doing it: the plan item (or an
    error asking for a target by hand) plus the files that would be left behind.
    404 when the folder is no longer in the source."""
    src = _source(source)
    if folder not in _known(src, [folder]):
        raise HTTPException(404, "This folder is gone from the source (moved or deleted?). Rescan.")
    item = importer.plan(src, folder)
    extra = importer.leftovers(src, folder)
    return (_public(item) if item else {"target": None, "error": NEED_TARGET}) | extra


def _writable(request: Request) -> None:
    """Runs before the body is parsed, so a form post gets 415 rather than a validation error."""
    if not may_sort():
        raise HTTPException(403, refusal("Importing", "allow_sort"))
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")


class ImportRequest(BaseModel):
    """Body of POST /api/import/run: the source, its folders to import and, for a single
    folder only, an Artist/Album target given by hand."""
    source: str = Field(min_length=1, max_length=32)
    folders: list[str] = Field(min_length=1, max_length=MAX_FOLDERS)
    target: str | None = Field(default=None, max_length=1024)


def _import_one(src: importer.Source, folder: str, known: set[str], target: str | None,
                taken: dict[str, str] | None = None) -> dict:
    """Import one folder; every failure comes back as a result, never as an exception,
    so one bad folder does not hide what happened to the others in the request.
    `taken` maps targets to the folder of this request that already went there: a
    second edition of the same release (CD and WEB) is refused, not mixed in."""
    if folder not in known:
        return {"folder": folder, "ok": False, "error": "This folder is gone from the source (moved or deleted?)."}
    try:
        item = importer.plan(src, folder, target)
        if not item:
            return {"folder": folder, "ok": False, "need_target": True, "error": NEED_TARGET}
        # Singles go into each artist's Mix folder, which is meant to collect them:
        # ten single-file folders of one artist in one request are fine.
        if taken is not None and item["kind"] != "singles" and item["target"] in taken:
            return {"folder": folder, "ok": False, "need_target": True, "kind": item["kind"],
                    "error": f"Same target as \"{os.path.basename(taken[item['target']])}\" in this import "
                             f"({item['target']}). Import it alone with its own target."}
        same = importer.same_songs_there(item)
        if same:
            # Another tool brought this release in already (tags rewritten, cover
            # embedded): only the few tracks it lacks come in, the rest count as
            # present, and the folder is noted as imported so it leaves "New".
            matched, extra = same
            note = (f"{matched} of the {matched + len(extra)} songs were in the library already under "
                    f"{item['target']} (same songs with other tags)")
            if taken is not None:
                taken[item["target"]] = folder
            if not extra:
                importer.record(src, item, matched)
                return {"folder": folder, "ok": True, "kind": item["kind"], "already": matched,
                        "linked": 0, "copied": 0, "moved": 0, "renamed": 0, "errors": [], "failed_files": 0,
                        "target": item["target"], "note": f"{note}. Nothing was copied."}
            item["moves"] = extra
            counts = importer.run(src, item)
            counts["already"] += matched
            out = {"folder": folder, "ok": not counts["errors"], "kind": item["kind"],
                   "note": f"{note}; {len(extra)} new brought in."} | counts
            if counts["errors"]:
                out["error"] = f"{counts['failed_files']} of {len(extra)} files could not be imported (first: {counts['errors'][0]})."
            return out
        clash = importer.other_edition(item)
        if clash:
            return {"folder": folder, "ok": False, "need_target": True, "kind": item["kind"], "error": clash}
        if taken is not None:
            taken[item["target"]] = folder
        counts = importer.run(src, item)
    except Exception as e:  # noqa: BLE001 - reported per folder
        log.exception("import of %s:%s failed", src.key, folder)
        return {"folder": folder, "ok": False, "error": f"Import failed: {e}"}
    out = {"folder": folder, "ok": not counts["errors"], "kind": item["kind"]} | counts
    if counts["errors"]:
        out["error"] = (f"{counts['failed_files']} of {len(item['moves'])} files could not be imported "
                        f"(first: {counts['errors'][0]}).")
    return out


@router.post("/api/import/run", dependencies=[Depends(require_admin), Depends(_writable)])
def run(req: ImportRequest):
    """Import the given folders one after another; admins only, one request at a time.

    Each folder gets its own result (see _import_one), so one failure does not stop
    the rest; `totals` adds them up. 400 for a hand-given target with several
    folders or one that is not Artist/Album.
    """
    src = _source(req.source)
    target = (req.target or "").strip() or None
    if target and len(req.folders) != 1:
        raise HTTPException(400, "A target can only be given for one folder at a time.")
    if target and not sorter.clean_target(target):
        raise HTTPException(400, "Give the target as Artist/Album.")
    folders = list(dict.fromkeys(req.folders))  # de-duplicated, order kept
    with _run_lock:
        known = _known(src, folders)
        try:
            taken: dict[str, str] = {}
            results = [_import_one(src, f, known, target, taken) for f in folders]
        finally:
            if src.mode == "move":   # moved rips are gone; linked downloads stay as they were
                scanner.invalidate(src.key)
    totals = {k: sum(r.get(k, 0) for r in results) for k in ("linked", "copied", "moved", "already", "renamed")}
    totals["failed"] = sum(1 for r in results if not r["ok"])
    totals["imported"] = len(results) - totals["failed"]
    return {"results": results, "totals": totals, "mode": src.mode}


class SkipRequest(BaseModel):
    """Body of the skip/unskip endpoints: the source and the folders to (un)hide."""
    source: str = Field(min_length=1, max_length=32)
    folders: list[str] = Field(min_length=1, max_length=MAX_FOLDERS)


@router.post("/api/import/skip", dependencies=[Depends(require_admin)])
def skip(req: SkipRequest):
    """Hide folders from "New" without importing or touching their files. Admins
    only; sorting need not be switched on, since nothing on disk changes."""
    src = _source(req.source)
    return {"skipped": importer.skip(src, list(dict.fromkeys(req.folders)))}


@router.post("/api/import/unskip", dependencies=[Depends(require_admin)])
def unskip(req: SkipRequest):
    """Undo a skip, so the folders show in "New" again."""
    src = _source(req.source)
    return {"unskipped": importer.unskip(src, list(dict.fromkeys(req.folders)))}
