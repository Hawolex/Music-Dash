"""Podcasts on the iPod: matching iPod tracks to episodes, the sync plan, new tracks.

At each sync the browser sends the iPod's podcast tracks (from /api/ipod/read,
with play count and bookmark). This module then

  * matches them to Music Dash episodes (by enclosure URL, else feed + title),
  * stores the iPod's state per episode (position, played, play count, on iPod),
  * plans the sync: which downloaded episodes to add (the next keep-N unplayed
    episodes of every auto-sync podcast, see podcasts.RANKED) and which iPod
    tracks to remove: the finished ones, whose place the next episode takes.

The one rule that matters: an episode that is not finished on the iPod is never
removed. Only finished episodes (played to the end, or with the bookmark within
a minute of the end, or marked played in Music Dash) go.

Several iPods: a podcast can have its own rule per iPod (podcast_devices: off
for that iPod, or its own number of episodes), and what each iPod held at its
last sync is kept per iPod (episode_devices). The listening state is per user
(episode_states): a sync reads and writes the state of the iPod's owner (or of
whoever syncs an iPod nobody owns: `listener`). Between one person's iPods it
is shared: an episode listened to on one is pushed onto the other at its next
sync, and one finished anywhere leaves all of them.
"""
from __future__ import annotations

from pathlib import Path

from . import podcasts
from .db import execute_write, fetch_all, fetch_one
from .ipod.itunesdb import NewTrack

NEAR_END_MS = 60_000
IPOD_EXTS = ("mp3", "m4a")


def finished(play_count: int, bookmark_ms: int, length_ms: int) -> bool:
    """Finished on the iPod: played through (count up, bookmark reset) or bookmark near the end."""
    if play_count > 0 and bookmark_ms == 0:
        return True
    return bool(length_ms) and bookmark_ms > 0 and bookmark_ms >= length_ms - NEAR_END_MS


# --------------------------------------------------------------------------- matching

def listener(guid: str | None, user: dict) -> int:
    """Whose podcasts and listening state an iPod sync uses: the iPod's owner when
    it has one, else the user who syncs it."""
    if guid:
        row = fetch_one("SELECT user_id FROM ipod_devices WHERE guid = %(g)s", {"g": guid})
        if row and row["user_id"]:
            return row["user_id"]
    return user["id"]


def _rows_for(tracks: list[dict], uid: int) -> list[dict]:
    """User `uid`'s episode rows (podcasts.RANKED: episode and podcast fields, rank,
    kept) these iPod tracks could be: those with the same enclosure URL, and every
    episode of a feed one of the tracks names, among the podcasts they follow."""
    urls = [t.get("podcast_url") for t in tracks if t.get("podcast_url")]
    feeds = [t.get("podcast_rss") for t in tracks if t.get("podcast_rss")]
    return fetch_all(f"SELECT * FROM ({podcasts.ranked(uid)}) x WHERE url = ANY(%(u)s) OR feed_url = ANY(%(f)s)",
                     {"u": urls, "f": feeds})


def match(tracks: list[dict], rows: list[dict]) -> dict[int, dict]:
    """iPod track id -> episode row, for the tracks that are Music Dash episodes."""
    by_url = {r["url"]: r for r in rows if r.get("url")}
    by_title = {(r["feed_url"], (r["title"] or "").strip().lower()): r for r in rows}
    out = {}
    for t in tracks:
        if t.get("episode_id"):
            row = next((r for r in rows if r["id"] == t["episode_id"]), None)
        else:
            row = by_url.get(t.get("podcast_url") or "") or by_title.get(
                (t.get("podcast_rss") or "", (t.get("title") or "").strip().lower()))
        if row:
            out[t["id"]] = row
    return out


def annotate(tracks: list[dict], uid: int) -> None:
    """Set `episode_id` on the podcast tracks of /api/ipod/read (in place), for the
    podcasts user `uid` follows."""
    pods = [t for t in tracks if t.get("kind") == "podcast"]
    if not pods:
        return
    found = match(pods, _rows_for(pods, uid))
    for t in pods:
        row = found.get(t["id"])
        t["episode_id"] = row["id"] if row else None


# --------------------------------------------------------------------------- several iPods

def known_device(guid: str | None) -> str | None:
    """The GUID when this server knows that iPod, else None (the per-iPod tables
    refer to ipod_devices, so an iPod that is not registered yet has no rows)."""
    if not guid:
        return None
    return guid if fetch_one("SELECT 1 FROM ipod_devices WHERE guid = %(g)s", {"g": guid}) else None


def device_rules(guid: str | None) -> dict[int, dict]:
    """Podcast id -> its rule for this iPod ({"enabled", "keep"}); podcasts without one are absent."""
    if not guid:
        return {}
    rows = fetch_all("SELECT podcast_id, enabled, keep FROM podcast_devices WHERE guid = %(g)s", {"g": guid})
    return {r["podcast_id"]: r for r in rows}


