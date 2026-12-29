"""Podcast subscriptions: the database side, downloads and the background refresher.

A podcast keeps its next `keep` unplayed episodes (the newest ones, or from a
chosen episode onward: RANKED) downloaded under PODCASTS_ROOT as
"<podcast id>/<episode id>.<ext>", plus the next BUFFER unplayed episodes
beyond those and the BUFFER most recently finished ones. Other files are
deleted once the episode is finished, or when it is not on the iPod; an episode
that is on the iPod and not finished is never cleaned up (see podcastipod.py
for the iPod rules). Subscriptions and listening state are shared by all users.

The refresher thread runs in every uvicorn worker, but only the one holding a
Postgres advisory lock (on its own connection) does any work.

Feed parsing is in podcastfeed.py, the HTTP API in podcastsapi.py.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from . import podcastfeed
from .db import execute_write, fetch_all, fetch_one

log = logging.getLogger("musicweb.podcasts")

ROOT = Path(os.environ.get("PODCASTS_ROOT", "/podcasts"))
REFRESH_HOURS = float(os.environ.get("PODCAST_REFRESH_HOURS", "3"))
LOOP_SECONDS = 30
LOCK_KEY = 0x4D44504F                  # "MDPO": one refresher across workers
MAX_EPISODE_BYTES = 2 * 1024 ** 3
RETRY_SECONDS = 30 * 60                # wait this long after a failed download
# Files kept on disk around the keep-N window: the next BUFFER unplayed episodes
# beyond it are downloaded ahead, and the BUFFER most recently finished ones are
# kept, so moving the window or un-marking an episode needs no new download.
BUFFER = max(0, int(os.environ.get("PODCAST_BUFFER", "10")))

# Every episode with its rank among the podcast's *unplayed* episodes (1 = next
# in line) and whether it falls inside keep-N. With direction 'newest' the newest
# unplayed episode is first; with 'forward' the oldest unplayed episode from the
# start episode onward is first. Played episodes have no rank and are never kept,
# so finishing one moves the window along. `buffered`: beyond the window, up to
# BUFFER past the widest window any iPod has for this podcast (podcast_devices:
# an iPod may carry more episodes than the podcast's own keep, and those must be
# downloaded too); `recent`: among the BUFFER last finished ones (file kept
# either way).
RANKED = f"""
    SELECT e.*, p.keep, p.auto_sync, p.direction, p.start_episode_id, p.feed_url,
           p.title AS podcast_title, p.author AS podcast_author,
           r.rank, coalesce(r.rank <= p.keep, false) AS kept,
           coalesce(r.rank > p.keep AND r.rank <= greatest(p.keep, coalesce(w.keep_max, 0)) + {BUFFER}, false) AS buffered,
           coalesce(q.played_rank <= {BUFFER}, false) AS recent
    FROM episodes e
    JOIN podcasts p ON p.id = e.podcast_id
    LEFT JOIN (
        SELECT podcast_id, max(keep) AS keep_max FROM podcast_devices WHERE enabled AND keep IS NOT NULL GROUP BY podcast_id
    ) w ON w.podcast_id = p.id
    LEFT JOIN (
        SELECT id, row_number() OVER (PARTITION BY podcast_id ORDER BY
                   greatest(web_at, state_at) DESC NULLS LAST, published DESC NULLS LAST, id DESC) AS played_rank
        FROM episodes WHERE played
    ) q ON q.id = e.id
    LEFT JOIN (
        SELECT e2.id,
               row_number() OVER (PARTITION BY e2.podcast_id ORDER BY
                   CASE WHEN p2.direction = 'forward' THEN coalesce(e2.published, 'epoch'::timestamptz) END ASC,
                   CASE WHEN p2.direction = 'forward' THEN e2.id END ASC,
                   e2.published DESC NULLS LAST, e2.id DESC) AS rank
        FROM episodes e2
        JOIN podcasts p2 ON p2.id = e2.podcast_id
        LEFT JOIN episodes s ON s.id = p2.start_episode_id AND s.podcast_id = p2.id
        WHERE NOT e2.played
          AND (p2.direction <> 'forward' OR s.id IS NULL
               OR (coalesce(e2.published, 'epoch'::timestamptz), e2.id) >= (coalesce(s.published, 'epoch'::timestamptz), s.id))
    ) r ON r.id = e.id"""

# Episode order for listing: always newest first, whatever direction the
# podcast is synced in (the direction only decides the keep-N window, RANKED).
LIST_ORDER = "published DESC NULLS LAST, id DESC"


# --------------------------------------------------------------------------- files

def episode_path(row: dict) -> Path | None:
    """Absolute path of a downloaded episode (None when not downloaded or unsafe)."""
    rel = row.get("file")
    if not rel:
        return None
    path = (ROOT / rel).resolve()
    if ROOT.resolve() not in path.parents:
        return None
    return path


def cover_path(podcast_id: int) -> Path:
    """Where the podcast's artwork is kept (an image of whatever type the feed gave); the file may not exist."""
    return ROOT / str(int(podcast_id)) / "cover.img"


