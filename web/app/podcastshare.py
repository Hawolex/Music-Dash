"""Podcast settings carried on the iPod between Music Dash servers.

Two servers (say, at home and at work) sync the same iPod. Each keeps its own
subscriptions, so "keep 5, newest first" set on one would not reach the other
and the iPod would end up with whatever the last server decided. The browser
therefore keeps iTunes/musicdash-podcasts.json on the iPod: one entry per feed
with keep, direction, the start episode and auto-sync, plus when they were set,
and per episode (by guid) whether it was played and the listening position,
with the time of that state. So what was heard at work is heard at home too,
also for episodes that are not on the iPod any more.

POST /api/podcasts/ipod-settings {file} is called with that file (or null)
each time an iPod is read here. Podcasts are per user, so this is about the
podcasts and listening state of the signed-in user. For each feed they follow, the
file's settings are applied when they are newer than this server's own, or
when this server never set any; then the file is returned with this server's
settings merged in, for the browser to write back. Feeds this server does not
have stay in the file untouched.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import podcasts
from .auth import require_user
from .db import execute_write, fetch_all, fetch_one
from .guards import json_only

router = APIRouter()

VERSION = 1
DIRECTIONS = ("newest", "forward")


class SettingsFile(BaseModel):
    """Body of POST /api/podcasts/ipod-settings: the JSON file read off the iPod, or null when it has none."""
    file: dict | None = None


def _when(value) -> datetime | None:
    """A timestamp from the file or the database, or None."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _iso(value) -> str | None:
    """A timestamp as the ISO 8601 text the file holds, or None."""
    t = _when(value)
    return t.isoformat() if t else None


def _start_episode(podcast_id: int, entry: dict) -> int | None:
    """The episode to listen forward from, found here by guid, else by date."""
    if entry.get("start_guid"):
        row = fetch_one("SELECT id FROM episodes WHERE podcast_id = %(p)s AND guid = %(g)s",
                        {"p": podcast_id, "g": entry["start_guid"]})
        if row:
            return row["id"]
    published = _when(entry.get("start_published"))
    if published:
        row = fetch_one("""SELECT id FROM episodes WHERE podcast_id = %(p)s AND published >= %(t)s
                           ORDER BY published, id LIMIT 1""", {"p": podcast_id, "t": published})
        if row:
            return row["id"]
    return None


def _clean(entry: dict) -> dict | None:
    """The settings of a file entry, checked; None when it is not usable."""
    if not isinstance(entry, dict):
        return None
    try:
        keep = int(entry.get("keep") or 0)
    except (TypeError, ValueError):
        return None
    direction = entry.get("direction") if entry.get("direction") in DIRECTIONS else "newest"
    if not 1 <= keep <= 100:
        return None
    return {"keep": keep, "direction": direction, "auto_sync": bool(entry.get("auto_sync", True)),
            "start_guid": entry.get("start_guid") or None, "start_published": _iso(entry.get("start_published")),
            "settings_at": _iso(entry.get("settings_at")), "title": entry.get("title") or ""}


def apply(entries: dict, local: list[dict], uid: int) -> list[str]:
    """Apply the newer file entries to user `uid`'s podcast settings here; returns their titles."""
    applied = []
    for p in local:
        entry = _clean(entries.get(p["feed_url"]))
        if not entry:
            continue
        theirs, mine = _when(entry["settings_at"]), _when(p.get("settings_at"))
        if mine and (not theirs or theirs <= mine):
            continue
        start = _start_episode(p["id"], entry) if entry["direction"] == "forward" else None
        execute_write("""UPDATE podcast_subscriptions SET keep = %(k)s, direction = %(d)s, auto_sync = %(a)s,
                                start_episode_id = %(s)s, settings_at = %(t)s
                         WHERE podcast_id = %(id)s AND user_id = %(u)s""",
                      {"id": p["id"], "u": uid, "k": entry["keep"], "d": entry["direction"], "a": entry["auto_sync"],
                       "s": start, "t": theirs})
        applied.append(p["title"])
    return applied


# --------------------------------------------------------------------------- episode state

EPISODES_MAX = 300   # per feed in the file: the most recently touched ones


