"""Podcast feeds: fetch and parse RSS 2.0 (with the iTunes namespace), and search.

Pure functions without database access, so they are easy to test:

  fetch(url)          -> feed bytes (size and time limited, http/https only)
  parse(data)         -> Feed with its Episodes
  search(term)        -> podcasts from the iTunes Search API
  extension(url, mime)-> file extension to store a download under
                         (mime: the Content-Type the download came with)
"""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
USER_AGENT = "MusicDash/1.0 (podcast client)"
MAX_FEED_BYTES = 20 * 1024 * 1024
TIMEOUT = 30
MAX_TEXT = 20000
SEARCH_URL = "https://itunes.apple.com/search"
AUDIO_EXTS = ("mp3", "m4a", "mp4", "m4v", "aac", "ogg", "oga", "opus", "mov", "wav", "flac")
MIME_EXTS = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/x-m4a": "m4a", "audio/mp4": "m4a",
             "audio/m4a": "m4a", "audio/aac": "aac", "audio/x-aac": "aac", "video/mp4": "mp4",
             "video/x-m4v": "m4v", "audio/ogg": "ogg", "audio/opus": "opus", "video/quicktime": "mov"}


class FeedError(Exception):
    """The feed could not be fetched or is not a podcast feed."""


@dataclass
class Episode:
    """One feed item that has a media file (enclosure), as parsed from the feed."""
    guid: str
    title: str
    description: str = ""
    published: datetime | None = None
    url: str = ""
    size: int = 0
    duration_s: int = 0


@dataclass
class Feed:
    """A parsed feed: the podcast's details and its episodes in feed order."""
    title: str
    author: str = ""
    description: str = ""
    image_url: str = ""
    episodes: list[Episode] = field(default_factory=list)


# --------------------------------------------------------------------------- fetch

