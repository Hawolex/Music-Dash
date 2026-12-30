"""HTTP endpoints for the Podcasts page and the podcast part of the iPod sync.

  GET    /api/podcasts/search?q=          the iTunes podcast directory
  GET    /api/podcasts/art?url=           search artwork (Apple's image host only; the CSP blocks others)
  GET    /api/podcasts                    subscriptions with episode counts
  POST   /api/podcasts {feed_url}         subscribe
  PATCH  /api/podcasts/{id} {keep?, auto_sync?, direction?, start_episode_id?}
  POST   /api/podcasts/{id}/devices/{guid} {enabled, keep?}  the podcast's own rule for one of my iPods
  DELETE /api/podcasts/{id}               unsubscribe (the downloads go when nobody follows it any more)
  POST   /api/podcasts/{id}/refresh       re-read the feed now
  GET    /api/podcasts/{id}/cover         the podcast's artwork
  GET    /api/podcasts/{id}/episodes      episodes, newest first
  GET    /api/podcasts/episodes/{id}/file the downloaded file (Range, for the player)
  GET    /api/podcasts/episodes/{id}/ipod the bytes to put on the iPod (MP3/M4A, else AAC)
  POST   /api/podcasts/episodes/{id} {played?, position_ms?}  listening state from the web player
  POST   /api/podcasts/ipod-plan {tracks, guid?} store iPod state, return what to add/remove
  POST   /api/podcasts/ipod-settings {file} settings carried on the iPod between servers
                                          (that one lives in podcastshare.py)

Podcasts are per user (podcasts.py): everyone sees and changes only the podcasts
they follow, with their own settings and listening state; a podcast somebody
else follows is "not found" for the rest. The session check is the middleware
in webserve.py; the rules per iPod are set and listed for one's own iPods
(devices.py).
"""
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from typing import Literal

from pydantic import BaseModel, Field

from . import covers, podcastfeed, podcastipod, podcasts, settings
from .auth import require_user
from .db import execute_write, fetch_all, fetch_one
from .devices import require_access, require_owned
from .stream import Unsatisfiable, _file_iter, parse_range
from .guards import json_only
from .sqlparts import by_name

router = APIRouter()

MIME = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "mp4": "video/mp4", "m4v": "video/mp4", "aac": "audio/aac",
        "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg", "mov": "video/quicktime",
        "wav": "audio/wav", "flac": "audio/flac"}
ART_HOSTS = (".mzstatic.com",)


# A podcast as one user sees it: the feed's details with that user's settings.
PODCAST_ROW = """SELECT p.id, p.feed_url, p.title, p.author, p.description, p.image_url, p.checked_at, p.error,
                        s.keep, s.auto_sync, s.direction, s.start_episode_id, s.settings_at, s.added_at
                 FROM podcasts p JOIN podcast_subscriptions s ON s.podcast_id = p.id AND s.user_id = %(u)s"""


def _podcast(podcast_id: int, user: dict) -> dict:
    """The podcast with this user's settings, or 404 when they do not follow it."""
    row = fetch_one(f"{PODCAST_ROW} WHERE p.id = %(id)s", {"id": podcast_id, "u": user["id"]})
    if not row:
        raise HTTPException(404, "Podcast not found.")
    return row


def _episode(episode_id: int, user: dict) -> dict:
    """The episode as this user's podcasts.RANKED row (their settings, state and place
    in their window), or 404 when they do not follow its podcast."""
    rows = podcastipod.episode_rows([episode_id], user["id"])
    if episode_id not in rows:
        raise HTTPException(404, "Episode not found.")
    return rows[episode_id]


# --------------------------------------------------------------------------- directory

@router.get("/api/podcasts/search")
def search(q: str = Query(min_length=1, max_length=200)):
    """Podcasts matching `q` in the iTunes directory; 502 when the directory does not answer,
    409 while podcast search is switched off (adding a feed by its address still works)."""
    if not settings.online("podcast_search"):
        raise HTTPException(409, "Podcast search is switched off. An admin can switch it on in Server settings. "
                                 "You can still add a podcast by its feed address.")
    try:
        return {"results": podcastfeed.search(q)}
    except podcastfeed.FeedError as exc:
        raise HTTPException(502, str(exc))


