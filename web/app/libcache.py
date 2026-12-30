"""Answers worked out from the whole library, kept in this worker's memory until
the library changes.

The indexer moves index_status.last_change_at whenever it writes or removes a
track row, so that time is the library's version. It is read at most once per
STAMP_SECONDS; an answer computed under an older version is computed again.
Only for answers that are the same for every user (no stars, ratings or plays).

After a change, the answers asked for in the last half hour are worked out again
in the background once the library has been quiet for WARM_QUIET_SECONDS (a scan
or an import moves the version many times), so the first visitor after a scan
does not wait for them (the statistics page took a second, the music apps' album
lists half a second).

Some answers are kept for good (remember(..., keep=True)): the size limit never
pushes them out and every warming works them out again, and prime() works them
out when a worker starts, as each worker has its own memory.
"""
import logging
import threading
import time

from .db import fetch_one

log = logging.getLogger("musicweb.libcache")

STAMP_SECONDS = 2.0
MAX_ENTRIES = 256
WARM_POLL_SECONDS = 5.0     # how often the background thread looks at the version
WARM_QUIET_SECONDS = 10.0   # the version must stay the same this long before warming
WARM_USED_SECONDS = 1800.0  # only answers asked for within this time are warmed
WARM_MAX = 40               # at most this many answers per warming
USED_MAX = 200              # at most this many keys remembered for warming (oldest go)

_lock = threading.Lock()
_stamp = None
_stamp_read = 0.0
_store: dict = {}
_used: dict = {}            # key -> (compute, when it was last asked for)
_warmer: threading.Thread | None = None
_kept: set = set()          # keys the size limit leaves alone and every warming redoes


def version():
    """The library's version: index_status.last_change_at, re-read every STAMP_SECONDS."""
    global _stamp, _stamp_read
    now = time.monotonic()
    if now - _stamp_read > STAMP_SECONDS:
        row = fetch_one("SELECT last_change_at FROM index_status WHERE id = 1")
        with _lock:
            _stamp, _stamp_read = (row["last_change_at"] if row else None), now
    return _stamp


def remember(key, compute, keep: bool = False):
    """compute()'s answer for `key`, from memory when the library has not changed since.
    With `keep`, the answer is never pushed out by the size limit and is worked out
    again after each library change (for the few answers every page needs)."""
    if keep:
        _kept.add(key)
    _note_use(key, compute)
    stamp = version()
    hit = _store.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    value = compute()
    _put(key, stamp, value)
    return value


def track_count() -> int:
    """Number of songs in the library; counted again only after the library changed
    (a count over every row costs ~12 ms on a big library, and the status is polled)."""
    return remember("track-count", lambda: fetch_one("SELECT count(*) AS n FROM tracks")["n"])


def _put(key, stamp, value) -> None:
    """Keep `value` for `key` under library version `stamp` (when full, the oldest
    entry that is not a kept one goes)."""
    with _lock:
        _store.pop(key, None)
        while len(_store) >= MAX_ENTRIES:
            old = next((k for k in _store if k not in _kept), None)
            if old is None:
                break
            _store.pop(old)
        _store[key] = (stamp, value)


def _note_use(key, compute) -> None:
    """Remember that `key` was asked for now (and how to work it out); start the warmer once."""
    global _warmer
    _used.pop(key, None)
    _used[key] = (compute, time.monotonic())
    while len(_used) > USED_MAX:   # in order of last use: the first is the oldest
        try:
            _used.pop(next(iter(_used)))
        except (StopIteration, KeyError, RuntimeError):
            break
    if _warmer is None:
        with _lock:
            if _warmer is None:
                _warmer = threading.Thread(target=_warm_loop, name="libcache-warm", daemon=True)
                _warmer.start()


def _warm_loop() -> None:
    """Background thread: after each library change that has settled, work out again
    the answers asked for lately (newest first), unless one is already up to date."""
    seen, since, warmed = None, time.monotonic(), None
    while True:
        time.sleep(WARM_POLL_SECONDS)
        try:
            stamp, now = version(), time.monotonic()
            if stamp != seen:
                seen, since = stamp, now
                continue
            if stamp == warmed or now - since < WARM_QUIET_SECONDS:
                continue
            warmed = stamp
            for key in [k for k, (_, at) in list(_used.items()) if now - at > WARM_USED_SECONDS and k not in _kept]:
                _used.pop(key, None)
            kept = [kv for kv in list(_used.items()) if kv[0] in _kept]
            rest = sorted((kv for kv in list(_used.items()) if kv[0] not in _kept), key=lambda kv: kv[1][1], reverse=True)
            lately = kept + rest[:WARM_MAX]
            for key, (compute, _) in lately:
                hit = _store.get(key)
                if hit is not None and hit[0] == stamp:
                    continue
                if version() != stamp:
                    break  # changed again: wait until it settles
                try:
                    _put(key, stamp, compute())
                except Exception as err:  # one failed answer does not stop the others
                    log.warning("warming %s failed: %s", key, err)
        except Exception as err:  # a failed warming only costs the next visitor the wait
            log.warning("warming the library answers failed: %s", err)


def prime(*calls) -> None:
    """Work out the given answers in the background now (each call is an endpoint
    function that uses remember), so the first visitor to this worker does not
    wait for them. A failure only costs that visitor the wait."""
    def run():
        """Call each in turn; one that fails does not stop the others."""
        for call in calls:
            try:
                call()
            except Exception as err:  # noqa: BLE001 - priming is only a head start
                log.warning("priming %s failed: %s", getattr(call, "__name__", call), err)
    threading.Thread(target=run, name="libcache-prime", daemon=True).start()
