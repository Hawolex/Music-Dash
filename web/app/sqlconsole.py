"""Read-only SQL console, for admins.

The console is admin-only (an ordinary user gets 403). Defence in depth, outermost first:
  1. queries run as their own database role (CONSOLE_DB_USER, db/sql/web_role.sql)
     with SELECT on the music catalogue only: users, sessions, password hashes,
     plays, playlists and podcasts are out of reach. The role is a member of no
     other role, so a query cannot SET ROLE its way back to the web role;
  2. that role's sessions default to read-only transactions and it has no write grant;
  3. each query runs on its own short-lived connection inside an explicit
     READ ONLY transaction with a statement_timeout;
  4. only one statement per request is accepted, so a query cannot first
     relax the timeout or end the read-only transaction;
  5. a watchdog cancels the query if it still runs past the timeout;
  6. at most sql_max_rows rows are fetched (Server settings, or SQL_MAX_ROWS in .env).
"""
import threading
import time

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from .auth import require_admin
from . import settings
from .guards import json_only

router = APIRouter(dependencies=[Depends(require_admin)])

MAX_CELL = 400  # characters per text cell sent to the browser
# The console's own role; the indexer creates it with the web role's password
# (CONSOLE_DB_USER in indexer/indexer/config.py: keep the two the same).
CONSOLE_DB_USER = "musicweb_console"

EXAMPLES = [
    {
        "title": "Largest albums",
        "sql": "SELECT folder_artist, album_dir, count(*) AS tracks,\n"
               "       round(sum(size_bytes) / 1e9, 2) AS gb\n"
               "FROM tracks\nWHERE album_dir <> 'Mix'\n"
               "GROUP BY 1, 2\nORDER BY gb DESC\nLIMIT 25",
    },
    {
        "title": "Hi-res files",
        "sql": "SELECT folder_artist, title, sample_rate, bits_per_sample, bitrate_kbps\n"
               "FROM tracks\nWHERE ext = 'flac' AND (sample_rate > 48000 OR bits_per_sample > 16)\n"
               "ORDER BY sample_rate DESC, bits_per_sample DESC",
    },
    {
        "title": "Low-bitrate MP3s",
        "sql": "SELECT folder_artist, title, bitrate_kbps, path\n"
               "FROM tracks\nWHERE ext = 'mp3' AND bitrate_kbps < 192\n"
               "ORDER BY bitrate_kbps, folder_artist",
    },
    {
        "title": "Missing tags",
        "sql": "SELECT path, artist, title, album\n"
               "FROM tracks\nWHERE coalesce(title, '') = '' OR coalesce(artist, '') = ''\n"
               "ORDER BY path",
    },
    {
        "title": "Most singles per artist",
        "sql": "SELECT folder_artist, count(*) AS singles,\n"
               "       round(sum(length_s)::numeric / 3600, 1) AS hours\n"
               "FROM tracks\nWHERE album_dir = 'Mix'\n"
               "GROUP BY 1\nORDER BY singles DESC\nLIMIT 25",
    },
    {
        "title": "Genres",
        "sql": "SELECT coalesce(nullif(genre, ''), '(none)') AS genre, count(*) AS tracks\n"
               "FROM tracks\nGROUP BY 1\nORDER BY tracks DESC",
    },
    {
        "title": "Longest tracks",
        "sql": "SELECT folder_artist, title, round(length_s / 60) AS minutes, ext\n"
               "FROM tracks\nORDER BY length_s DESC\nLIMIT 25",
    },
    {
        "title": "Worst duplicates",
        "sql": "SELECT norm_artist, song_key, copies, paths\n"
               "FROM duplicates\nORDER BY copies DESC\nLIMIT 50",
    },
]


class SqlRequest(BaseModel):
    """Body of POST /api/sql."""
    query: str = Field(..., max_length=20000)


def single_statement(sql: str) -> str:
    """Return the statement without trailing semicolons, or raise if there are several.

    Scans past string literals, quoted identifiers, dollar-quoted bodies and
    comments so a ';' inside them does not count.
    """
    i, n, cut = 0, len(sql), None
    while i < n:
        c = sql[i]
        if c == "-" and sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif c == "/" and sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:  # doubled quote escape
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
        elif c == "$":
            end = sql.find("$", i + 1)
            tag = sql[i:end + 1] if end > 0 else ""
            if tag and all(ch.isalnum() or ch == "_" for ch in tag[1:-1]):
                j = sql.find(tag, end + 1)
                i = n if j < 0 else j + len(tag)
            else:
                i += 1
        elif c == ";":
            if sql[i + 1:].strip(" \t\r\n;"):
                raise HTTPException(400, "Run one statement at a time.")
            cut = i
            break
        else:
            i += 1
    stmt = (sql[:cut] if cut is not None else sql).strip()
    if not stmt:
        raise HTTPException(400, "Write a query first.")
    return stmt


def _cell(value):
    """A result cell as sent to the browser: long text is cut, binary data only named."""
    if isinstance(value, str) and len(value) > MAX_CELL:
        return value[:MAX_CELL] + "…"
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(value)} bytes>"
    return value


@router.get("/api/sql/examples")
def examples():
    """The example queries offered above the editor."""
    return EXAMPLES


# SQLSTATEs of a statement that tried to write: read-only transaction, no
# permission (the console role has no write grant).
READ_ONLY_CODES = {"25006", "42501"}


@router.post("/api/sql", dependencies=[Depends(json_only)])
def run_sql(req: SqlRequest):
    """Run one statement read-only; rows (capped) or the database's error message."""
    stmt = single_statement(req.query)
    started = time.perf_counter()
    timeout_ms, max_rows = settings.get("sql_timeout_ms"), settings.get("sql_max_rows")
    try:
        conn = psycopg.connect("", user=CONSOLE_DB_USER, application_name="musicweb-console", connect_timeout=5,
                               options=f"-c statement_timeout={timeout_ms}")
    except psycopg.Error:
        raise HTTPException(503, "The database is not reachable right now.")

    watchdog = threading.Timer(timeout_ms / 1000 + 1, conn.cancel)
    watchdog.start()
    try:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            cur = conn.execute(stmt)
            if cur.description is None:
                columns, rows, truncated = [], [], False
            else:
                columns = [d.name for d in cur.description]
                fetched = cur.fetchmany(max_rows + 1)
                truncated = len(fetched) > max_rows
                rows = [[_cell(v) for v in row] for row in fetched[:max_rows]]
            raise _Rollback  # never commit, even though nothing could be written
    except _Rollback:
        pass
    except psycopg.errors.QueryCanceled:
        return _error(f"Stopped after {timeout_ms / 1000:g} s. Add a LIMIT or narrow the WHERE clause.",
                      "57014", started)
    except psycopg.Error as exc:
        diag = getattr(exc, "diag", None)
        message = (diag.message_primary if diag and diag.message_primary else str(exc)).strip()
        code = getattr(exc, "sqlstate", None)
        # A write is refused by design: say so in plain words, not Postgres's.
        if code in READ_ONLY_CODES:
            message = "The console only reads: SELECT works, changes to the data are refused."
        return _error(message, code, started)
    finally:
        watchdog.cancel()
        conn.close()

    return jsonable_encoder({
        "ok": True,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "max_rows": max_rows,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    })


class _Rollback(Exception):
    """Raised inside the transaction block so psycopg rolls it back."""


def _error(message: str, sqlstate: str | None, started: float):
    """The answer for a query that failed: the message, its SQLSTATE and the time spent."""
    return {
        "ok": False,
        "error": message,
        "sqlstate": sqlstate,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }
