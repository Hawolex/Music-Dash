"""All database access of the indexer.

Connects as the admin role (PG* environment variables), applies the shared
schema and web role on start, and offers the few operations the sync needs:
read the current (path, size, mtime) index, upsert rows, delete paths, re-point
moved files, read the "Sync now" request and hold the scan lock.
"""
import datetime
import logging
import time

import psycopg

from . import config
from .tags import FIELDS

log = logging.getLogger(__name__)

# Advisory lock key held while a scan writes ("MDSC"), so a one-off
# `python -m indexer sync` never runs a scan concurrently with the daemon.
SCAN_LOCK = 0x4D445343

_COLS = ", ".join(FIELDS)
_UPSERT = (
    f"INSERT INTO tracks ({_COLS}, loaded_at) VALUES ({', '.join(['%s'] * len(FIELDS))}, now()) "
    "ON CONFLICT (path) DO UPDATE SET "
    + ", ".join(f"{c} = EXCLUDED.{c}" for c in FIELDS if c != "path")
    + ", loaded_at = now()"
)


def connect(retry_seconds: float = 120) -> psycopg.Connection:
    """Open an autocommit connection, waiting for the database to come up."""
    deadline = time.monotonic() + retry_seconds
    while True:
        try:
            return psycopg.connect("", autocommit=True, application_name="md-indexer")
        except psycopg.OperationalError as exc:
            if time.monotonic() > deadline:
                raise
            log.info("database not ready yet (%s), retrying", str(exc).strip().splitlines()[0])
            time.sleep(3)


def apply_schema(conn: psycopg.Connection) -> None:
    """Create/upgrade tables, views and the web role. Safe to run every start."""
    schema = (config.SQL_DIR / "schema.sql").read_text(encoding="utf-8")
    ipod_models = (config.SQL_DIR / "ipod_models.sql").read_text(encoding="utf-8")
    role_sql = (config.SQL_DIR / "web_role.sql").read_text(encoding="utf-8")
    with conn.transaction():
        # Serialise concurrent starts (daemon + one-off sync) on the DDL.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCAN_LOCK + 1,))
        conn.execute(schema)
        conn.execute(ipod_models)  # lookup tables with their rows
        if config.WEB_DB_PASSWORD:
            conn.execute("SELECT set_config('md.web_role', %s, true), set_config('md.console_role', %s, true),"
                         " set_config('md.web_password', %s, true)",
                         (config.WEB_DB_USER, config.CONSOLE_DB_USER, config.WEB_DB_PASSWORD))
            conn.execute(role_sql)
        else:
            log.warning("WEB_DB_PASSWORD is not set: the web role is left as it is")
    log.info("schema applied")


def current_index(conn: psycopg.Connection, prefix: str = "") -> dict[str, tuple[int, datetime.datetime]]:
    """{path: (size_bytes, mtime)} for every row, or only those under `prefix/`."""
    if prefix:
        rows = conn.execute(
            "SELECT path, size_bytes, mtime FROM tracks WHERE starts_with(path, %s)",
            (prefix.rstrip("/") + "/",)).fetchall()
    else:
        rows = conn.execute("SELECT path, size_bytes, mtime FROM tracks").fetchall()
    return {p: (s, m) for p, s, m in rows}


def row_state(conn: psycopg.Connection, paths: list[str]) -> dict[str, tuple[int, datetime.datetime]]:
    """Like current_index, for an explicit list of paths."""
    if not paths:
        return {}
    rows = conn.execute("SELECT path, size_bytes, mtime FROM tracks WHERE path = ANY(%s)",
                        (paths,)).fetchall()
    return {p: (s, m) for p, s, m in rows}


def upsert(conn: psycopg.Connection, rows: list[tuple]) -> None:
    """Insert the rows (tuples in tags.FIELDS order), or overwrite the row with the same path.

    All in one transaction; loaded_at is set to now.
    """
    if not rows:
        return
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(_UPSERT, rows)


def delete(conn: psycopg.Connection, paths: list[str]) -> int:
    """Delete the rows with these paths; returns how many rows went."""
    if not paths:
        return 0
    with conn.transaction():
        cur = conn.execute("DELETE FROM tracks WHERE path = ANY(%s)", (list(paths),))
        return cur.rowcount


def by_name_size(conn: psycopg.Connection, keys: list[tuple[str, int]]) -> list[tuple]:
    """Rows (path, filename, size_bytes, mtime) matching any (filename, size) pair."""
    if not keys:
        return []
    return conn.execute(
        """SELECT path, filename, size_bytes, mtime FROM tracks
           WHERE (filename, size_bytes) IN (SELECT * FROM unnest(%s::text[], %s::bigint[]))""",
        ([k[0] for k in keys], [k[1] for k in keys])).fetchall()


def move(conn: psycopg.Connection, moves: list[tuple[str, dict]]) -> int:
    """Re-point rows at their new path without re-reading tags.

    Playlists, favourites, ratings and the iPod queue follow each file
    (md_relink in db/sql/schema.sql, the same rule the web app uses when its
    Sort page moves files), so a move made by a script or a file manager does
    not drop songs out of anybody's lists.
    """
    if not moves:
        return 0
    with conn.transaction(), conn.cursor() as cur:
        for old, cols in moves:
            cur.execute(
                """UPDATE tracks SET path = %(path)s, folder_artist = %(folder_artist)s,
                          album_dir = %(album_dir)s, filename = %(filename)s, loaded_at = now()
                   WHERE path = %(old)s""", {**cols, "old": old})
        cur.execute("SELECT md_relink(%s::text[], %s::text[])",
                    ([old for old, _cols in moves], [cols["path"] for _old, cols in moves]))
    return len(moves)


def sync_requested_at(conn: psycopg.Connection):
    """When the web UI last asked for a full re-scan ("Sync now"), or None."""
    return conn.execute("SELECT sync_requested_at FROM index_status WHERE id = 1").fetchone()[0]


def track_count(conn: psycopg.Connection) -> int:
    """Number of rows in `tracks` (0 tells the daemon its first scan is the initial one)."""
    return conn.execute("SELECT count(*) FROM tracks").fetchone()[0]


def try_scan_lock(conn: psycopg.Connection, wait: bool) -> bool:
    """Take the session-level scan lock; with wait=False return False if busy."""
    if wait:
        conn.execute("SELECT pg_advisory_lock(%s)", (SCAN_LOCK,))
        return True
    return conn.execute("SELECT pg_try_advisory_lock(%s)", (SCAN_LOCK,)).fetchone()[0]


def release_scan_lock(conn: psycopg.Connection) -> None:
    """Give back the scan lock taken with try_scan_lock on this connection."""
    conn.execute("SELECT pg_advisory_unlock(%s)", (SCAN_LOCK,))
