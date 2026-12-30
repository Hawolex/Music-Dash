"""Server settings for admins (Server settings, and the setup screen).

GET returns every editable setting (settings.snapshot()) and a read-only summary
of what .env switches on, so the setup screen and the Server section can show
it. PATCH saves changed settings; POST setup-done ends the first-start setup.
"""
import os
from pathlib import Path

import logging

from fastapi import APIRouter, Depends, HTTPException
from . import settings
from .auth import require_admin
from .config import CACHE_DIR, OIDC_ENABLED, UPLOADS_ROOT, allow_delete, allow_sort, library_writable
from .guards import Nothing, json_only
from .subsonic import crypto
from .version import VERSION

router = APIRouter()
log = logging.getLogger("musicweb.settings")

# The host folder that holds data/cache, data/podcasts and data/uploads (for messages only).
DATA_HOST_DIR = os.environ.get("DATA_HOST_DIR", "./data")


def _writable(path: Path) -> bool:
    """Whether the app's user can write in `path` (a data folder)."""
    return path.is_dir() and os.access(path, os.W_OK)


def data_writable() -> dict:
    """{name: writable} for the folders the web site writes to: cache, podcasts and uploads."""
    return {
        "cache": _writable(CACHE_DIR),
        "podcasts": _writable(Path(os.environ.get("PODCASTS_ROOT", "/podcasts"))),
        "uploads": _writable(UPLOADS_ROOT),
    }


def warn_unwritable() -> None:
    """At start: log a warning, with the command that fixes it, for each data folder the app cannot write to.

    Docker makes a missing host folder owned by root, which the app's user may not
    write to; the setup screen shows the same."""
    uid, gid = os.getuid(), os.getgid()
    for name, ok in data_writable().items():
        if not ok:
            log.warning("cannot write to the %s folder; on the host run: sudo chown -R %d:%d %s/%s",
                        name, uid, gid, DATA_HOST_DIR.rstrip("/"), name)


def library_facts() -> dict:
    """What .env and the mounted folders allow: shown on the setup screen's Library
    step and in Server settings. Paths are the host paths .env gave, for display."""
    return {
        "music_writable": library_writable(),
        "allow_delete": allow_delete(),
        "allow_sort": allow_sort(),
        "import_dir": os.environ.get("IMPORT_HOST_DIR", ""),
        "rips_dir": os.environ.get("RIPS_HOST_DIR", ""),
        "data_writable": data_writable(),
        "data_dir": DATA_HOST_DIR.rstrip("/"),
        "uid": os.getuid(),
        "gid": os.getgid(),
        "sso": OIDC_ENABLED,
        "app_passwords": crypto.key_source(),
    }


@router.get("/api/settings")
def read(_admin: dict = Depends(require_admin)):
    """Every editable setting with its value, default and whether .env fixes it, plus the library
    facts and the Music Dash release."""
    return {"settings": settings.snapshot(), "library": library_facts(), "setup_done": settings.setup_done(),
            "version": VERSION}


@router.patch("/api/settings", dependencies=[Depends(json_only)])
def write(values: dict, admin: dict = Depends(require_admin)):
    """Save the given settings ({key: value}); 400 names the first one that is unknown,
    set in .env or out of range, and then nothing is saved."""
    try:
        settings.save(values, admin["id"])
    except ValueError as err:
        raise HTTPException(400, str(err))
    return {"settings": settings.snapshot()}


@router.post("/api/settings/setup-done", dependencies=[Depends(json_only)])
def setup_done(_body: Nothing, admin: dict = Depends(require_admin)):
    """The admin finished the first-start setup: the setup steps are not shown again."""
    settings.mark_setup_done(admin["id"])
    return {"ok": True}