def _download(url: str, target: Path, limit: int = MAX_EPISODE_BYTES, typed: bool = False) -> tuple[Path, int]:
    """Stream `url` to a temp file next to `target`, then rename. Returns the
    file written and its size.

    With `typed`, a URL that does not end in a known audio extension gets its
    extension from the Content-Type the server answers with (an .m4a episode
    behind a "/download?id=7" link is then not stored as .mp3)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.part")
    size = 0
    try:
        with podcastfeed.open_url(url, timeout=60) as res, open(tmp, "wb") as fh:
            if typed and not podcastfeed.url_extension(url):
                target = target.with_suffix("." + podcastfeed.extension(url, res.headers.get("Content-Type", "")))
            while True:
                chunk = res.read(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise podcastfeed.FeedError("Download too large.")
                fh.write(chunk)
        if size == 0:
            raise podcastfeed.FeedError("Empty download.")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target, size


# --------------------------------------------------------------------------- feed -> database

def store_feed(podcast_id: int, feed: podcastfeed.Feed) -> int:
    """Update the podcast's details and insert/refresh its episodes. Returns new episodes."""
    execute_write(
        """UPDATE podcasts SET title = %(t)s, author = %(a)s, description = %(d)s, image_url = %(i)s,
                  checked_at = now(), error = NULL WHERE id = %(id)s""",
        {"id": podcast_id, "t": feed.title, "a": feed.author, "d": feed.description, "i": feed.image_url})
    known = {r["guid"]: (r["title"], r["url"], r["published"], r["description"] or "", r["duration_s"])
             for r in fetch_all("SELECT guid, title, url, published, description, duration_s FROM episodes "
                                "WHERE podcast_id = %(p)s", {"p": podcast_id})}
    new = 0
    for ep in feed.episodes:
        # Unchanged: same title, link, date and show notes, and no new length
        # (a feed without a length keeps the one we have).
        if known.get(ep.guid) == (ep.title, ep.url, ep.published, ep.description,
                                  ep.duration_s or known.get(ep.guid, (None,) * 5)[4]):
            continue
        params = {"p": podcast_id, "g": ep.guid, "t": ep.title, "d": ep.description, "pub": ep.published,
                  "u": ep.url, "s": ep.size or None, "dur": ep.duration_s or None}
        if execute_write("""INSERT INTO episodes (podcast_id, guid, title, description, published, url, size, duration_s)
                            VALUES (%(p)s, %(g)s, %(t)s, %(d)s, %(pub)s, %(u)s, %(s)s, %(dur)s)
                            ON CONFLICT (podcast_id, guid) DO NOTHING""", params):
            new += 1
        else:
            execute_write("""UPDATE episodes SET title = %(t)s, description = %(d)s, published = %(pub)s,
                                    url = %(u)s, duration_s = coalesce(%(dur)s, duration_s),
                                    size = CASE WHEN file IS NULL THEN %(s)s ELSE size END
                             WHERE podcast_id = %(p)s AND guid = %(g)s""", params)
    return new


