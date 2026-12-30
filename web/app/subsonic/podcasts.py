"""Podcasts for music apps: channels, episodes, subscribing and refreshing.

The podcasts are the Podcasts page's (web/app/podcasts.py): each user sees and
changes only the podcasts they follow, with their own listening state. A channel
is a podcast ("c<id>"), an episode "e<id>". An episode can be streamed once it
is downloaded; which ones are downloaded follows each podcast's Keep setting on
the Podcasts page, so downloadPodcastEpisode cannot force one (it says so).

Where an app stops in an episode (createBookmark) and that it finished one
(scrobble) are saved as the user's listening state, like the web player's, so
the site and their next iPod sync see it too (see resume.py and annotate.py).
"""
import threading

from .. import podcasts as engine
from ..db import fetch_all, fetch_one
from ..podcastfeed import FeedError
from ..sqlparts import by_name
from . import ids
from .models import iso
from .respond import ApiError, ERR_GENERIC, ERR_MISSING_PARAM, ERR_NOT_FOUND

# Extension -> contentType for downloaded episodes.
CONTENT_TYPE = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "mp4": "video/mp4", "m4v": "video/mp4",
                "aac": "audio/aac", "ogg": "audio/ogg", "opus": "audio/ogg", "wav": "audio/wav", "flac": "audio/flac"}

EPISODE_COLUMNS = """id, podcast_id, guid, title, description, published, size, duration_s, file,
                     position_ms, played, podcast_title, podcast_author"""


def channel_tree(row: dict, episodes: list[dict] | None = None) -> dict:
    """One podcast row as a Subsonic <channel> node (with its episodes when given)."""
    node = {
        "id": ids.podcast_id(row["id"]),
        "url": row["feed_url"],
        "title": row["title"] or row["feed_url"],
        "description": row.get("description") or None,
        "coverArt": ids.podcast_id(row["id"]),
        "originalImageUrl": row.get("image_url") or None,
        "status": "error" if row.get("error") else "completed",
        "errorMessage": row.get("error") or None,
    }
    if episodes is not None:
        node["episode"] = [episode_tree(e) for e in episodes]
    return node


def episode_tree(row: dict) -> dict:
    """One episode row (EPISODE_COLUMNS) as a Subsonic <episode> node."""
    ext = (row.get("file") or "").rsplit(".", 1)[-1].lower() if row.get("file") else None
    eid = ids.episode_id(row["id"])
    return {
        "id": eid,
        "streamId": eid if row.get("file") else None,
        "channelId": ids.podcast_id(row["podcast_id"]),
        "parent": ids.podcast_id(row["podcast_id"]),
        "isDir": False,
        "type": "podcast",
        "title": row["title"] or "(untitled)",
        "album": row.get("podcast_title") or None,
        "artist": row.get("podcast_author") or row.get("podcast_title") or None,
        "description": row.get("description") or None,
        "publishDate": iso(row.get("published")),
        "year": row["published"].year if row.get("published") else None,
        "status": "completed" if row.get("file") else "new",
        "coverArt": ids.podcast_id(row["podcast_id"]),
        "duration": row.get("duration_s") or None,
        "size": row.get("size") or None,
        "suffix": ext,
        "contentType": CONTENT_TYPE.get(ext) if ext else None,
        "played": bool(row.get("played")),
    }


def episodes_where(uid: int, where: str, params: dict, tail: str = "") -> list[dict]:
    """User `uid`'s episode rows (EPISODE_COLUMNS: their listening state, the
    podcast's title and author) matching `where`, of the podcasts they follow."""
    return fetch_all(
        f"""SELECT {EPISODE_COLUMNS} FROM (
                SELECT e.id, e.podcast_id, e.guid, e.title, e.description, e.published, e.size, e.duration_s, e.file,
                       coalesce(st.position_ms, 0) AS position_ms, coalesce(st.played, false) AS played,
                       p.title AS podcast_title, p.author AS podcast_author
                FROM podcast_subscriptions s
                JOIN episodes e ON e.podcast_id = s.podcast_id
                JOIN podcasts p ON p.id = e.podcast_id
                LEFT JOIN episode_states st ON st.episode_id = e.id AND st.user_id = s.user_id
                WHERE s.user_id = %(md_uid)s) x
            WHERE {where} ORDER BY {engine.LIST_ORDER} {tail}""", {**params, "md_uid": uid})


def episode_row(uid: int, token: str) -> dict | None:
    """The episode row behind an "e<id>" id, or None (also when user `uid` does not follow its podcast)."""
    number = ids.number(ids.EPISODE, token)
    if number is None:
        return None
    rows = episodes_where(uid, "id = %(id)s", {"id": number})
    return rows[0] if rows else None


def _require_podcast(params) -> int:
    """The podcast row id named by `id` ("c<id>"), or a Subsonic error."""
    number = ids.number(ids.PODCAST, params.get("id") or "")
    if number is None:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing or not a podcast.")
    return number


# --------------------------------------------------------------------------- reading