@router.get("/api/podcasts/art")
def art(url: str = Query(min_length=8, max_length=2000)):
    """Artwork of a search result, proxied because the page may only load its own images."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if not host.endswith(ART_HOSTS):
        raise HTTPException(400, "Not an artwork URL.")
    try:
        with podcastfeed.open_url(url, timeout=15) as res:
            data = res.read(5 * 1024 * 1024)
            kind = res.headers.get("Content-Type", "image/jpeg")
    except Exception:
        raise HTTPException(502, "Artwork not available.")
    if not kind.startswith("image/"):
        raise HTTPException(502, "Artwork not available.")
    return Response(data, media_type=kind, headers={"Cache-Control": "public, max-age=86400"})


# --------------------------------------------------------------------------- subscriptions

def _device_rules(user: dict) -> dict[int, list[dict]]:
    """Podcast id -> its rules for my iPods ([{guid, enabled, keep}]); an admin gets every iPod's."""
    rows = fetch_all("""SELECT pd.podcast_id, pd.guid, pd.enabled, pd.keep
                        FROM podcast_devices pd JOIN ipod_devices d ON d.guid = pd.guid
                        WHERE d.user_id = %(u)s OR %(admin)s ORDER BY pd.guid""",
                     {"u": user["id"], "admin": bool(user.get("is_admin"))})
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r["podcast_id"], []).append({"guid": r["guid"], "enabled": r["enabled"], "keep": r["keep"]})
    return out


@router.get("/api/podcasts")
def list_podcasts(user: dict = Depends(require_user)):
    """The podcasts this user follows, by title, with their settings and counts.

    Counts: episodes in all, downloaded, on the iPod, unplayed ones inside the
    keep-N window; plus the bytes on disk and the date of the newest episode.
    `devices` holds the podcast's own rules for my iPods (an iPod without a
    rule follows the podcast's auto_sync and keep).
    """
    rows = fetch_all(
        f"""SELECT p.id, p.feed_url, p.title, p.author, p.description, s.keep, s.auto_sync, s.added_at,
                   p.checked_at, p.error, s.direction, s.start_episode_id,
                   (SELECT title FROM episodes WHERE id = s.start_episode_id) AS start_title,
                   count(x.id) AS episodes, count(x.file) AS downloaded,
                   count(x.id) FILTER (WHERE x.on_ipod) AS on_ipod,
                   count(x.id) FILTER (WHERE x.kept AND NOT x.played) AS unplayed,
                   coalesce(sum(x.size) FILTER (WHERE x.file IS NOT NULL), 0) AS bytes,
                   max(x.published) AS latest
            FROM podcast_subscriptions s JOIN podcasts p ON p.id = s.podcast_id
            LEFT JOIN ({podcasts.ranked(user["id"])}) x ON x.podcast_id = p.id
            WHERE s.user_id = %(u)s
            GROUP BY p.id, s.user_id, s.podcast_id ORDER BY {by_name('p.title')}""", {"u": user["id"]})
    rules = _device_rules(user)
    for r in rows:
        r["devices"] = rules.get(r["id"], [])
    return {"podcasts": rows}


class Subscribe(BaseModel):
    """Body of POST /api/podcasts."""
    feed_url: str = Field(min_length=8, max_length=2000)


@router.post("/api/podcasts", dependencies=[Depends(json_only)])
def subscribe(body: Subscribe, user: dict = Depends(require_user)):
    """Follow a feed: it is fetched and stored now (shared with anyone else who
    follows it), and the refresher is woken to download.

    Returns the podcast row; 400 when the URL is refused or the feed cannot be read.
    """
    try:
        row = podcasts.subscribe(body.feed_url, user["id"])
    except podcastfeed.FeedError as exc:
        raise HTTPException(400, str(exc))
    podcasts.refresher.wake()
    return row


class Settings(BaseModel):
    """Body of PATCH /api/podcasts/{id}; a field left out (or null) stays as it is."""
    keep: int | None = Field(default=None, ge=1, le=100)
    auto_sync: bool | None = None
    direction: Literal["newest", "forward"] | None = None
    start_episode_id: int | None = None   # with direction "forward": listen from this episode on; 0 = from the first


@router.patch("/api/podcasts/{podcast_id}", dependencies=[Depends(json_only)])
def update(podcast_id: int, body: Settings, user: dict = Depends(require_user)):
    """Change my keep, auto-sync, direction and/or start episode; returns the podcast row.

    Stamps settings_at (podcastshare.py compares it with the iPod's file) and
    wakes the refresher, since the window may have moved. 400 when the start
    episode belongs to another podcast.
    """
    _podcast(podcast_id, user)
    start = body.start_episode_id
    if start:
        if not fetch_one("SELECT 1 FROM episodes WHERE id = %(e)s AND podcast_id = %(p)s", {"e": start, "p": podcast_id}):
            raise HTTPException(400, "That episode is not in this podcast.")
    execute_write("""UPDATE podcast_subscriptions
                     SET keep = coalesce(%(k)s::int, keep), auto_sync = coalesce(%(a)s::boolean, auto_sync),
                            direction = coalesce(%(d)s::text, direction),
                            start_episode_id = CASE WHEN %(s)s::int IS NULL THEN start_episode_id
                                                    WHEN %(s)s::int = 0 THEN NULL ELSE %(s)s::int END,
                            settings_at = now()
                     WHERE podcast_id = %(id)s AND user_id = %(u)s""",
                  {"id": podcast_id, "u": user["id"], "k": body.keep, "a": body.auto_sync, "d": body.direction, "s": start})
    podcasts.refresher.wake()
    return _podcast(podcast_id, user)