def subscribe(feed_url: str) -> dict:
    """Fetch, parse and store a feed; returns the podcast row (existing if already subscribed)."""
    url = podcastfeed.check_url(feed_url)
    feed = podcastfeed.parse(podcastfeed.fetch(url))
    execute_write("INSERT INTO podcasts (feed_url, title) VALUES (%(u)s, %(t)s) ON CONFLICT (feed_url) DO NOTHING",
                  {"u": url, "t": feed.title})
    row = fetch_one("SELECT * FROM podcasts WHERE feed_url = %(u)s", {"u": url})
    store_feed(row["id"], feed)
    _fetch_cover(row["id"], feed.image_url)
    return fetch_one("SELECT * FROM podcasts WHERE id = %(id)s", {"id": row["id"]})


def refresh(podcast_id: int) -> int:
    """Re-read one feed. Returns the number of new episodes; errors are stored on the podcast."""
    row = fetch_one("SELECT id, feed_url FROM podcasts WHERE id = %(id)s", {"id": podcast_id})
    if not row:
        return 0
    try:
        feed = podcastfeed.parse(podcastfeed.fetch(row["feed_url"]))
    except podcastfeed.FeedError as exc:
        execute_write("UPDATE podcasts SET checked_at = now(), error = %(e)s WHERE id = %(id)s",
                      {"id": podcast_id, "e": str(exc)[:500]})
        raise
    new = store_feed(podcast_id, feed)
    if not cover_path(podcast_id).exists():
        _fetch_cover(podcast_id, feed.image_url)
    return new


def _fetch_cover(podcast_id: int, url: str) -> None:
    """Download the podcast's artwork to cover_path (10 MiB at most). A failure is only logged."""
    if not url:
        return
    try:
        _download(url, cover_path(podcast_id), limit=10 * 1024 * 1024)
    except Exception as exc:  # artwork is optional
        log.info("no cover for podcast %s: %s", podcast_id, exc)


def unsubscribe(podcast_id: int) -> bool:
    """Delete a podcast, its episodes (cascade) and its downloaded files."""
    if not execute_write("DELETE FROM podcasts WHERE id = %(id)s", {"id": podcast_id}):
        return False
    folder = ROOT / str(int(podcast_id))
    if folder.is_dir():
        for f in folder.iterdir():
            f.unlink(missing_ok=True)
        folder.rmdir()
    return True


# --------------------------------------------------------------------------- downloads + cleanup

_failed: dict[int, float] = {}   # episode id -> monotonic time of the last failed download


def download_pending() -> int:
    """Download the keep-N episodes of every podcast that are not on disk yet,
    then the BUFFER beyond them (window first, in listening order)."""
    rows = fetch_all(f"SELECT * FROM ({RANKED}) x WHERE (kept OR buffered) AND file IS NULL AND NOT played ORDER BY rank")
    done = 0
    for r in rows:
        if time.monotonic() - _failed.get(r["id"], -1e9) < RETRY_SECONDS:
            continue
        ext = podcastfeed.extension(r["url"])
        try:
            path, size = _download(r["url"], ROOT / f"{int(r['podcast_id'])}/{int(r['id'])}.{ext}", typed=True)
        except Exception as exc:
            _failed[r["id"]] = time.monotonic()
            log.warning("episode %s download failed: %s", r["id"], exc)
            continue
        _failed.pop(r["id"], None)
        rel = path.relative_to(ROOT).as_posix()
        execute_write("UPDATE episodes SET file = %(f)s, size = %(s)s, downloaded_at = now() WHERE id = %(id)s",
                      {"f": rel, "s": size, "id": r["id"]})
        log.info("downloaded episode %s (%s, %d bytes)", r["id"], r["title"], size)
        done += 1
    return done


