"""Indexer status for the UI: is a scan running, how far is it, when was the last sync.

Reads the single-row `index_status` table the indexer service maintains. If the
table is missing (a database without the indexer) the endpoint answers with
`available: false` instead of failing. "Sync now" (POST /api/index/sync) sets
the request flag in that row; it is the one column the web role may write there.
"""
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request

from . import libcache
from .auth import require_admin
from .db import execute_write, fetch_one

router = APIRouter()


@router.get("/api/index-status")
def index_status():
    """The indexer's current state (scan progress, last sync, track count) for the
    status display. `available: false` when the status table is missing, not
    readable by the web role, or has no row."""
    try:
        row = fetch_one(
            """SELECT state, scanning, scan_kind, scan_started_at, scan_finished_at, scan_seconds,
                      files_found, files_todo, files_done, added, updated, removed,
                      last_sync_at, last_change_at, watching, message, updated_at
               FROM index_status WHERE id = 1"""
        )
    except (psycopg.errors.UndefinedTable, psycopg.errors.InsufficientPrivilege):
        return {"available": False}
    if not row:
        return {"available": False}
    return {"available": True, **row, "tracks": libcache.track_count()}


@router.post("/api/index/sync", dependencies=[Depends(require_admin)])
def request_sync(request: Request):
    """Ask the indexer for a full re-check now (it polls for this every few seconds)."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    execute_write("UPDATE index_status SET sync_requested_at = now() WHERE id = 1")
    return {"requested": True}