class DeviceRule(BaseModel):
    """Body of POST /api/podcasts/{id}/devices/{guid}."""
    enabled: bool = True
    keep: int | None = Field(default=None, ge=1, le=100)   # null: the podcast's own number of episodes


@router.post("/api/podcasts/{podcast_id}/devices/{guid}", dependencies=[Depends(json_only)])
def set_device_rule(podcast_id: int, guid: str, body: DeviceRule, user: dict = Depends(require_user)):
    """The podcast's own rule for one of my iPods: off for that iPod, or its own
    number of episodes. Enabled with no number is the same as no rule, and the
    rule is dropped. Returns {podcast_id, guid, enabled, keep}; 404 when the
    podcast or the iPod is not known (somebody else's iPod counts as unknown).
    The refresher is woken, since a larger number needs more downloads.
    """
    _podcast(podcast_id, user)
    guid = require_owned(guid, user)
    params = {"p": podcast_id, "g": guid, "e": body.enabled, "k": body.keep}
    if body.enabled and body.keep is None:
        execute_write("DELETE FROM podcast_devices WHERE podcast_id = %(p)s AND guid = %(g)s", params)
    else:
        execute_write("""INSERT INTO podcast_devices (podcast_id, guid, enabled, keep) VALUES (%(p)s, %(g)s, %(e)s, %(k)s)
                         ON CONFLICT (podcast_id, guid) DO UPDATE SET enabled = excluded.enabled, keep = excluded.keep""",
                      params)
    podcasts.refresher.wake()
    return {"podcast_id": podcast_id, "guid": guid, "enabled": body.enabled, "keep": body.keep}


@router.delete("/api/podcasts/{podcast_id}")
def unsubscribe(podcast_id: int, user: dict = Depends(require_user)):
    """Stop following a podcast (my settings and listening state for it go). When
    nobody follows it any more, it and its downloaded files go. 404 when I do not follow it."""
    if not podcasts.unsubscribe(podcast_id, user["id"]):
        raise HTTPException(404, "Podcast not found.")
    return {"deleted": podcast_id}


@router.post("/api/podcasts/{podcast_id}/refresh", dependencies=[Depends(json_only)])
def refresh(podcast_id: int, user: dict = Depends(require_user)):
    """Re-read the feed now and wake the refresher; returns how many episodes were new. 502 when the feed fails."""
    _podcast(podcast_id, user)
    try:
        new = podcasts.refresh(podcast_id)
    except podcastfeed.FeedError as exc:
        raise HTTPException(502, str(exc))
    podcasts.refresher.wake()
    return {"new": new}


@router.get("/api/podcasts/{podcast_id}/cover")
def cover(request: Request, podcast_id: int, size: int | None = Query(None, ge=16, le=2000)):
    """The stored artwork; 404 when there is none. With `size`: a JPEG that fits (one of
    covers.SIZES), resized once and kept in the cover cache, since feeds often ship
    pictures of several megabytes. Without: the file as stored, its type told from the
    first bytes (PNG, WebP, else taken as JPEG)."""
    path = podcasts.cover_path(podcast_id)
    if not path.is_file():
        raise HTTPException(404, "No cover.")
    if size is not None:
        size = min(covers.SIZES, key=lambda s: abs(s - size))
        etag = f'"pod{podcast_id}-{path.stat().st_mtime_ns}-{size}"'
        headers = {"Cache-Control": "no-cache", "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        data = covers.cached(f"podcast:{path}:{path.stat().st_mtime_ns}", size, path.read_bytes)
        if data:
            return Response(data, media_type="image/jpeg", headers=headers)
    with open(path, "rb") as fh:
        head = fh.read(12)
    kind = "image/png" if head.startswith(b"\x89PNG") else "image/webp" if head[8:12] == b"WEBP" else "image/jpeg"
    return FileResponse(path, media_type=kind, headers={"Cache-Control": "no-cache"})


@router.get("/api/podcasts/{podcast_id}/episodes")
def episodes(podcast_id: int, user: dict = Depends(require_user)):
    """The podcast (with `devices`, its own rules for my iPods) and all its episodes, newest first, each
    with its download and listening state and its place in the window (rank, kept, buffered, recent: see
    podcasts.RANKED)."""
    podcast = _podcast(podcast_id, user)
    podcast["devices"] = _device_rules(user).get(podcast_id, [])
    rows = fetch_all(
        f"""SELECT id, guid, title, description, published, url, size, duration_s, file IS NOT NULL AS downloaded,
                   downloaded_at, position_ms, played, play_count, on_ipod, state_at, rank, kept, buffered, recent
            FROM ({podcasts.ranked(user["id"])}) x WHERE podcast_id = %(id)s ORDER BY {podcasts.LIST_ORDER}""",
        {"id": podcast_id})
    return {"podcast": podcast, "episodes": rows}


# --------------------------------------------------------------------------- episodes

@router.api_route("/api/podcasts/episodes/{episode_id}/file", methods=["GET", "HEAD"])
def episode_file(episode_id: int, request: Request, user: dict = Depends(require_user)):
    """The downloaded file, with Range support so the player can seek."""
    path = podcasts.episode_path(_episode(episode_id, user))
    if not path or not path.is_file():
        raise HTTPException(404, "This episode is not downloaded yet.")
    media_type = MIME.get(path.suffix.lower().lstrip("."), "application/octet-stream")
    size = path.stat().st_size
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    start, end, status = 0, size - 1, 200
    try:
        span = parse_range(request.headers.get("range") or "", size)
    except Unsatisfiable:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    if span:
        start, end = span
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        status = 206
    headers["Content-Length"] = str(end - start + 1)
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers, media_type=media_type)
    return StreamingResponse(_file_iter(path, start, end), status_code=status, headers=headers, media_type=media_type)


