"""Runtime settings, read once from the environment.

The indexer's own database credentials are NOT read here: psycopg/libpq picks up
the standard PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD variables itself. Only
the name and password of the web app's role are (WEB_DB_USER / WEB_DB_PASSWORD).
"""
import os
from pathlib import Path


def _float(name: str, default: float) -> float:
    """Environment variable `name` as a number; `default` when it is unset or blank."""
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


def _bool(name: str, default: bool) -> bool:
    """Environment variable `name` as a switch: 1/true/yes/on (any case) is on, any other text off.

    `default` when it is unset or blank.
    """
    value = os.environ.get(name, "").strip().lower()
    return default if not value else value in ("1", "true", "yes", "on")


# Library root inside the container (mounted read-only).
MUSIC_ROOT = Path(os.environ.get("MUSIC_ROOT", "/music"))

# File extensions that count as tracks (lower-case, with dot).
AUDIO_EXTS = (".mp3", ".m4a", ".flac")

# Parallel tag readers (listing folders and checking size/mtime use twice as many
# threads). The work is IO-bound, so more threads than CPUs helps on spinning
# disks / ZFS; 8 matches the original loader.
SCAN_WORKERS = max(1, int(_float("SCAN_WORKERS", 8)))

# Full reconcile scan every N hours as a safety net for missed inotify events.
# 0 disables the periodic scan (the start-up scan still runs).
RECONCILE_HOURS = _float("RECONCILE_HOURS", 6)

# Watch the folder with inotify. When off (or when inotify cannot be set up)
# the periodic reconcile and "Sync now" in the web UI are the only syncs.
WATCH = _bool("WATCH", True)

# Watcher batching: process a batch once no new event arrived for DEBOUNCE_SECONDS,
# but never hold events longer than MAX_BATCH_SECONDS.
DEBOUNCE_SECONDS = _float("DEBOUNCE_SECONDS", 5)
MAX_BATCH_SECONDS = _float("MAX_BATCH_SECONDS", 60)

# Rows written per database transaction when new or changed files are stored.
BATCH_ROWS = 500

# The web app's database role. Every start creates it if missing and re-applies its
# password and grants (db/sql/web_role.sql): read-only on the catalogue, write access
# to the app's own tables only. Without a password the role is left as it is.
WEB_DB_USER = os.environ.get("WEB_DB_USER", "musicweb_ro")
WEB_DB_PASSWORD = os.environ.get("WEB_DB_PASSWORD", "")
# The SQL console's role: the same password, SELECT on the catalogue only
# (no users, sessions or playlists). Must match CONSOLE_DB_USER in web/app/sqlconsole.py.
CONSOLE_DB_USER = "musicweb_console"

# Shared SQL files (db/sql in the repo, baked into the image).
SQL_DIR = Path(os.environ.get("MD_SQL_DIR", Path(__file__).resolve().parent.parent.parent / "db" / "sql"))

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