def removable(row: dict) -> bool:
    """A downloaded file may go once it is outside keep-N and its buffers (the
    BUFFER ahead and the BUFFER last finished) and finished or not on the iPod.
    An unfinished episode that is on the iPod keeps its file."""
    if not row.get("file") or row["kept"] or row.get("buffered") or row.get("recent"):
        return False
    return bool(row["played"] or not row["on_ipod"])


def cleanup() -> int:
    """Delete downloaded files that `removable` allows."""
    rows = fetch_all(f"SELECT * FROM ({RANKED}) x WHERE file IS NOT NULL AND NOT kept AND NOT buffered AND NOT recent")
    gone = 0
    for r in rows:
        if not removable(r):
            continue
        path = episode_path(r)
        if path:
            path.unlink(missing_ok=True)
        execute_write("UPDATE episodes SET file = NULL, downloaded_at = NULL WHERE id = %(id)s", {"id": r["id"]})
        gone += 1
    return gone


def refresh_due() -> None:
    """Re-read every feed not checked within PODCAST_REFRESH_HOURS (or never)."""
    rows = fetch_all("SELECT id FROM podcasts WHERE checked_at IS NULL "
                     "OR checked_at < now() - make_interval(secs => %(s)s)", {"s": REFRESH_HOURS * 3600})
    for r in rows:
        try:
            refresh(r["id"])
        except Exception as exc:
            log.warning("podcast %s refresh failed: %s", r["id"], exc)


# --------------------------------------------------------------------------- refresher thread

class Refresher:
    """Background loop; only the worker holding the advisory lock works."""

    def __init__(self):
        """Nothing runs until start(). `_conn` is the connection that holds the advisory lock, once this worker has it."""
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._conn = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the background thread (at app startup). Does nothing when PODCASTS_DISABLED is set."""
        if os.environ.get("PODCASTS_DISABLED", "").lower() in ("1", "true", "yes"):
            return
        self._thread = threading.Thread(target=self._run, name="podcast-refresher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Tell the loop to end and close the lock connection, which gives the advisory lock up (at app shutdown).

        Does not wait for a pass that is still running.
        """
        self._stop.set()
        self._wake.set()
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass

    def wake(self) -> None:
        """Run a pass soon (after a subscribe, refresh or keep change)."""
        self._wake.set()

    def _locked(self) -> bool:
        """Whether this worker is the one that works: it still holds the advisory lock, or gets it now.

        The lock belongs to its own connection. When that connection is lost the
        lock is free again, and whichever worker asks first on a later pass takes it.
        """
        if self._conn is not None:
            try:
                self._conn.execute("SELECT 1")
                return True
            except Exception:
                self._conn = None  # lost: the lock went with the connection
        import psycopg  # only used here (.db, imported at the top, loads the driver anyway)
        try:
            conn = psycopg.connect("", autocommit=True, application_name="musicweb-podcasts")
            if conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
                self._conn = conn
                log.info("podcast refresher active in pid %d", os.getpid())
                return True
            conn.close()
        except Exception as exc:
            log.warning("podcast refresher: no database connection: %s", exc)
        return False

    def _run(self) -> None:
        """The thread's loop: when this worker holds the lock, re-read due feeds, download, clean up.

        Then sleeps LOOP_SECONDS, or until wake(). A failing pass is logged and the loop goes on.
        """
        self._stop.wait(5)  # let the pool open first
        while not self._stop.is_set():
            try:
                if self._locked():
                    refresh_due()
                    download_pending()
                    cleanup()
            except Exception as exc:
                log.warning("podcast refresher pass failed: %s", exc)
            self._wake.wait(LOOP_SECONDS)
            self._wake.clear()


refresher = Refresher()
