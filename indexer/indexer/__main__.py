"""Command line entry point.

  python -m indexer run     daemon: initial/reconcile scan, then watch + periodic reconcile
  python -m indexer sync    one full reconcile, then exit (waits for a running scan)
  python -m indexer health  exit 0 when the database answers and the indexer is not in error
"""
import logging
import signal
import sys
import time

from . import config, store, watcher
from .status import Status
from .sync import LibraryUnavailable, Syncer

log = logging.getLogger("indexer")


def _setup_logging() -> None:
    """Log to stdout with timestamps at LOG_LEVEL; keep the chatty watchdog library at WARNING."""
    logging.basicConfig(level=config.LOG_LEVEL, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("watchdog").setLevel(logging.WARNING)


def _locked(conn, fn, *args):
    """Run fn while holding the scan lock, so daemon and one-off syncs never overlap."""
    store.try_scan_lock(conn, wait=True)
    try:
        return fn(*args)
    finally:
        store.release_scan_lock(conn)


def run() -> None:
    """The daemon: apply the schema, then loop forever keeping `tracks` in step with the folder.

    A full scan runs when one is due: at start-up, every RECONCILE_HOURS, on
    "Sync now" from the web UI, once the watch is completely set up, and five
    minutes after a scan that found the library unavailable. In between, the
    batches of watcher events are synced, and a watcher that died is restarted.
    Ends only on SIGTERM or an error; the status row is then set to "stopped".
    """
    conn = store.connect()
    store.apply_schema(conn)
    status = Status(conn)
    syncer = Syncer(conn, status)

    def stop(signum, _frame):
        """SIGTERM handler: leave through SystemExit so the `finally` below cleans up."""
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)

    # The watch is set up in the background while the first scan runs; events
    # from folders already watched are queued and synced after the scan. Once
    # the watch is complete, one more (cheap, stat-only) reconcile covers
    # changes made to folders before they were watched.
    queue = watcher.EventQueue()
    watch = watcher.BackgroundWatch(queue) if config.WATCH else None
    watch_pending = watch is not None
    idle_state = "polling"
    status.set(state="starting", watching=False)

    period = config.RECONCILE_HOURS * 3600
    retry = 300.0  # seconds before retrying a scan that failed
    kind = "initial" if store.track_count(conn) == 0 else "reconcile"
    next_scan = time.monotonic()
    handled_request = store.sync_requested_at(conn)
    try:
        while True:
            # "Sync now" from the web UI: run a full re-check right away.
            requested = store.sync_requested_at(conn)
            if requested and (handled_request is None or requested > handled_request):
                handled_request = requested
                log.info("sync requested from the web UI")
                kind, next_scan = "manual", time.monotonic()

            if watch_pending and watch.ready.is_set():
                watch_pending = False
                idle_state = "watching" if watch.alive else "polling"
                status.set(watching=watch.alive)
                if watch.alive:
                    next_scan = time.monotonic()  # catch up on the setup window

            if time.monotonic() >= next_scan:
                try:
                    _locked(conn, syncer.full_scan, kind)
                    status.set(state=idle_state)
                    next_scan = time.monotonic() + period if period > 0 else float("inf")
                    kind = "reconcile"
                except LibraryUnavailable as exc:
                    log.error("%s; retrying in %d s", exc, retry)
                    next_scan = time.monotonic() + retry
                continue  # re-check the watch before waiting

            wait = 5.0  # also how quickly a "Sync now" request is noticed
            batch = queue.take(timeout=max(1.0, min(next_scan - time.monotonic(), wait)))
            if batch:
                files, dirs = batch
                try:
                    _locked(conn, syncer.sync_paths, files, dirs)
                    status.set(state=idle_state)
                except LibraryUnavailable as exc:
                    # The batch is dropped; the full scan that follows finds its changes.
                    log.error("%s; retrying in %d s", exc, retry)
                    next_scan = time.monotonic() + retry

            if watch and not watch_pending and watch.observer and not watch.alive:
                log.error("watcher stopped; restarting it")
                watch = watcher.BackgroundWatch(queue)
                watch_pending = True
                idle_state = "polling"
                status.set(state=idle_state, watching=False)
    finally:
        status.set(state="stopped", scanning=False, watching=False)
        if watch:
            watch.stop()
        conn.close()


def sync_once() -> int:
    """One full scan (kind "manual"), after waiting for any running scan; returns the exit code.

    1 when the library is unavailable, else 0. The scan leaves the status state
    at "scanning", so it is put back to what the daemon shows (watching or polling).
    """
    conn = store.connect()
    store.apply_schema(conn)
    status = Status(conn)
    try:
        _locked(conn, Syncer(conn, status).full_scan, "manual")
    except LibraryUnavailable as exc:
        log.error("%s", exc)
        return 1
    watching = conn.execute("SELECT watching FROM index_status WHERE id = 1").fetchone()[0]
    status.set(state="watching" if watching else "polling")
    conn.close()
    return 0


def health() -> int:
    """Container health check: 0 when the database answers and the status is not "error", else 1.

    Does not wait for the database; the reason for a failure is printed.
    """
    try:
        conn = store.connect(retry_seconds=0)
        state = conn.execute("SELECT state FROM index_status WHERE id = 1").fetchone()
        conn.close()
    except Exception as exc:
        print(f"unhealthy: {exc}")
        return 1
    if state and state[0] == "error":
        print("unhealthy: indexer reports an error")
        return 1
    return 0


def main(argv: list[str]) -> int:
    """Run the command named by the first argument (run | sync | health; default run).

    Returns the process exit code; an unknown command prints the usage and returns 2.
    """
    _setup_logging()
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "run":
        run()
    elif cmd == "sync":
        return sync_once()
    elif cmd == "health":
        return health()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
