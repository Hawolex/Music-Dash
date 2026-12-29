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
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

# Empty conninfo: libpq reads PGHOST, PGUSER, PGPASSWORD ... from the environment.
pool = ConnectionPool(
    "",
    min_size=1,
    max_size=8,
    kwargs={"row_factory": dict_row, "application_name": "musicweb"},
    open=False,
)


def open_pool() -> None:
    """Open the pool at app start-up without waiting for the first connection, so
    start-up does not block on a database that is late."""
    pool.open(wait=False)


def close_pool() -> None:
    """Close every pooled connection at app shutdown."""
    pool.close()


def fetch_all(sql: str, params=None) -> list[dict]:
    """Run one read query and return all rows as dicts ([] when there are none).

    Runs in the role's default read-only transaction, so a statement that writes fails.
    """
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql: str, params=None) -> dict | None:
    """Like fetch_all, but only the first row as a dict, or None when there is none."""
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchone()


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
