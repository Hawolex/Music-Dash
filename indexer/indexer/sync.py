"""Bring the `tracks` table in line with what is on disk.

One algorithm serves every case: compare the files under a folder with the
rows under the same path prefix by (path, size, mtime), read tags only for new
or changed files, upsert those rows and delete rows whose file is gone. A new
file that is clearly an existing row's file under a new path (same name, size
and mtime, old file gone) is a move: the row is re-pointed, no tags are read.

  * full scan  -> the folder is the library root (start-up, periodic reconcile, "Sync now")
  * watcher    -> the folders and single files touched by a batch of events

Everything runs on one thread with one connection; only listing folders,
checking size/mtime and reading tags fan out to thread pools (they are
IO-bound, and the library sits on a slow ZFS pool).
"""
import datetime
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import psycopg

from . import config, store
from .status import Status
from .tags import clean, mtime_utc, path_columns, read_row

log = logging.getLogger(__name__)


@dataclass
class Result:
    """Counters of one sync: files seen on disk, rows added/updated/removed/moved, files that could not be read."""

    found: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    moved: int = 0
    failed: int = 0

    @property
    def changed(self) -> int:
        """How many rows the sync touched (0 = the database already matched the disk)."""
        return self.added + self.updated + self.removed + self.moved


class LibraryUnavailable(RuntimeError):
    """The library root is missing, unreadable, or empty while the DB has rows: refuse to wipe."""


def _has_entries(folder) -> bool:
    """Whether the folder exists and holds at least one entry (an unmounted library is an empty folder)."""
    try:
        with os.scandir(folder) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def is_audio(name: str) -> bool:
    """True when the file name ends in one of AUDIO_EXTS (any case), i.e. it counts as a track."""
    return name.lower().endswith(config.AUDIO_EXTS)


def _unchanged(known, st: os.stat_result) -> bool:
    """True when the row's (size, mtime) `known` equals the file's stat, so its tags need no re-read.

    False for a file without a row (`known` is None). mtime may differ by under a millisecond.
    """
    if known is None:
        return False
    size, mtime = known
    if size != st.st_size or mtime is None:
        return False
    return abs((mtime - mtime_utc(st)).total_seconds()) < 0.001


def walk(prefix: str = "", on_progress=None) -> dict[str, os.stat_result]:
    """{relative path: stat} of every audio file under MUSIC_ROOT/prefix.

    Listing folders is cheap (no stat per file); the per-file stat is what costs
    on a cold ZFS pool, so those run in parallel.
    """
    names = list_audio(prefix, on_progress)
    root = str(config.MUSIC_ROOT)
    if len(names) > 1000:
        log.info("checking size and mtime of %d files", len(names))

    def stat(rel: str):
        """(relative path, stat result), with None for a file that cannot be stat'ed."""
        try:
            return rel, os.stat(os.path.join(root, rel))
        except OSError:
            return rel, None  # vanished while walking; the watcher will tell us

    with ThreadPoolExecutor(config.SCAN_WORKERS * 2, thread_name_prefix="stat") as pool:
        return {rel: st for rel, st in pool.map(stat, names) if st is not None}


def list_audio(prefix: str = "", on_progress=None) -> list[str]:
    """Relative paths of every audio file under MUSIC_ROOT/prefix, sorted.

    Folders are listed level by level, many at a time: on a cold ZFS pool each
    listing waits on disk metadata, so parallel listing is several times faster
    than a sequential os.walk. Symlinked folders are not followed.
    """
    root = str(config.MUSIC_ROOT)
    base = os.path.join(root, prefix) if prefix else root
    found: list[str] = []

    def list_dir(path: str) -> tuple[list[str], list[str]]:
        """(sub-folders, audio files) directly inside `path`, as full paths.

        A folder that cannot be listed gives what was read so far (usually nothing) and a log line.
        """
        dirs, files = [], []
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs.append(entry.path)
                        elif is_audio(entry.name) and entry.is_file():
                            files.append(entry.path)
                    except OSError:
                        continue
        except OSError as err:
            # A folder removed while walking is normal (an organiser moving albums);
            # its rows are handled by the delete step or the watcher.
            level = logging.DEBUG if isinstance(err, FileNotFoundError) else logging.WARNING
            log.log(level, "cannot list %s: %s", path, err.strerror)
        return dirs, files

    with ThreadPoolExecutor(config.SCAN_WORKERS * 2, thread_name_prefix="list") as pool:
        level = [base]
        while level:
            next_level: list[str] = []
            for dirs, files in pool.map(list_dir, level):
                next_level.extend(dirs)
                for full in files:
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    try:
                        rel.encode("utf-8")
                    except UnicodeEncodeError:
                        log.warning("skipping file with a non-UTF-8 name: %r", rel)
                        continue
                    found.append(rel)
                if on_progress:
                    on_progress(len(found))
            level = next_level
    found.sort()
    return found