def get_podcasts(params, user) -> dict:
    """All podcasts (or the one named by `id`), with their episodes unless includeEpisodes=false."""
    with_episodes = (params.get("includeEpisodes") or "true").lower() != "false"
    where, sql = "TRUE", {"u": user["id"]}
    if params.get("id"):
        where, sql = "p.id = %(id)s", {"u": user["id"], "id": _require_podcast(params)}
    rows = fetch_all(f"""SELECT p.* FROM podcasts p JOIN podcast_subscriptions s ON s.podcast_id = p.id AND s.user_id = %(u)s
                         WHERE {where} ORDER BY {by_name('p.title')}, p.id""", sql)
    if params.get("id") and not rows:
        raise ApiError(ERR_NOT_FOUND, "Podcast not found.")
    by_podcast: dict[int, list[dict]] = {}
    if with_episodes and rows:
        for e in episodes_where(user["id"], "podcast_id = ANY(%(p)s)", {"p": [r["id"] for r in rows]}):
            by_podcast.setdefault(e["podcast_id"], []).append(e)
    return {"podcasts": {"channel": [channel_tree(r, by_podcast.get(r["id"], []) if with_episodes else None)
                                     for r in rows]}}


def get_newest_podcasts(params, user) -> dict:
    """The newest episodes across all podcasts (count, default 20)."""
    try:
        count = max(1, min(int(params.get("count", 20)), 200))
    except (TypeError, ValueError):
        count = 20
    rows = episodes_where(user["id"], "TRUE", {"n": count}, "LIMIT %(n)s")
    return {"newestPodcasts": {"episode": [episode_tree(r) for r in rows]}}


def get_podcast_episode(params, user) -> dict:
    """One episode by id (OpenSubsonic getPodcastEpisode)."""
    row = episode_row(user["id"], params.get("id") or "")
    if not row:
        raise ApiError(ERR_NOT_FOUND, "Episode not found.")
    return {"podcastEpisode": episode_tree(row)}


# --------------------------------------------------------------------------- changing

def refresh_podcasts(params, user) -> dict:
    """Re-read the feeds of the podcasts this user follows, in the background (the app gets its answer at once)."""
    mine = fetch_all("SELECT podcast_id AS id FROM podcast_subscriptions WHERE user_id = %(u)s", {"u": user["id"]})

    def work():
        """Thread body: refresh each podcast; one failing feed does not stop the rest."""
        for row in mine:
            try:
                engine.refresh(row["id"])
            except Exception:   # the error is stored on the podcast by engine.refresh
                pass
    threading.Thread(target=work, name="subsonic-podcast-refresh", daemon=True).start()
    return {}


def create_podcast_channel(params, user) -> dict:
    """Subscribe to the feed at `url` (as the Podcasts page's Add)."""
    url = (params.get("url") or "").strip()
    if not url:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'url' is missing.")
    try:
        engine.subscribe(url, user["id"])
    except (FeedError, ValueError) as exc:
        raise ApiError(ERR_GENERIC, f"Could not subscribe: {exc}")
    return {}


def delete_podcast_channel(params, user) -> dict:
    """Stop following a podcast, as on the Podcasts page (its downloads go when nobody follows it any more)."""
    if not engine.unsubscribe(_require_podcast(params), user["id"]):
        raise ApiError(ERR_NOT_FOUND, "Podcast not found.")
    return {}


def delete_podcast_episode(params, user) -> dict:
    """"Delete" an episode: mark it played, so it leaves the Keep window and its
    download is cleaned up like any finished episode (the feed would bring it back
    if it were removed outright)."""
    row = episode_row(user["id"], params.get("id") or "")
    if not row:
        raise ApiError(ERR_NOT_FOUND, "Episode not found.")
    mark_played(user["id"], row["id"])
    return {}


def download_podcast_episode(params, user) -> dict:
    """Downloads follow each podcast's Keep setting; one episode cannot be forced from an app."""
    if not episode_row(user["id"], params.get("id") or ""):
        raise ApiError(ERR_NOT_FOUND, "Episode not found.")
    raise ApiError(ERR_GENERIC, "Episodes are downloaded by the podcast's Keep setting on the Podcasts page "
                                "of Music Dash; raise Keep there to get more.")


# --------------------------------------------------------------------------- listening state

def _follows_episode(uid: int, episode_id: int) -> bool:
    """Whether user `uid` follows the podcast of this episode."""
    return bool(fetch_one("""SELECT 1 FROM episodes e JOIN podcast_subscriptions s ON s.podcast_id = e.podcast_id
                             WHERE e.id = %(e)s AND s.user_id = %(u)s""", {"e": episode_id, "u": uid}))


def mark_played(uid: int, episode_id: int) -> None:
    """Mark an episode finished for user `uid` (as the web player does: position back
    to 0, newer than the iPod's state). Nothing for a podcast they do not follow."""
    if _follows_episode(uid, episode_id):
        engine.save_state(uid, episode_id, played=True)


def save_position(uid: int, episode_id: int, position_ms: int) -> None:
    """Remember where user `uid`'s app stopped in an episode (shared with their site
    and iPod). Nothing for a podcast they do not follow."""
    if _follows_episode(uid, episode_id):
        engine.save_state(uid, episode_id, position_ms=max(0, int(position_ms)))
