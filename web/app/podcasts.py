"""Podcast subscriptions: the database side, downloads and the background refresher.

Podcasts are per user. Each user follows the podcasts they chose, with their own
Keep, direction and auto-sync (podcast_subscriptions), and has their own
listening state per episode (episode_states). The feed, its episodes and the
downloaded files are shared: a feed is read once and each file downloaded once,
whoever follows it. Unsubscribing removes only your own subscription; when the
last follower leaves, the podcast and its files go.

For each follower a podcast keeps their next `keep` unplayed episodes (the
newest ones, or from a chosen episode onward: RANKED) downloaded under
PODCASTS_ROOT as "<podcast id>/<episode id>.<ext>", plus the next BUFFER
unplayed episodes beyond those and their BUFFER most recently finished ones. A
file is deleted only when no follower needs it any more: for each of them it is
outside those, and finished or not on their iPod (an episode that is on
someone's iPod and not finished keeps its file; see podcastipod.py).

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
from . import settings
from .db import execute_write, fetch_all, fetch_one

log = logging.getLogger("musicweb.podcasts")

ROOT = Path(os.environ.get("PODCASTS_ROOT", "/podcasts"))
LOOP_SECONDS = 30
LOCK_KEY = 0x4D44504F                  # "MDPO": one refresher across workers
MAX_EPISODE_BYTES = 2 * 1024 ** 3
RETRY_SECONDS = 30 * 60                # wait this long after a failed download
# Files kept on disk around the keep-N window: the next BUFFER unplayed episodes
# beyond it are downloaded ahead, and the BUFFER most recently finished ones are
# kept, so moving the window or un-marking an episode needs no new download.
# BUFFER is the setting podcast_buffer (Server settings, or PODCAST_BUFFER in .env).

# One row per follower and episode: the episode, the follower's settings for the
# podcast (user_id, keep, auto_sync, direction, start_episode_id) and their
# listening state (played, position_ms, play_count, on_ipod, ipod_dbid,
# state_at, web_at; all at their defaults when not started), with its rank among
# that follower's *unplayed* episodes (1 = next in line) and whether it falls
# inside their keep-N. With direction 'newest' the newest unplayed episode is
# first; with 'forward' the oldest unplayed episode from the start episode
# onward is first. Played episodes have no rank and are never kept, so finishing
# one moves the window along. `buffered`: beyond the window, up to BUFFER past
# the widest window any of the follower's iPods has for this podcast
# (podcast_devices: an iPod may carry more episodes than the podcast's own keep,
# and those must be downloaded too); `recent`: among the follower's BUFFER last
# finished ones (file kept either way).
def ranked(uid: int | None = None) -> str:
    """The RANKED query with the current BUFFER (a checked whole number) filled in:
    for user `uid` only, or for every follower when None."""
    who = "TRUE" if uid is None else f"s.user_id = {int(uid)}"
    return _RANKED.format(buffer=int(settings.get("podcast_buffer")), who=who)


_RANKED = """
    SELECT y.*,
           coalesce(y.rank <= y.keep, false) AS kept,
           coalesce(y.rank > y.keep AND y.rank <= greatest(y.keep, coalesce(w.keep_max, 0)) + {buffer}, false) AS buffered,
           coalesce(y.played_rank <= {buffer}, false) AS recent
    FROM (
        SELECT x.*,
               CASE WHEN x.in_line THEN row_number() OVER (PARTITION BY x.user_id, x.podcast_id, x.in_line ORDER BY
                   CASE WHEN x.direction = 'forward' THEN coalesce(x.published, 'epoch'::timestamptz) END ASC,
                   CASE WHEN x.direction = 'forward' THEN x.id END ASC,
                   x.published DESC NULLS LAST, x.id DESC) END AS rank,
               CASE WHEN x.played THEN row_number() OVER (PARTITION BY x.user_id, x.podcast_id, x.played ORDER BY
                   greatest(x.web_at, x.state_at) DESC NULLS LAST, x.published DESC NULLS LAST, x.id DESC) END AS played_rank
        FROM (
            SELECT e.id, e.podcast_id, e.guid, e.title, e.description, e.published, e.url, e.size, e.duration_s,
                   e.file, e.downloaded_at,
                   s.user_id, s.keep, s.auto_sync, s.direction, s.start_episode_id,
                   p.feed_url, p.title AS podcast_title, p.author AS podcast_author,
                   coalesce(st.position_ms, 0) AS position_ms, coalesce(st.played, false) AS played,
                   coalesce(st.play_count, 0) AS play_count, coalesce(st.on_ipod, false) AS on_ipod,
                   st.ipod_dbid, st.state_at, st.web_at,
                   NOT coalesce(st.played, false)
                   AND (s.direction <> 'forward' OR s0.id IS NULL
                        OR (coalesce(e.published, 'epoch'::timestamptz), e.id)
                           >= (coalesce(s0.published, 'epoch'::timestamptz), s0.id)) AS in_line
            FROM podcast_subscriptions s
            JOIN podcasts p ON p.id = s.podcast_id
            JOIN episodes e ON e.podcast_id = s.podcast_id
            LEFT JOIN episode_states st ON st.user_id = s.user_id AND st.episode_id = e.id
            LEFT JOIN episodes s0 ON s0.id = s.start_episode_id AND s0.podcast_id = s.podcast_id
            WHERE {who}) x
    ) y
    LEFT JOIN (
        SELECT pd.podcast_id, d.user_id, max(pd.keep) AS keep_max
        FROM podcast_devices pd JOIN ipod_devices d ON d.guid = pd.guid
        WHERE pd.enabled AND pd.keep IS NOT NULL GROUP BY 1, 2
    ) w ON w.podcast_id = y.podcast_id AND w.user_id = y.user_id"""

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


def subscribe(feed_url: str, uid: int) -> dict:
    """Fetch, parse and store a feed, and make user `uid` a follower; returns the
    podcast row (the existing one when the feed is already known here)."""
    url = podcastfeed.check_url(feed_url)
    feed = podcastfeed.parse(podcastfeed.fetch(url))
    # One statement, so the refresher never sees the podcast without a follower
    # (drop_orphans would remove it).
    execute_write("""WITH p AS (INSERT INTO podcasts (feed_url, title) VALUES (%(u)s, %(t)s)
                                ON CONFLICT (feed_url) DO UPDATE SET feed_url = excluded.feed_url RETURNING id)
                     INSERT INTO podcast_subscriptions (user_id, podcast_id) SELECT %(uid)s, id FROM p
                     ON CONFLICT DO NOTHING""", {"u": url, "t": feed.title, "uid": uid})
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


def unsubscribe(podcast_id: int, uid: int) -> bool:
    """User `uid` stops following a podcast; False when they did not follow it.
    Their listening state for it goes too. When nobody follows it any more, the
    podcast, its episodes and its files go (_delete)."""
    if not execute_write("DELETE FROM podcast_subscriptions WHERE podcast_id = %(p)s AND user_id = %(u)s",
                         {"p": podcast_id, "u": uid}):
        return False
    execute_write("""DELETE FROM episode_states st USING episodes e
                     WHERE st.episode_id = e.id AND e.podcast_id = %(p)s AND st.user_id = %(u)s""",
                  {"p": podcast_id, "u": uid})
    if not fetch_one("SELECT 1 FROM podcast_subscriptions WHERE podcast_id = %(p)s", {"p": podcast_id}):
        _delete(podcast_id)
    return True


def _delete(podcast_id: int) -> None:
    """Delete a podcast, its episodes (cascade) and its downloaded files."""
    execute_write("DELETE FROM podcasts WHERE id = %(id)s", {"id": podcast_id})
    folder = ROOT / str(int(podcast_id))
    if folder.is_dir():
        for f in folder.iterdir():
            f.unlink(missing_ok=True)
        folder.rmdir()


def drop_orphans() -> int:
    """Delete podcasts nobody follows (their last follower's account was removed)."""
    rows = fetch_all("""SELECT id FROM podcasts p
                        WHERE NOT EXISTS (SELECT 1 FROM podcast_subscriptions s WHERE s.podcast_id = p.id)""")
    for r in rows:
        _delete(r["id"])
    return len(rows)


def follows(podcast_id: int, uid: int) -> dict | None:
    """User `uid`'s subscription row for the podcast, or None when they do not follow it."""
    return fetch_one("SELECT * FROM podcast_subscriptions WHERE podcast_id = %(p)s AND user_id = %(u)s",
                     {"p": podcast_id, "u": uid})


def save_state(uid: int, episode_id: int, *, played: bool | None = None, position_ms: int | None = None,
               at=None) -> None:
    """Save user `uid`'s listening state for an episode, as the web player and the
    music apps do: `played` and/or the position (a position > 0 means "not
    finished"; marking played sets the position back to 0). web_at becomes `at`
    (default now), which makes it newer than the iPod's state, so the next sync
    pushes it onto the iPod (podcastipod.decide)."""
    # Casts: a null parameter has no type of its own.
    execute_write(
        """INSERT INTO episode_states (user_id, episode_id, played, position_ms, web_at)
           VALUES (%(u)s, %(e)s, coalesce(%(p)s::boolean, false),
                   CASE WHEN %(p)s::boolean THEN 0 ELSE coalesce(%(pos)s::int, 0) END,
                   coalesce(%(t)s::timestamptz, now()))
           ON CONFLICT (user_id, episode_id) DO UPDATE SET
             played = CASE WHEN %(p)s::boolean IS NOT NULL THEN %(p)s::boolean
                           WHEN %(pos)s::int > 0 THEN false ELSE episode_states.played END,
             position_ms = CASE WHEN %(p)s::boolean THEN 0
                                WHEN %(pos)s::int IS NOT NULL THEN %(pos)s::int ELSE episode_states.position_ms END,
             web_at = excluded.web_at""",
        {"u": uid, "e": episode_id, "p": played, "pos": position_ms, "t": at})


# --------------------------------------------------------------------------- downloads + cleanup

_failed: dict[int, float] = {}   # episode id -> monotonic time of the last failed download


def download_pending() -> int:
    """Download the keep-N episodes of every podcast that are not on disk yet,
    then the BUFFER beyond them (window first, in listening order)."""
    # An episode some follower needs, once, at the best place it has in anyone's line.
    rows = fetch_all(f"""SELECT id, podcast_id, url, title, min(rank) AS rank FROM ({ranked()}) x
                         WHERE (kept OR buffered) AND file IS NULL AND NOT played
                         GROUP BY id, podcast_id, url, title ORDER BY min(rank), id""")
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


def needed(row: dict) -> bool:
    """Whether one follower still needs an episode's file (a RANKED row): it is in
    their keep-N, their BUFFER ahead or their BUFFER last finished, or it is on
    their iPod and not finished there."""
    return bool(row["kept"] or row.get("buffered") or row.get("recent") or (row["on_ipod"] and not row["played"]))


def cleanup() -> int:
    """Delete downloaded files no follower needs any more (`needed`)."""
    rows = fetch_all(f"""SELECT id, file FROM ({ranked()}) x WHERE file IS NOT NULL GROUP BY id, file
                         HAVING NOT bool_or(kept OR buffered OR recent OR (on_ipod AND NOT played))""")
    gone = 0
    for r in rows:
        path = episode_path(r)
        if path:
            path.unlink(missing_ok=True)
        execute_write("UPDATE episodes SET file = NULL, downloaded_at = NULL WHERE id = %(id)s", {"id": r["id"]})
        gone += 1
    return gone


def refresh_due() -> None:
    """Re-read every feed not checked within PODCAST_REFRESH_HOURS (or never)."""
    rows = fetch_all("SELECT id FROM podcasts WHERE checked_at IS NULL "
                     "OR checked_at < now() - make_interval(secs => %(s)s)", {"s": settings.get("podcast_refresh_hours") * 3600})
    for r in rows:
        try:
            refresh(r["id"])
        except Exception as exc:
            log.warning("podcast %s refresh failed: %s", r["id"], exc)


# --------------------------------------------------------------------------- refresher thread

# The download and clean-up queries (RANKED, for every follower) cost ~80 ms each
# on a slow host, every LOOP_SECONDS. They only give a new answer after a write to
# one of these tables, and Postgres counts the rows written to each table
# (pg_stat_user_tables, nearly free to read). So a pass whose count has not moved
# skips them, unless it was woken (wake()) or the last full pass is FULL_PASS_SECONDS
# old (failed downloads are tried again after RETRY_SECONDS; the counts reach the
# view within about a minute of a write in another process).
WATCHED_TABLES = ("podcasts", "episodes", "episode_states", "episode_devices", "podcast_subscriptions",
                  "podcast_devices", "ipod_devices", "settings")
FULL_PASS_SECONDS = 600


def rows_written() -> int:
    """Rows inserted, updated or deleted in WATCHED_TABLES since the statistics began."""
    return fetch_one("""SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0)::bigint AS n
                        FROM pg_stat_user_tables WHERE relname = ANY(%(t)s)""", {"t": list(WATCHED_TABLES)})["n"]


class Refresher:
    """Background loop; only the worker holding the advisory lock works."""

    def __init__(self):
        """Nothing runs until start(). `_conn` is the connection that holds the advisory lock, once this worker has it."""
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._written = None      # rows_written() at the start of the last full pass
        self._full_at = -1e9      # monotonic time of the last full pass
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
        woken = True
        while not self._stop.is_set():
            try:
                if self._locked():
                    drop_orphans()
                    refresh_due()
                    if self._worth_a_pass(woken):
                        download_pending()
                        cleanup()
            except Exception as exc:
                log.warning("podcast refresher pass failed: %s", exc)
            woken = self._wake.wait(LOOP_SECONDS)
            self._wake.clear()

    def _worth_a_pass(self, woken: bool) -> bool:
        """Whether downloads and clean-up may have something to do (see WATCHED_TABLES);
        remembers the write count and time when it says yes."""
        written = rows_written()
        if not woken and written == self._written and time.monotonic() - self._full_at < FULL_PASS_SECONDS:
            return False
        self._written, self._full_at = written, time.monotonic()
        return True


refresher = Refresher()
