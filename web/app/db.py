"""Shared Postgres connection pool for the restricted web role.

All reads in the app go through `fetch_all` / `fetch_one`, which borrow a
pooled connection and return rows as dicts. The role defaults to read-only
transactions and has only SELECT on the catalogue tables (tracks and the views
over it), so nothing here can change the catalogue even if a query builder had
a bug. Writes go through `execute_write` / `write_one` (one statement) or
`write_tx` (several statements as one step), each in an explicit READ WRITE
transaction, and only reach what the role has grants on: the app's own tables
(favourites, ratings, playlists, podcasts, users, sessions, the iPod queue ...)
and the "Sync now" flag in index_status; see db/sql/web_role.sql.
"""
import logging
import time
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger("musicweb.db")

# Empty conninfo: libpq reads PGHOST, PGUSER, PGPASSWORD ... from the environment.
# check: every connection is tested (one empty round trip) when it is taken from
# the pool, so a restart of the database costs no failed requests: a dead
# connection is replaced instead of handed out.
pool = ConnectionPool(
    "",
    min_size=1,
    max_size=8,
    kwargs={"row_factory": dict_row, "application_name": "musicweb"},
    check=ConnectionPool.check_connection,
    open=False,
)


# The schema version this web site needs; db/sql/schema.sql sets it in
# index_status.schema_version. Bump both together.
SCHEMA_VERSION = 7


def wait_for_schema(limit_s: int = 300) -> bool:
    """Wait until the indexer has brought the database to SCHEMA_VERSION.

    After an upgrade the web site may start before the indexer has applied the
    new schema; queries for new tables or columns would then fail. Asks every
    two seconds and logs every 30. Returns False when the limit passes (the
    site then starts anyway and the log says why it may not work).
    """
    started = time.monotonic()
    said = 0.0
    while True:
        try:
            row = fetch_one("SELECT schema_version FROM index_status WHERE id = 1")
            if row and row["schema_version"] >= SCHEMA_VERSION:
                return True
            why = f"the database is at version {row['schema_version'] if row else 0}"
        except Exception as exc:  # noqa: BLE001 - a missing column or a late database both mean: wait
            why = str(exc).strip().splitlines()[0]
        waited = time.monotonic() - started
        if waited >= limit_s:
            log.warning("database still not updated after %d s (%s); starting anyway. See: docker compose logs indexer",
                        limit_s, why)
            return False
        if waited - said >= 30 or said == 0.0:
            log.warning("waiting for the indexer to update the database to version %d (%s)", SCHEMA_VERSION, why)
            said = waited or 0.001
        time.sleep(2)


def open_pool() -> None:
    """Open the pool at app start-up without waiting for the first connection, so
    start-up does not block on a database that is late."""
    pool.open(wait=False)


def close_pool() -> None:
    """Close every pooled connection at app shutdown."""
    pool.close()


# Pass as `prepare` for a query whose best plan depends on the values, such as a
# search pattern. psycopg prepares a query it has run five times on a connection,
# and Postgres may then keep one plan for every value: a plan made for no value in
# particular cannot use the prefix or trigram indexes, so a search that took 6 ms
# took 270 ms from the eleventh time on. PLAN_EACH_TIME plans it for its own values.
PLAN_EACH_TIME = False


def fetch_all(sql: str, params=None, *, prepare: bool | None = None) -> list[dict]:
    """Run one read query and return all rows as dicts ([] when there are none).

    Runs in the role's default read-only transaction, so a statement that writes
    fails. `prepare=PLAN_EACH_TIME` for a query with search patterns (see above).
    """
    with pool.connection() as conn:
        return conn.execute(sql, params, prepare=prepare).fetchall()


def fetch_one(sql: str, params=None, *, prepare: bool | None = None) -> dict | None:
    """Like fetch_all, but only the first row as a dict, or None when there is none."""
    with pool.connection() as conn:
        return conn.execute(sql, params, prepare=prepare).fetchone()


@contextmanager
def write_tx():
    """One READ WRITE transaction for several statements; yields the connection.

    For a handler that must read and write as one step (reorder a playlist,
    register an iPod). Leaving the block commits; an exception rolls back.
    """
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ WRITE")
            yield conn


def execute_write(sql: str, params=None) -> int:
    """Run one write in an explicit READ WRITE transaction; returns rows affected.

    The role only has write grants on the app's own tables (web_role.sql), so
    this cannot touch the catalogue itself.
    """
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ WRITE")
            return conn.execute(sql, params).rowcount


def write_one(sql: str, params=None) -> dict | None:
    """Like execute_write, for a statement with RETURNING: gives the first row."""
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ WRITE")
            return conn.execute(sql, params).fetchone()