class Syncer:
    """Applies disk state to the database and reports progress."""

    def __init__(self, conn: psycopg.Connection, status: Status):
        """Read and write through `conn`; report progress through `status`."""
        self.conn = conn
        self.status = status

    # ------------------------------------------------------------------ scans
    def full_scan(self, kind: str) -> Result:
        """Reconcile the whole library. `kind` is initial | reconcile | manual."""
        root = config.MUSIC_ROOT
        started = time.monotonic()
        log.info("%s scan of %s started", kind, root)
        self.status.set(state="scanning", scanning=True, scan_kind=kind, scan_started_at="now",
                        files_found=0, files_todo=0, files_done=0, added=0, updated=0, removed=0,
                        message=None)
        try:
            result = self._scan(kind)
        except Exception as exc:
            self.status.set(state="error", scanning=False, message=str(exc)[:500])
            raise
        seconds = time.monotonic() - started
        self.status.set(scanning=False, scan_finished_at="now", scan_seconds=round(seconds, 1),
                        last_sync_at="now", added=result.added, updated=result.updated,
                        removed=result.removed, message=None)
        log.info("%s scan done in %s: %d files, %d added, %d updated, %d removed, %d unreadable; %d rows",
                 kind, _hms(seconds), result.found, result.added, result.updated, result.removed,
                 result.failed, store.track_count(self.conn))
        return result

    def _scan(self, kind: str) -> Result:
        """The work of full_scan: list every audio file and apply that against every row.

        Raises LibraryUnavailable when the root is not a folder, when this
        process may not read it (the wrong PUID/PGID), or when it has no audio
        file while the database has rows (an unmounted library must not empty
        the table).
        """
        if not config.MUSIC_ROOT.is_dir():
            raise LibraryUnavailable(f"music folder {config.MUSIC_ROOT} is not mounted")
        if not os.access(config.MUSIC_ROOT, os.R_OK | os.X_OK):
            raise LibraryUnavailable(
                f"the music folder (MUSIC_DIR, mounted at {config.MUSIC_ROOT}) cannot be read by user "
                f"{os.getuid()}:{os.getgid()}: give that user access to it, or set PUID/PGID in .env to its owner")
        known = store.current_index(self.conn)
        walked_log = [time.monotonic()]

        def walk_progress(n: int) -> None:
            """Show the number of files found so far in the status row, and in the log every 30 s."""
            self.status.progress(files_found=n)
            if time.monotonic() - walked_log[0] >= 30:
                walked_log[0] = time.monotonic()
                log.info("%s scan: %d audio files found so far", kind, n)

        on_disk = walk("", walk_progress)
        if not on_disk and known:
            raise LibraryUnavailable(
                f"no audio files under {config.MUSIC_ROOT} but {len(known)} rows in the database; "
                "refusing to delete them (is the folder mounted?)")
        log.info("%s scan: %d audio files on disk, %d rows in the database", kind, len(on_disk), len(known))
        return self._apply(on_disk, known, label=f"{kind} scan", report=True)

    def sync_paths(self, files: set[str], dirs: set[str]) -> Result:
        """Sync the given library-relative files and folders (from the watcher).

        Raises LibraryUnavailable when everything the batch names is gone and
        the library root itself is missing or empty: that is an unmounted
        library, not a deletion, and must not remove the rows.
        """
        dirs = _outermost(dirs)
        files = {f for f in files if not any(_under(f, d) for d in dirs)}
        if any(d in ("", ".") for d in dirs):
            return self.full_scan("reconcile")
        # All folders and files of the batch in one pass, so a file moved from
        # one folder to another is seen as a move (no tag read) rather than as
        # a delete plus a new file.
        on_disk: dict = {}
        known: dict = {}
        for d in sorted(dirs):
            on_disk.update(walk(d))
            known.update(store.current_index(self.conn, d))
        for rel in files:
            try:
                on_disk[rel] = os.stat(os.path.join(config.MUSIC_ROOT, rel))
            except OSError:
                pass
        known.update(store.row_state(self.conn, sorted(files)))
        if known and not on_disk and not _has_entries(config.MUSIC_ROOT):
            raise LibraryUnavailable(
                f"{config.MUSIC_ROOT} is missing or empty while {len(known)} changed files have rows; "
                "refusing to delete them (is the folder mounted?)")
        total = self._apply(on_disk, known, label="changes")
        if total.changed:
            log.info("watch: %d added, %d updated, %d moved, %d removed (%d folders, %d files)",
                     total.added, total.updated, total.moved, total.removed, len(dirs), len(files))
        self.status.set(last_sync_at="now")
        return total

    # ------------------------------------------------------------------ core
    def _apply(self, on_disk: dict, known: dict, *, label: str, report: bool = False) -> Result:
        """Upsert new/changed files in `on_disk`, delete `known` paths not on disk."""
        result = Result(found=len(on_disk))
        todo = [(rel, st) for rel, st in on_disk.items() if not _unchanged(known.get(rel), st)]
        gone = [p for p in known if p not in on_disk]

        moves = self._find_moves([(rel, st) for rel, st in todo if rel not in known], on_disk)
        if moves:
            result.moved = store.move(self.conn, [(old, path_columns(new)) for old, new in moves])
            moved_new = {new for _, new in moves}
            moved_old = {old for old, _ in moves}
            todo = [(rel, st) for rel, st in todo if rel not in moved_new]
            gone = [p for p in gone if p not in moved_old]
            log.info("%s: %d files moved or renamed (rows re-pointed, no tag read)", label, result.moved)

        # A big batch of changes (e.g. after sorting) shows progress like a scan.
        big = not report and len(todo) > 100
        if big:
            report = True
            self.status.set(state="scanning", scanning=True, scan_kind="changes", scan_started_at="now")
        if report:
            self.status.set(files_found=len(on_disk), files_todo=len(todo), files_done=0)
            if todo:
                log.info("%s: %d new or changed files to read", label, len(todo))

        if todo:
            self._read_and_store(todo, known, result, label, report)
        if gone:
            # Re-check: a file may have reappeared since the walk.
            gone = [p for p in gone if not os.path.exists(os.path.join(config.MUSIC_ROOT, p))]
            result.removed = store.delete(self.conn, gone)
        if big:
            self.status.set(scanning=False, scan_finished_at="now", added=result.added,
                            updated=result.updated, removed=result.removed)
        if result.changed:
            self.status.set(last_change_at="now")
        return result

    def _find_moves(self, new: list, on_disk: dict) -> list[tuple[str, str]]:
        """(old_path, new_path) for new files that are an existing row whose file has gone.

        Matched on file name + size + mtime (a rename keeps mtime); only an
        unambiguous match counts, and the old file must really be gone.
        """
        if not new:
            return []
        root = str(config.MUSIC_ROOT)
        rows = store.by_name_size(self.conn, [(clean(os.path.basename(rel)), st.st_size) for rel, st in new])
        by_key: dict = {}
        for path, filename, size, mtime in rows:
            if path not in on_disk:
                by_key.setdefault((filename, size), []).append((path, mtime))
        moves, used = [], set()
        for rel, st in new:
            m = mtime_utc(st)
            options = [p for p, mt in by_key.get((clean(os.path.basename(rel)), st.st_size), [])
                       if p not in used and mt is not None and abs((mt - m).total_seconds()) < 1
                       and not os.path.exists(os.path.join(root, p))]
            if len(options) == 1:
                moves.append((options[0], rel))
                used.add(options[0])
        return moves

    def _read_and_store(self, todo, known, result: Result, label: str, report: bool) -> None:
        """Read the tags of the `todo` files in parallel and upsert them, BATCH_ROWS rows at a time.

        Counts added / updated / failed in `result` (updated = the path already
        had a row). A file whose row cannot be built is logged and skipped. With
        `report`, progress goes to the status row and, every 30 s, to the log.
        """
        root = str(config.MUSIC_ROOT)
        started = last_log = time.monotonic()
        batch: list[tuple] = []
        done = 0

        def read(item):
            """(path, row) for one (path, stat) item; the row is None when it could not be built."""
            rel, st = item
            try:
                return rel, read_row(root, rel, st)
            except Exception as exc:
                log.warning("cannot index %s: %s", rel, exc)
                return rel, None

        def flush() -> None:
            """Write the collected rows to the database and empty the batch."""
            store.upsert(self.conn, batch)
            batch.clear()

        pool = ThreadPoolExecutor(config.SCAN_WORKERS, thread_name_prefix="tags")
        try:
            for rel, row in pool.map(read, todo):
                done += 1
                if row is None:
                    result.failed += 1
                else:
                    batch.append(row)
                    if rel in known:
                        result.updated += 1
                    else:
                        result.added += 1
                if len(batch) >= config.BATCH_ROWS:
                    flush()
                if report:
                    self.status.progress(files_done=done, added=result.added, updated=result.updated)
                    now = time.monotonic()
                    if now - last_log >= 30 or done == len(todo):
                        last_log = now
                        rate = done / max(now - started, 1e-6)
                        eta = (len(todo) - done) / rate if rate else 0
                        log.info("%s: read %d/%d (%.1f files/s, ETA %s)",
                                 label, done, len(todo), rate, _hms(eta))
            flush()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if report:
            self.status.set(files_done=done, added=result.added, updated=result.updated)


# ---------------------------------------------------------------------- helpers
def _under(path: str, folder: str) -> bool:
    """True when `path` lies inside `folder` (both library-relative, "/" separated)."""
    return path.startswith(folder.rstrip("/") + "/")


def _outermost(dirs: set[str]) -> set[str]:
    """Drop folders that lie inside another folder of the set."""
    keep: set[str] = set()
    for d in sorted(dirs, key=len):
        if not any(d == k or _under(d, k) for k in keep):
            keep.add(d)
    return keep


def _hms(seconds: float) -> str:
    """Seconds as H:MM:SS, for log lines."""
    return str(datetime.timedelta(seconds=int(seconds)))
