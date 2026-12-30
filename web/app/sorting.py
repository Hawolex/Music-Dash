"""HTTP endpoints for the Sort page: preview the move plan, then apply it.

The plan is always rebuilt on the server; the client only names which source
folders to sort (or all). See sorter.py for the rules.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import sorter
from .auth import require_admin
from .config import may_sort, refusal

router = APIRouter()
planner = sorter.Planner()


@router.get("/api/sort/plan", dependencies=[Depends(require_admin)])
def plan(q: str = "", kind: str = "", page: int = Query(1, ge=1, le=10000), size: int = Query(50, ge=1, le=200)):
    """One page of the move plan for the Sort page, filtered by kind and by text in the
    source or target. The summary counts the whole plan; each item carries three example
    destination paths instead of its full move list."""
    items = planner.plan()
    summary = {
        "units": len(items),
        "files": sum(i["tracks"] for i in items),
        "albums": sum(1 for i in items if i["kind"] == "album"),
        "compilations": sum(1 for i in items if i["kind"] == "compilation"),
        "singles": sum(1 for i in items if i["kind"] == "singles"),
    }
    if kind:
        items = [i for i in items if i["kind"] == kind]
    if q.strip():
        ql = q.strip().lower()
        items = [i for i in items if ql in i["source"].lower() or ql in i["target"].lower()]
    page_items = items[(page - 1) * size: page * size]
    out = [{k: v for k, v in i.items() if k != "moves"} | {"examples": [m[1] for m in i["moves"][:3]]}
           for i in page_items]
    return {"total": len(items), "page": page, "size": size, "summary": summary, "items": out,
            "can_sort": may_sort()}


class SortRequest(BaseModel):
    """Body of POST /api/sort/apply: the source folders to sort, or `all` for the whole plan."""
    sources: list[str] = Field(default_factory=list, max_length=1000)
    all: bool = False


@router.post("/api/sort/apply", dependencies=[Depends(require_admin)])
def apply(req: SortRequest, request: Request):
    """Move the named source folders (or all) as a freshly built plan says; admins only.

    Sources that are not in the plan are ignored. Returns sorter.apply's counts plus
    the number of units handled. 403 when sorting is off, 400 when no folder is given.
    """
    if not may_sort():
        raise HTTPException(403, refusal("Sorting", "allow_sort"))
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    items = planner.plan(fresh=True)
    if not req.all:
        wanted = set(req.sources)
        if not wanted:
            raise HTTPException(400, "No folders given.")
        items = [i for i in items if i["source"] in wanted]
    result = sorter.apply(items)
    planner.invalidate()
    return result | {"units": len(items)}


@router.get("/api/sort/folder", dependencies=[Depends(require_admin)])
def folder_options(dir: str = Query(min_length=1, max_length=4096)):
    """Options for one album folder: move to its main artist, or split into singles."""
    return sorter.folder_options(dir) | {"can_sort": may_sort()}


class FolderRequest(BaseModel):
    """Body of POST /api/sort/folder: one folder and what to do with it ("album": to its
    main artist, "split": each track to its artist's Mix folder, "to": to `target`)."""
    dir: str = Field(min_length=1, max_length=4096)
    mode: str = Field(pattern="^(album|split|to)$")
    target: str | None = Field(default=None, max_length=1024)


@router.post("/api/sort/folder", dependencies=[Depends(require_admin)])
def sort_folder(req: FolderRequest, request: Request):
    """Move or split one folder (album and artist pages); admins only.

    Returns sorter.apply's counts plus the target. 403 when sorting is off, 400 for a
    "to" target that is not Artist/Album, 409 when there is nothing to move.
    """
    if not may_sort():
        raise HTTPException(403, refusal("Sorting", "allow_sort"))
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    if req.mode == "to" and not sorter.clean_target(req.target or ""):
        raise HTTPException(400, "Give the new place as Artist/Album.")
    item = sorter.folder_item(req.dir, req.mode, req.target)
    if not item:
        raise HTTPException(409, "Nothing to move for this folder.")
    result = sorter.apply([item])
    planner.invalidate()
    return result | {"target": item["target"]}
