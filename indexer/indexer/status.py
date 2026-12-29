"""Writes the single-row `index_status` table the web UI reads.

Updates are cheap but throttled during scans so a 27k-file scan does not turn
into 27k status writes.
"""
import logging
import time

import psycopg

log = logging.getLogger(__name__)

_COLUMNS = {"state", "scanning", "scan_kind", "scan_started_at", "scan_finished_at",
            "scan_seconds", "files_found", "files_todo", "files_done", "added", "updated",
            "removed", "last_sync_at", "last_change_at", "watching", "message"}


class Status:
    """Thin writer for index_status; each call sets the given columns."""

    def __init__(self, conn: psycopg.Connection):
        """Write through `conn`; `_last` is when the row was last written (for progress())."""
        self.conn = conn
        self._last = 0.0

    def set(self, **values) -> None:
        """Write the given columns of the status row now; the value "now" stores the current time.

        Raises ValueError for a column that is not in _COLUMNS. A database error
        is only logged.
        """
        unknown = set(values) - _COLUMNS
        if unknown:
            raise ValueError(f"unknown status columns: {sorted(unknown)}")
        # Column names come from the whitelist above, values are parameters.
        assigns = ", ".join(
            f"{k} = now()" if v == "now" else f"{k} = %({k})s" for k, v in values.items())
        params = {k: v for k, v in values.items() if v != "now"}
        try:
            self.conn.execute(f"UPDATE index_status SET {assigns}, updated_at = now() WHERE id = 1", params)
        except psycopg.Error as exc:  # status is cosmetic: never let it stop a sync
            log.warning("could not update index_status: %s", exc)
        self._last = time.monotonic()

    def progress(self, every: float = 2.0, **values) -> None:
        """Like set(), but at most once per `every` seconds."""
        if time.monotonic() - self._last >= every:
            self.set(**values)