def for_device(rows: list[dict], rules: dict[int, dict]) -> list[dict]:
    """Set `kept` on episode rows (podcasts.RANKED) as it is for one iPod.

    A podcast with a rule for the iPod is kept by that rule: nothing when it is
    off for the iPod, else the next `keep` unplayed episodes (the podcast's own
    keep when the rule has none). Other rows keep the podcast's own window.
    The rows are changed in place and returned.
    """
    for r in rows:
        rule = rules.get(r["podcast_id"])
        if rule:
            keep = rule["keep"] or r["keep"]
            r["kept"] = bool(rule["enabled"]) and r.get("rank") is not None and r["rank"] <= keep
    return rows


def last_report(guid: str | None) -> dict[int, dict]:
    """Episode id -> {"position_ms", "played"} as this iPod had it at its last sync."""
    if not guid:
        return {}
    rows = fetch_all("SELECT episode_id, position_ms, played FROM episode_devices WHERE guid = %(g)s", {"g": guid})
    return {r["episode_id"]: r for r in rows}


def store_report(guid: str, state: dict[int, dict]) -> None:
    """Remember what this iPod holds now: one row per episode on it (`seen` in
    its state: the position and played state the iPod itself reported), and no
    row for an episode that is no longer on it."""
    for eid, s in state.items():
        execute_write("""INSERT INTO episode_devices (episode_id, guid, position_ms, played, ipod_dbid)
                         VALUES (%(e)s, %(g)s, %(pos)s, %(played)s, %(dbid)s)
                         ON CONFLICT (episode_id, guid) DO UPDATE
                         SET position_ms = excluded.position_ms, played = excluded.played,
                             ipod_dbid = excluded.ipod_dbid, seen_at = now()""",
                      {"e": eid, "g": guid, "pos": s["seen"]["position_ms"], "played": s["seen"]["played"],
                       "dbid": s["ipod_dbid"]})
    execute_write("DELETE FROM episode_devices WHERE guid = %(g)s AND NOT (episode_id = ANY(%(ids)s))",
                  {"g": guid, "ids": list(state)})


def _off_every_ipod(uid: int) -> None:
    """User `uid`'s episodes flagged as on an iPod that none of their iPods (nor an
    iPod nobody owns) holds anymore are flagged off."""
    execute_write("""UPDATE episode_states st SET on_ipod = false, state_at = now()
                     WHERE st.user_id = %(u)s AND st.on_ipod AND NOT EXISTS (
                         SELECT 1 FROM episode_devices d JOIN ipod_devices i ON i.guid = d.guid
                         WHERE d.episode_id = st.episode_id AND (i.user_id = %(u)s OR i.user_id IS NULL))""",
                  {"u": uid})


def confirm_pushed(guid: str | None, states: list[tuple[str, int, bool]]) -> None:
    """A write just put these listening states on the iPod ((dbid, bookmark ms,
    played) per track): from now on that is what this iPod holds."""
    if not guid:
        return
    for dbid, bookmark_ms, played in states:
        execute_write("""UPDATE episode_devices SET position_ms = %(pos)s, played = %(played)s, seen_at = now()
                         WHERE guid = %(g)s AND ipod_dbid = %(d)s""",
                      {"g": guid, "d": dbid, "pos": bookmark_ms, "played": played})


# --------------------------------------------------------------------------- plan

def _moved_elsewhere(row: dict, before: dict | None, bookmark: int, done: bool) -> bool:
    """True when the episode is as this iPod had it at its last sync (`before`,
    from last_report) while the state here has moved on since: it was listened
    to on another iPod or in the web player, and the state here is the newer."""
    if before is None or int(before["position_ms"]) != bookmark or bool(before["played"]) != done:
        return False
    played = bool(row.get("played"))
    return played != done or (not played and int(row.get("position_ms") or 0) != bookmark)


