"""inotify watcher that turns file-system events into debounced batches.

The watchdog observer thread only records which library-relative files and
folders were touched; the main thread takes a batch once the folder has been
quiet for DEBOUNCE_SECONDS (or MAX_BATCH_SECONDS after the first event) and
syncs exactly those paths against the disk. Events are hints, not facts: the
sync always looks at the current state on disk, so lost or out-of-order events
only cost a little extra work.
"""
import logging
import os
import threading
import time

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from . import config
from .sync import is_audio

log = logging.getLogger(__name__)

# Event types that can change a track. "opened" and "closed_no_write" are
# ignored: the indexer's own tag reads cause them.
_RELEVANT = {"created", "modified", "moved", "deleted", "closed"}


class EventQueue:
    """Thread-safe, de-duplicating collection of touched paths."""

    def __init__(self):
        """Start empty; `_first` and `_last` are when the pending batch got its first and latest event."""
        self._cond = threading.Condition()
        self._files: set[str] = set()
        self._dirs: set[str] = set()
        self._first = 0.0
        self._last = 0.0

    def add(self, rel: str, is_dir: bool) -> None:
        """Note a touched library-relative file or folder (called on the watchdog thread)."""
        with self._cond:
            now = time.monotonic()
            if not (self._files or self._dirs):
                self._first = now
            self._last = now
            (self._dirs if is_dir else self._files).add(rel)
            self._cond.notify()

    def take(self, timeout: float) -> tuple[set[str], set[str]] | None:
        """Wait up to `timeout` seconds for a ready batch; None if there is none."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                now = time.monotonic()
                if self._files or self._dirs:
                    ready_at = min(self._last + config.DEBOUNCE_SECONDS,
                                   self._first + config.MAX_BATCH_SECONDS)
                    if now >= ready_at:
                        batch = (self._files, self._dirs)
                        self._files, self._dirs = set(), set()
                        return batch
                    wait = min(ready_at, deadline) - now
                else:
                    wait = deadline - now
                if wait <= 0:
                    return None
                self._cond.wait(wait)


class _Handler(FileSystemEventHandler):
    """Watchdog callback: puts the library-relative path of every relevant event on the queue."""

    def __init__(self, queue: EventQueue):
        """Remember the queue and the absolute path of the library root."""
        self.queue = queue
        self.root = os.path.abspath(str(config.MUSIC_ROOT))

    def _rel(self, path) -> str | None:
        """An event path relative to the library root ("" for the root itself).

        None for an empty path, one outside the library, or a name that is not
        UTF-8 (the database cannot store it; the full scan skips it the same way).
        """
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if not path:
            return None
        rel = os.path.relpath(path, self.root).replace(os.sep, "/")
        try:
            rel.encode("utf-8")
        except UnicodeEncodeError:
            log.warning("skipping a change to a non-UTF-8 name: %r", rel)
            return None
        return None if rel.startswith("..") else ("" if rel == "." else rel)

    def on_any_event(self, event: FileSystemEvent) -> None:
        """Queue what an event touched: audio files, and folders that were created, moved or deleted.

        A move queues both the old and the new path. Other files and other
        event types are ignored.
        """
        if event.event_type not in _RELEVANT:
            return
        paths = [event.src_path]
        if event.event_type == "moved":
            paths.append(event.dest_path)
        for path in paths:
            rel = self._rel(path)
            if rel is None:
                continue
            if event.is_directory:
                # A folder's own "modified" just means its listing changed; the
                # files inside report their own events.
                if event.event_type != "modified" and event.event_type != "closed":
                    self.queue.add(rel, is_dir=True)
            elif is_audio(rel):
                self.queue.add(rel, is_dir=False)


class BackgroundWatch:
    """Sets up the watch on a thread: one inotify watch per folder takes minutes
    on a big library with a cold cache, and the first scan should not wait.

    `ready` is set once setup finished; `observer` is None if it failed.
    """

    def __init__(self, queue: EventQueue):
        """Start the setup on a daemon thread and return at once."""
        self.queue = queue
        self.observer: Observer | None = None
        self.ready = threading.Event()
        threading.Thread(target=self._setup, name="watch-setup", daemon=True).start()

    def _setup(self) -> None:
        """Thread body: start the observer, then set `ready` whether that worked or not."""
        try:
            self.observer = start(self.queue)
        finally:
            self.ready.set()

    @property
    def alive(self) -> bool:
        """True while the observer thread is running (False before setup finished or after it failed)."""
        return self.observer is not None and self.observer.is_alive()

    def stop(self) -> None:
        """Stop the observer, if one was started."""
        if self.observer:
            self.observer.stop()


def start(queue: EventQueue) -> Observer | None:
    """Start a recursive inotify watch on the library; None if that fails."""
    observer = Observer()
    observer.schedule(_Handler(queue), str(config.MUSIC_ROOT), recursive=True)
    started = time.monotonic()
    try:
        observer.start()
    except OSError as exc:
        log.error("cannot watch %s (%s). Falling back to periodic scans only; "
                  "raise fs.inotify.max_user_watches on the host to enable watching.",
                  config.MUSIC_ROOT, exc)
        return None
    log.info("watching %s for changes (set up in %.1f s)", config.MUSIC_ROOT, time.monotonic() - started)
    return observer
