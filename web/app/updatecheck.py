"""Is there a newer Music Dash than the one running?

When an admin has switched it on (setting online.updates), the server asks the
public repository on git.skui.io for its release tags right after it starts and
then every CHECK_EVERY (3 hours) from then on, and keeps the newest in the
settings table (key UPDATE_KEY). Because the times follow each server's own
start, installs do not all ask at the same moment. Nothing about the install,
its users or its music is sent: the request is a plain GET of the tag list.

Every web worker runs the checker thread, but the database decides: the check
is done under an advisory lock and only when the stored one is older than this
worker's start or than CHECK_EVERY, so the two workers make one request. A
failed try is repeated after RETRY_AFTER. The page itself never waits for
git.skui.io: /api/update reads only what is stored.

Release tags are "v.<major>.<DD>.<MM>.<YY>" (v.0.30.12.26): they are compared by
major, year, month, day, not as text. Other tags are ignored.

  GET /api/update   anyone logged in: {version, latest, newer, url, checked_at};
                    latest null while switched off or not checked yet
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.request
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends

from . import settings
from .auth import require_user
from .db import fetch_one, write_tx
from .version import VERSION

log = logging.getLogger("musicweb.updatecheck")
router = APIRouter()

TAGS_URL = "https://git.skui.io/api/v1/repos/MusicDash/music-dash/tags?limit=50"
# Where "Update available" leads: the update guide (it links the changelog).
GUIDE_URL = "https://git.skui.io/MusicDash/music-dash/src/branch/main/docs/update.md"
UA = "MusicDash/1.0 (self-hosted music library; update check)"
CHECK_EVERY = timedelta(hours=3)
RETRY_AFTER = timedelta(hours=1)    # after a failed try
TICK = 60                           # seconds between looks at whether a check is due
TIMEOUT = 10
UPDATE_KEY = "update_check"         # settings row: {"latest": tag | null, "checked_at": iso, "ok": bool}
LOCK_ID = 7243001                   # pg advisory lock: one check at a time across the workers

TAG_RE = re.compile(r"v?\.?(\d+)\.(\d{1,2})\.(\d{1,2})\.(\d{2})")


def release_key(tag: str) -> tuple[int, int, int, int] | None:
    """(major, year, month, day) of a release tag or version ("v.0.30.12.26", "0.30.12.26"), None for anything else."""
    m = TAG_RE.fullmatch(tag.strip())
    if not m:
        return None
    major, day, month, year = (int(g) for g in m.groups())
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return None
    return (major, year, month, day)


def newest_tag(tags: list[str]) -> str | None:
    """The newest release among the tag names, None when none is a release tag."""
    known = [(release_key(t), t) for t in tags]
    known = [(k, t) for k, t in known if k]
    return max(known)[1] if known else None


def stored() -> dict | None:
    """The last check as stored: {"latest", "checked_at" (datetime), "ok"}, or None."""
    row = fetch_one("SELECT value FROM settings WHERE key = %(k)s", {"k": UPDATE_KEY})
    if not row or not isinstance(row["value"], dict):
        return None
    v = row["value"]
    try:
        return {"latest": v.get("latest"), "ok": bool(v.get("ok")),
                "checked_at": datetime.fromisoformat(v["checked_at"])}
    except (KeyError, TypeError, ValueError):
        return None


def _due(last: dict | None, started: datetime, now: datetime) -> bool:
    """Whether a check is due: none yet since this worker started, or the last
    is CHECK_EVERY old (RETRY_AFTER after a failure)."""
    if last is None or last["checked_at"] < started:
        return True
    return now - last["checked_at"] >= (CHECK_EVERY if last["ok"] else RETRY_AFTER)


def _ask() -> str | None:
    """The newest release tag on git.skui.io (raises on a network or JSON problem)."""
    req = urllib.request.Request(TAGS_URL, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return newest_tag([t.get("name", "") for t in json.load(r)])


def check_if_due(started: datetime) -> None:
    """Check once when it is due and no other worker is checking; store the answer."""
    if not settings.online("updates") or not _due(stored(), started, datetime.now(timezone.utc)):
        return
    with write_tx() as conn:
        if not conn.execute("SELECT pg_try_advisory_xact_lock(%(id)s) AS got", {"id": LOCK_ID}).fetchone()["got"]:
            return   # the other worker is checking right now
        last = stored()
        if not _due(last, started, datetime.now(timezone.utc)):
            return   # the other worker has just checked
        try:
            value = {"latest": _ask(), "ok": True}
        except Exception as err:   # a network or JSON problem: keep what we knew, try again later
            log.info("update check failed: %s", err)
            value = {"latest": last["latest"] if last else None, "ok": False}
        value["checked_at"] = datetime.now(timezone.utc).isoformat()
        conn.execute("""INSERT INTO settings (key, value) VALUES (%(k)s, %(v)s)
                        ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now()""",
                     {"k": UPDATE_KEY, "v": json.dumps(value)})


class Checker:
    """The background thread of one web worker: looks every TICK seconds whether a check is due."""

    def __init__(self) -> None:
        """Not started yet; start() runs the thread."""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the thread (once)."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="update-check", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Ask the thread to end; it stops at its next tick."""
        self._stop.set()

    def _run(self) -> None:
        """Check at start (when switched on) and then whenever one is due, until stopped."""
        started = datetime.now(timezone.utc) - timedelta(seconds=5)
        while not self._stop.is_set():
            try:
                check_if_due(started)
            except Exception as err:   # the DB being away must not end the thread
                log.info("update check skipped: %s", err)
            self._stop.wait(TICK)


checker = Checker()


@router.get("/api/update")
def update(_user: dict = Depends(require_user)):
    """The running version and, when known, the newest release and whether it is newer."""
    last = stored() if settings.online("updates") else None
    tag = last["latest"] if last else None
    newer = bool(tag and release_key(tag) and release_key(tag) > release_key(VERSION))
    return {"version": VERSION, "latest": tag, "newer": newer,
            "url": GUIDE_URL if tag else None,
            "checked_at": last["checked_at"].isoformat() if last else None}