def decide(tracks: list[dict], matched: dict[int, dict], candidates: list[dict], prev: dict[int, dict] | None = None) -> dict:
    """The pure part of the plan.

    tracks: podcast tracks on the iPod; matched: track id -> episode row (with
    `kept` and `auto_sync`); candidates: every episode row of an auto-sync podcast;
    prev: episode id -> what this iPod held at its last sync (last_report), when
    the iPod is known.
    Removed: finished episodes, and episodes of auto-sync podcasts outside the
    keep-N window that were never started. Returns
    {"state": {episode id: {...}}, "add": [episode ids], "remove": [track ids],
    "push": [{id, bookmark_ms, played}]}; each state also carries `seen`, the
    position and played state the iPod itself reported. A position saved by the
    web player after the iPod last reported (web_at newer than state_at), or one
    that moved on elsewhere while this iPod's copy stayed as it was
    (_moved_elsewhere), is pushed onto the iPod, unless the iPod has played the
    episode since the last sync ("active"): then the iPod's position wins, as it
    always did.
    """
    state, remove, push, on_ipod = {}, [], [], set()
    prev = prev or {}
    for t in tracks:
        row = matched.get(t["id"])
        if not row:
            continue  # not ours: never touched
        on_ipod.add(row["id"])
        web_at, state_at = row.get("web_at"), row.get("state_at")
        bookmark = int(t.get("bookmark_ms") or 0)
        done = finished(int(t.get("play_count") or 0), bookmark, int(t.get("length_ms") or 0))
        seen = {"position_ms": bookmark, "played": done}
        web_newer = bool(web_at and (not state_at or web_at > state_at))
        if (web_newer or _moved_elsewhere(row, prev.get(row["id"]), bookmark, done)) and not t.get("active"):
            played = bool(row.get("played"))
            pos = 0 if played else int(row.get("position_ms") or 0)
            push.append({"id": t["id"], "bookmark_ms": pos, "played": played})
            state[row["id"]] = {"position_ms": pos, "played": played,
                                "play_count": max(int(row.get("play_count") or 0), int(t.get("play_count") or 0)),
                                "ipod_dbid": t.get("dbid"), "seen": seen}
            if row.get("auto_sync") and (played or (not row.get("kept") and pos == 0)):
                remove.append(t["id"])
            continue
        # "Marked played" in Music Dash sticks unless the iPod shows listening in progress.
        played = done or (bool(row.get("played")) and bookmark == 0)
        state[row["id"]] = {"position_ms": bookmark, "played": played, "play_count": int(t.get("play_count") or 0),
                            "ipod_dbid": t.get("dbid"), "seen": seen}
        # Finished episodes go; so do episodes outside the keep-N window that were
        # never started (say, after a smaller "keep" or a change of direction).
        untouched = bookmark == 0 and not int(row.get("position_ms") or 0)
        if row.get("auto_sync") and (played or (not row.get("kept") and untouched)):
            remove.append(t["id"])
    add = [r["id"] for r in candidates
           if r["kept"] and r.get("file") and not r.get("played") and r["id"] not in on_ipod]
    return {"state": state, "add": add, "remove": remove, "push": push}


def plan(tracks: list[dict], uid: int, guid: str | None = None) -> dict:
    """Store the iPod's state per episode for user `uid` (listener) and return what
    to add and remove.

    `guid` is the iPod's GUID when it is known and registered: its own podcast
    rules apply then (device_rules), and what it holds is kept per iPod. Without
    it every podcast's own window applies and only the user's flags are kept.
    """
    guid = known_device(guid)
    rules = device_rules(guid)
    rows = for_device(_rows_for(tracks, uid), rules)
    matched = match(tracks, rows)
    result = decide(tracks, matched, [], last_report(guid))
    for eid, s in result["state"].items():
        execute_write("""INSERT INTO episode_states (user_id, episode_id, position_ms, played, play_count, on_ipod, ipod_dbid, state_at)
                         VALUES (%(u)s, %(id)s, %(pos)s, %(played)s, %(pc)s, true, %(dbid)s, now())
                         ON CONFLICT (user_id, episode_id) DO UPDATE SET
                           position_ms = excluded.position_ms, played = excluded.played, play_count = excluded.play_count,
                           on_ipod = true, ipod_dbid = excluded.ipod_dbid, state_at = now()""",
                      {"u": uid, "id": eid, "pos": s["position_ms"], "played": s["played"], "pc": s["play_count"],
                       "dbid": s["ipod_dbid"]})
    # Episodes that were on the iPod but are not anymore.
    if guid:
        store_report(guid, result["state"])
        _off_every_ipod(uid)
    else:
        execute_write("""UPDATE episode_states SET on_ipod = false, state_at = now()
                         WHERE user_id = %(u)s AND on_ipod AND NOT (episode_id = ANY(%(ids)s))""",
                      {"u": uid, "ids": list(result["state"])})
    # The window is read after the states are stored: an episode just finished has
    # left it, and the next unplayed one (when downloaded) comes in now.
    ranked = fetch_all(f"SELECT * FROM ({podcasts.ranked(uid)}) x WHERE auto_sync AND rank IS NOT NULL AND file IS NOT NULL ORDER BY rank")
    candidates = [r for r in for_device(ranked, rules) if r["kept"]]
    on_ipod = set(result["state"])
    result["add"] = [r["id"] for r in candidates if not r.get("played") and r["id"] not in on_ipod]
    by_id = {r["id"]: r for r in candidates}
    podcasts.refresher.wake()   # download what just entered the window
    episodes = [{"episode_id": i, "title": by_id[i]["title"], "podcast": by_id[i]["podcast_title"],
                 "size": by_id[i]["size"] or 0, "ext": ipod_ext(by_id[i])} for i in result["add"]]
    return {"add": result["add"], "remove": result["remove"], "push": result["push"], "episodes": episodes}


