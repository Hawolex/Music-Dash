"""Carry on where you stopped: the saved play queue and bookmarks.

savePlayQueue / getPlayQueue let an app save its queue (with the song playing
and how far into it) and another device pick it up. bookmarks hold where a user
stopped in one song or episode. Both store Subsonic ids, so a queue may mix
songs and podcast episodes. A bookmark in an episode also moves the episode's
shared listening position (podcasts.save_position), so the site and the iPod
continue from there as well.
"""
from ..db import fetch_all, fetch_one, write_tx
from . import ids
from .models import SONG_COLUMNS, iso, song_tree
from .podcasts import episode_tree, episodes_where, save_position
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_FOUND

MAX_QUEUE = 2000   # longest queue kept (the newest end of a longer one is dropped)


def entries(uid: int, tokens: list[str]) -> dict[str, dict]:
    """Subsonic id -> its song or episode node, for the ids that still exist."""
    paths = {t: ids.song_path(t) for t in tokens if ids.kind_of(t) == ids.SONG}
    episodes = {t: ids.number(ids.EPISODE, t) for t in tokens if ids.kind_of(t) == ids.EPISODE}
    out: dict[str, dict] = {}
    wanted = [p for p in paths.values() if p]
    if wanted:
        rows = {r["path"]: r for r in fetch_all(
            f"SELECT {SONG_COLUMNS} FROM tracks t WHERE t.path = ANY(%(p)s)", {"uid": uid, "p": wanted})}
        for token, path in paths.items():
            if path in rows:
                out[token] = song_tree(rows[path])
    numbers = [n for n in episodes.values() if n is not None]
    if numbers:
        rows = {r["id"]: r for r in episodes_where("id = ANY(%(ids)s)", {"ids": numbers})}
        for token, number in episodes.items():
            if number in rows:
                out[token] = episode_tree(rows[number])
    return out


def _known(token: str) -> bool:
    """Whether an id is a song or an episode (the only things a queue or bookmark can hold)."""
    return ids.kind_of(token) in (ids.SONG, ids.EPISODE)


def _int(value, default: int = 0) -> int:
    """A parameter as an int (default when missing or not a number)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- play queue

def get_play_queue(params, user) -> dict:
    """The queue this user saved last (empty answer when none)."""
    row = fetch_one("SELECT * FROM play_queues WHERE user_id = %(u)s", {"u": user["id"]})
    if not row or not row["items"]:
        return {}
    found = entries(user["id"], row["items"])
    return {"playQueue": {
        "current": row["current"] if row["current"] in found else None,
        "position": row["position_ms"],
        "username": user["name"],
        "changed": iso(row["changed_at"]),
        "changedBy": row["changed_by"],
        "entry": [found[t] for t in row["items"] if t in found],
    }}


def save_play_queue(params, user) -> dict:
    """Save the queue (`id` repeated, in order), the `current` id and the `position` (ms) in it.
    No `id` clears the saved queue."""
    items = [t for t in params.getlist("id") if _known(t)][-MAX_QUEUE:]
    current = params.get("current")
    with write_tx() as conn:
        if not items:
            conn.execute("DELETE FROM play_queues WHERE user_id = %(u)s", {"u": user["id"]})
            return {}
        conn.execute(
            """INSERT INTO play_queues (user_id, items, current, position_ms, changed_at, changed_by)
               VALUES (%(u)s, %(i)s, %(c)s, %(p)s, now(), %(by)s)
               ON CONFLICT (user_id) DO UPDATE SET items = excluded.items, current = excluded.current,
                   position_ms = excluded.position_ms, changed_at = now(), changed_by = excluded.changed_by""",
            {"u": user["id"], "i": items, "c": current if current in items else None,
             "p": max(0, _int(params.get("position"))), "by": (params.get("c") or "")[:100] or None})
    return {}


# --------------------------------------------------------------------------- bookmarks

def get_bookmarks(params, user) -> dict:
    """This user's bookmarks, newest first, each with its song or episode."""
    rows = fetch_all("SELECT * FROM bookmarks WHERE user_id = %(u)s ORDER BY changed_at DESC", {"u": user["id"]})
    found = entries(user["id"], [r["item"] for r in rows])
    return {"bookmarks": {"bookmark": [{
        "position": r["position_ms"],
        "username": user["name"],
        "comment": r["comment"],
        "created": iso(r["created_at"]),
        "changed": iso(r["changed_at"]),
        "entry": found[r["item"]],
    } for r in rows if r["item"] in found]}}


def create_bookmark(params, user) -> dict:
    """Save where this user stopped in a song or episode (`id`, `position` in ms, optional `comment`)."""
    token = params.get("id") or ""
    if not _known(token):
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing or not a song or episode.")
    if not entries(user["id"], [token]):
        raise ApiError(ERR_NOT_FOUND, "No such song or episode.")
    position = max(0, _int(params.get("position")))
    with write_tx() as conn:
        conn.execute(
            """INSERT INTO bookmarks (user_id, item, position_ms, comment)
               VALUES (%(u)s, %(i)s, %(p)s, %(c)s)
               ON CONFLICT (user_id, item) DO UPDATE SET position_ms = excluded.position_ms,
                   comment = excluded.comment, changed_at = now()""",
            {"u": user["id"], "i": token, "p": position, "c": (params.get("comment") or "")[:500] or None})
    episode = ids.number(ids.EPISODE, token)
    if episode is not None:
        save_position(episode, position)
    return {}


def delete_bookmark(params, user) -> dict:
    """Remove this user's bookmark for `id`."""
    token = params.get("id") or ""
    if not token:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing.")
    with write_tx() as conn:
        conn.execute("DELETE FROM bookmarks WHERE user_id = %(u)s AND item = %(i)s", {"u": user["id"], "i": token})
    return {}