def _require_public(host: str) -> None:
    """Refuse a host that is, or resolves to, this machine or a private network.

    Feed, cover and episode URLs come from users and from third-party feeds.
    Without this check a feed could make the server fetch addresses on its own
    network (a router, another container) and hand the answer back as a
    "cover" or an "episode".
    """
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise FeedError("That host name could not be looked up.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global:
            raise FeedError("Feeds on private or local network addresses are not fetched.")


def check_url(url: str) -> str:
    """Only plain http(s) URLs on the public internet are fetched."""
    url = (url or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FeedError("Give an http:// or https:// feed URL.")
    _require_public(parts.hostname)
    return url


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Follows redirects only to URLs that pass check_url (a public feed may not bounce us inwards)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Called by urllib for every redirect; a refused target ends the fetch with a FeedError."""
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_CheckedRedirects)


def open_url(url: str, timeout: int = TIMEOUT):
    """Open a checked URL for reading (the caller closes it); redirects are checked too."""
    req = urllib.request.Request(check_url(url), headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    return _opener.open(req, timeout=timeout)


def fetch(url: str) -> bytes:
    """The feed's bytes. FeedError when the URL is refused, the fetch fails or the feed is over MAX_FEED_BYTES."""
    try:
        with open_url(url) as res:
            data = res.read(MAX_FEED_BYTES + 1)
    except FeedError:
        raise
    except Exception as exc:
        raise FeedError(f"Could not fetch the feed: {exc}") from None
    if len(data) > MAX_FEED_BYTES:
        raise FeedError("The feed is too large.")
    return data


# --------------------------------------------------------------------------- parse

def plain(text: str | None) -> str:
    """Show notes as plain text: tags dropped, entities decoded, whitespace folded."""
    text = re.sub(r"<br\s*/?>|</p>", "\n", text or "", flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:MAX_TEXT]


def duration(text: str | None) -> int:
    """itunes:duration as seconds: "3600", "59:30" or "1:02:03"."""
    parts = (text or "").strip().split(":")
    try:
        nums = [float(p) for p in parts if p != ""]
    except ValueError:
        return 0
    total = 0.0
    for n in nums[-3:]:
        total = total * 60 + n
    return int(total)


def pub_date(text: str | None) -> datetime | None:
    """A pubDate as a datetime with a zone: RFC 2822, else ISO 8601; no zone given counts as UTC. None when unreadable."""
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _text(el, tag: str) -> str:
    """The stripped text of the element's first `tag` child, "" when it is missing or empty."""
    found = el.find(tag)
    return (found.text or "").strip() if found is not None and found.text else ""


def _int(text: str) -> int:
    """A non-negative int from text (the enclosure's length); 0 when it is not a number."""
    try:
        return max(0, int(text.strip()))
    except (ValueError, AttributeError):
        return 0


def _episode(item) -> Episode | None:
    """The Episode of one <item>, or None when it has no enclosure URL. Without a guid, that URL is the guid."""
    enc = item.find("enclosure")
    url = (enc.get("url") or "").strip() if enc is not None else ""
    if not url:
        return None  # not an audio episode (text post, trailer without media)
    title = _text(item, "title") or "Untitled episode"
    guid = _text(item, "guid") or url
    notes = _text(item, f"{CONTENT}encoded") or _text(item, "description") or _text(item, f"{ITUNES}summary")
    return Episode(guid=guid[:1000], title=title[:1000], description=plain(notes),
                   published=pub_date(_text(item, "pubDate")), url=url,
                   size=_int(enc.get("length") or ""),
                   duration_s=duration(_text(item, f"{ITUNES}duration")))


def parse(data: bytes) -> Feed:
    """An RSS 2.0 podcast feed. Raises FeedError for anything else."""
    if b"<!ENTITY" in data[:8192]:
        raise FeedError("The feed declares XML entities; refused.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise FeedError(f"The feed is not valid XML: {exc}") from None
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise FeedError("This is not an RSS podcast feed.")
    image = channel.find(f"{ITUNES}image")
    image_url = (image.get("href") or "").strip() if image is not None else ""
    if not image_url:
        image_url = _text(channel, "image/url")
    feed = Feed(title=(_text(channel, "title") or "Untitled podcast")[:500],
                author=(_text(channel, f"{ITUNES}author") or _text(channel, "managingEditor"))[:500],
                description=plain(_text(channel, "description") or _text(channel, f"{ITUNES}summary")),
                image_url=image_url)
    seen = set()
    for item in channel.findall("item"):
        ep = _episode(item)
        if ep and ep.guid not in seen:
            seen.add(ep.guid)
            feed.episodes.append(ep)
    return feed


def url_extension(url: str) -> str:
    """mp3/m4a/... when the URL's path ends in a known audio extension, else ""."""
    path = urllib.parse.urlsplit(url or "").path.lower()
    ext = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    return ext if ext in AUDIO_EXTS else ""


def extension(url: str, mime: str = "") -> str:
    """mp3/m4a/... from the enclosure URL, else from a MIME type; mp3 when unknown."""
    return url_extension(url) or MIME_EXTS.get((mime or "").split(";")[0].strip().lower(), "mp3")


# --------------------------------------------------------------------------- search

def search(term: str, limit: int = 25) -> list[dict]:
    """Podcasts matching `term` in the iTunes directory (title, author, feed, artwork)."""
    query = urllib.parse.urlencode({"media": "podcast", "term": term, "limit": limit})
    try:
        with open_url(f"{SEARCH_URL}?{query}", timeout=15) as res:
            body = json.loads(res.read(5 * 1024 * 1024))
    except Exception as exc:
        raise FeedError(f"The podcast directory did not answer: {exc}") from None
    out = []
    for r in body.get("results", []):
        if not r.get("feedUrl"):
            continue
        out.append({"title": r.get("collectionName") or r.get("trackName") or "",
                    "author": r.get("artistName") or "", "feed_url": r["feedUrl"],
                    "image_url": r.get("artworkUrl600") or r.get("artworkUrl100") or "",
                    "episodes": r.get("trackCount") or 0, "genre": r.get("primaryGenreName") or ""})
    return out