# --------------------------------------------------------------------------- files + new tracks

def ipod_ext(row: dict) -> str:
    """Extension of the copy on the iPod: the file's own for MP3/M4A, else mp3 (converted)."""
    ext = Path(row.get("file") or "").suffix.lower().lstrip(".")
    return ext if ext in IPOD_EXTS else "mp3"


def episode_rows(ids: list[int], uid: int) -> dict[int, dict]:
    """Episode id -> user `uid`'s podcasts.RANKED row (episode and podcast fields,
    their state); ids that are unknown or of a podcast they do not follow are absent."""
    rows = fetch_all(f"SELECT * FROM ({podcasts.ranked(uid)}) x WHERE id = ANY(%(ids)s)", {"ids": ids})
    return {r["id"]: r for r in rows}


def _probe(path: Path | None) -> tuple[int, int]:
    """(length ms, bitrate kbps) from the file, (0, 0) when unknown."""
    if not path:
        return 0, 0
    try:
        import mutagen
        info = mutagen.File(path).info
        return int(info.length * 1000), int(getattr(info, "bitrate", 0) or 0) // 1000
    except Exception:
        return 0, 0


def new_track(row: dict, ipod_path: str, size: int) -> NewTrack:
    """NewTrack for one episode copied to `ipod_path`."""
    length_ms, bitrate = _probe(podcasts.episode_path(row))
    published = row.get("published")
    return NewTrack(
        ipod_path=ipod_path, size=size, title=row["title"] or "Episode",
        artist=row.get("podcast_author") or row.get("podcast_title") or "",
        album=row.get("podcast_title") or "", genre="Podcast",
        length_ms=length_ms or int(row.get("duration_s") or 0) * 1000,
        bitrate=bitrate or 128, codec="mp3" if ipod_path.lower().endswith(".mp3") else "aac",
        podcast=True, description=(row.get("description") or "")[:4000],
        podcast_rss=row.get("feed_url") or "", podcast_url=row.get("url") or "",
        released=int(published.timestamp()) if published else 0,
        # Listened to here already: the iPod resumes where the web player stopped.
        bookmark_ms=0 if row.get("played") else int(row.get("position_ms") or 0))


def mark_removed(dbids: list[str], uid: int, guid: str | None = None) -> None:
    """Episodes whose iPod track a write just removed are off that iPod now
    (`guid`, when it is a known one), and flagged off for user `uid` when none of
    their iPods holds them."""
    if not dbids:
        return
    guid = known_device(guid)
    if not guid:
        execute_write("""UPDATE episode_states SET on_ipod = false, state_at = now()
                         WHERE user_id = %(u)s AND ipod_dbid = ANY(%(d)s)""", {"u": uid, "d": dbids})
        return
    execute_write("DELETE FROM episode_devices WHERE guid = %(g)s AND ipod_dbid = ANY(%(d)s)", {"g": guid, "d": dbids})
    _off_every_ipod(uid)


def mark_added(pairs: list[tuple[int, str]], uid: int, guid: str | None = None) -> None:
    """Remember which episodes went onto the iPod (episode id, dbid); the next
    read confirms it. For a known iPod (`guid`) also what it holds of each: the
    position the new track was given (new_track), so a later sync can tell
    whether the episode was listened to on this iPod or elsewhere."""
    guid = known_device(guid)
    for eid, dbid in pairs:
        execute_write("""INSERT INTO episode_states (user_id, episode_id, on_ipod, ipod_dbid, state_at)
                         VALUES (%(u)s, %(id)s, true, %(d)s, now())
                         ON CONFLICT (user_id, episode_id) DO UPDATE
                         SET on_ipod = true, ipod_dbid = excluded.ipod_dbid, state_at = now()""",
                      {"u": uid, "id": eid, "d": dbid})
        if guid:
            execute_write("""INSERT INTO episode_devices (episode_id, guid, position_ms, played, ipod_dbid)
                             SELECT episode_id, %(g)s, CASE WHEN played THEN 0 ELSE position_ms END, false, %(d)s
                             FROM episode_states WHERE user_id = %(u)s AND episode_id = %(id)s
                             ON CONFLICT (episode_id, guid) DO UPDATE
                             SET position_ms = excluded.position_ms, played = false,
                                 ipod_dbid = excluded.ipod_dbid, seen_at = now()""",
                          {"id": eid, "u": uid, "g": guid, "d": dbid})