def _local_episodes(podcast_id: int, uid: int) -> list[dict]:
    """The podcast's episodes that user `uid` has any listening state for here, most
    recently touched first, EPISODES_MAX at most."""
    return fetch_all("""SELECT e.id, e.guid, st.played, st.position_ms, greatest(st.web_at, st.state_at) AS at
                        FROM episode_states st JOIN episodes e ON e.id = st.episode_id
                        WHERE e.podcast_id = %(p)s AND st.user_id = %(u)s
                          AND (st.played OR st.position_ms > 0 OR st.web_at IS NOT NULL OR st.state_at IS NOT NULL)
                        ORDER BY greatest(st.web_at, st.state_at) DESC NULLS LAST, e.id DESC LIMIT %(n)s""",
                     {"p": podcast_id, "u": uid, "n": EPISODES_MAX})


def apply_episodes(podcast_id: int, entries: dict, uid: int) -> int:
    """Take the newer episode states from the file into user `uid`'s: returns how many changed here.

    A state taken over is stored as web state (web_at), so the next iPod sync
    pushes it onto the iPod the way a position saved by the web player is.
    """
    if not isinstance(entries, dict) or not entries:
        return 0
    rows = fetch_all("""SELECT e.id, e.guid, coalesce(st.played, false) AS played, coalesce(st.position_ms, 0) AS position_ms,
                               greatest(st.web_at, st.state_at) AS at
                        FROM episodes e LEFT JOIN episode_states st ON st.episode_id = e.id AND st.user_id = %(u)s
                        WHERE e.podcast_id = %(p)s AND e.guid = ANY(%(g)s)""",
                     {"p": podcast_id, "u": uid, "g": list(entries)[:EPISODES_MAX * 2]})
    changed = 0
    for r in rows:
        st = entries.get(r["guid"])
        if not isinstance(st, dict):
            continue
        theirs, mine = _when(st.get("at")), _when(r.get("at"))
        if not theirs or (mine and theirs <= mine):
            continue
        played = bool(st.get("played"))
        try:
            position = 0 if played else max(0, int(st.get("position_ms") or 0))
        except (TypeError, ValueError):
            position = 0
        if played == bool(r["played"]) and position == int(r["position_ms"] or 0):
            continue
        podcasts.save_state(uid, r["id"], played=played, position_ms=position, at=theirs)
        changed += 1
    return changed


def _episodes_out(podcast_id: int, uid: int) -> dict:
    """User `uid`'s episode states for the file: guid -> {played, position_ms, at}. States without a time are left out."""
    return {r["guid"]: {"played": bool(r["played"]), "position_ms": int(r["position_ms"] or 0), "at": _iso(r["at"])}
            for r in _local_episodes(podcast_id, uid) if r["at"]}


def _local(uid: int) -> list[dict]:
    """Every podcast user `uid` follows here with their settings, and the guid and
    date of their start episode (what the file carries)."""
    return fetch_all("""SELECT p.id, p.feed_url, p.title, s.keep, s.direction, s.auto_sync, s.settings_at,
                               e.guid AS start_guid, e.published AS start_published
                        FROM podcast_subscriptions s JOIN podcasts p ON p.id = s.podcast_id
                        LEFT JOIN episodes e ON e.id = s.start_episode_id
                        WHERE s.user_id = %(u)s ORDER BY p.id""", {"u": uid})


@router.post("/api/podcasts/ipod-settings", dependencies=[Depends(json_only)])
def ipod_settings(body: SettingsFile, user: dict = Depends(require_user)):
    """Apply the iPod's settings file to my podcasts here (settings, then episode
    states) and return it with my settings and states merged in."""
    uid = user["id"]
    file = body.file if isinstance(body.file, dict) else {}
    entries = file.get("podcasts") if isinstance(file.get("podcasts"), dict) else {}
    local = _local(uid)
    applied = apply(entries, local, uid)
    episodes = 0
    for p in local:
        entry = entries.get(p["feed_url"])
        if isinstance(entry, dict):
            episodes += apply_episodes(p["id"], entry.get("episodes"), uid)
    if applied or episodes:
        podcasts.refresher.wake()   # the window may have changed: download what is in it now
    merged = dict(entries)
    for p in _local(uid):
        merged[p["feed_url"]] = {"title": p["title"], "keep": p["keep"], "direction": p["direction"],
                                 "auto_sync": p["auto_sync"], "start_guid": p["start_guid"],
                                 "start_published": _iso(p["start_published"]), "settings_at": _iso(p["settings_at"]),
                                 "episodes": _episodes_out(p["id"], uid)}
    out = {"version": VERSION, "written_at": datetime.now(timezone.utc).isoformat(), "podcasts": merged}
    return {"file": out, "applied": applied, "episodes": episodes}