@router.get("/api/podcasts/episodes/{episode_id}/ipod")
def episode_for_ipod(episode_id: int, user: dict = Depends(require_user)):
    """The bytes to copy onto the iPod: MP3/M4A as they are, anything else as MP3."""
    from .ipodsync import ipod_copy  # only this endpoint needs ipodsync (no import cycle: ipodsync does not import this module)
    row = _episode(episode_id, user)
    path = podcasts.episode_path(row)
    if not path or not path.is_file():
        raise HTTPException(404, "This episode is not downloaded yet.")
    ext = podcastipod.ipod_ext(row)
    out = path if path.suffix.lower().lstrip(".") == ext else ipod_copy(path)
    return FileResponse(out, media_type="audio/mpeg" if ext == "mp3" else "audio/mp4",
                        headers={"X-Ipod-Ext": ext, "Cache-Control": "no-store",
                                 "Access-Control-Expose-Headers": "X-Ipod-Ext"})


class EpisodeState(BaseModel):
    """Mark played / unplayed, or save the web player's position (ms). Either or both."""
    played: bool | None = None
    position_ms: int | None = Field(default=None, ge=0)


@router.post("/api/podcasts/episodes/{episode_id}", dependencies=[Depends(json_only)])
def set_episode(episode_id: int, body: EpisodeState, user: dict = Depends(require_user)):
    """Remember my listening state from the web player (podcasts.save_state: newer
    than the iPod's, so the next sync pushes it onto the iPod)."""
    _episode(episode_id, user)
    if body.played is None and body.position_ms is None:
        raise HTTPException(400, "Give played and/or position_ms.")
    podcasts.save_state(user["id"], episode_id, played=body.played, position_ms=body.position_ms)
    row = fetch_one("SELECT played, position_ms FROM episode_states WHERE user_id = %(u)s AND episode_id = %(id)s",
                    {"u": user["id"], "id": episode_id})
    return {"id": episode_id, "played": row["played"], "position_ms": row["position_ms"]}


# --------------------------------------------------------------------------- iPod

class IpodTrack(BaseModel):
    """One podcast track as the browser read it off the iPod, with its play count and bookmark (see podcastipod.plan)."""
    id: int
    dbid: str | None = Field(default=None, max_length=32)
    title: str = Field(default="", max_length=2000)
    album: str = Field(default="", max_length=2000)
    podcast_url: str = Field(default="", max_length=4000)
    podcast_rss: str = Field(default="", max_length=4000)
    length_ms: int = 0
    play_count: int = 0
    bookmark_ms: int = 0
    active: bool = False   # played on the iPod since the last sync (Play Counts entry)
    episode_id: int | None = None


class IpodPlan(BaseModel):
    """Body of POST /api/podcasts/ipod-plan: the podcast tracks that are on the iPod now."""
    tracks: list[IpodTrack] = Field(default_factory=list, max_length=20000)
    guid: str | None = Field(default=None, max_length=32)   # the iPod's GUID, when the browser knows it


@router.post("/api/podcasts/ipod-plan", dependencies=[Depends(json_only)])
def ipod_plan(body: IpodPlan, user: dict = Depends(require_user)):
    """Store each episode's iPod state; return episodes to add and iPod track ids to remove.

    With the iPod's GUID its own podcast rules apply (podcastipod.plan); 403
    when that iPod belongs to another user.
    """
    guid = require_access(body.guid, user) if body.guid else None
    return podcastipod.plan([t.model_dump() for t in body.tracks], podcastipod.listener(guid, user), guid)
