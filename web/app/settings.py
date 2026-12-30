"""Server settings that an admin changes in the app (Server settings).

Each setting is read the same way: the environment variable when it is set
(.env still wins, so an existing install keeps its values), else the value
saved in the `settings` table, else the built-in default. Values are cached
per process for CACHE_SECONDS (one second), so a change made through one web
worker reaches the other at once.

The table also holds the setup flag (`setup_done_at`) and the internet
switches (`online.*`), which have no environment variable.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from .db import execute_write, fetch_all

log = logging.getLogger("musicweb.settings")

CACHE_SECONDS = 1   # one tiny query a second at most; a change shows up at once in every worker


@dataclass(frozen=True)
class Setting:
    """One setting: its key, the environment variable that overrides it (or None),
    its kind ("int", "float", "str", "bool", "time"), default, what the Settings
    page shows (label, help, group) and, for numbers, the allowed range or, for
    text, the allowed values."""
    key: str
    env: str | None
    kind: str
    default: object
    label: str = ""
    help: str = ""
    group: str = ""
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] = ()


DEFS: dict[str, Setting] = {s.key: s for s in (
    Setting("apps_api", "APPS_API", "bool", True, "Music apps", group="Access",
            help="Apps like Substreamer, Symfonium and Amperfy sign in with an app password (Subsonic API). "
            "Off: the server answers no music app at all; the web player still works."),
    Setting("online.lyrics", None, "bool", False, "Lyrics from LRCLIB", group="Internet",
            help="Sends the artist, title, album and length of the song that plays."),
    Setting("online.covers", None, "bool", False, "Covers from Deezer, iTunes and MusicBrainz", group="Internet",
            help="Sends artist and album names when you use Find covers, and after sorting or importing."),
    Setting("online.podcast_search", None, "bool", False, "Podcast search in Apple's directory", group="Internet",
            help="Sends the words you search for. Adding a feed by its address works either way."),
    Setting("online.updates", None, "bool", False, "Check for a new release", group="Internet",
            help="Asks git.skui.io at start and every 3 hours for the newest release number. Sends nothing about you or your music."),
    Setting("allow_delete", "ALLOW_DELETE", "bool", False, "Delete duplicates", group="Library",
            help="Admins may delete the extra copies of a song on the Duplicates page. "
            "The files are removed from your music folder."),
    Setting("allow_sort", "ALLOW_SORT", "bool", False, "Sort and import", group="Library",
            help="Admins may move albums into Artist/Album folders, and bring in downloads, CD rips and uploads."),
    Setting("ipod_bitrate", "IPOD_BITRATE", "str", "256k", "Quality of MP3 copies for the iPod", group="iPod",
            help="Songs an iPod cannot play are copied as MP3 at this quality. Applies to new copies.",
            choices=("128k", "192k", "256k", "320k")),
    Setting("ipod_cache_mb", "IPOD_CACHE_MB", "int", 4096, "Space for iPod copies (MB)", group="iPod",
            help="The iPod cannot play FLAC and some other files, so they get an MP3 copy when you add them. "
            "The copies are kept so the next sync is quick. When full, the ones used longest ago are deleted. "
            "Your own music files are never touched.", min=256, max=65536),
    Setting("podcast_refresh_hours", "PODCAST_REFRESH_HOURS", "float", 3.0, "Check feeds every (hours)",
            group="Podcasts", help="How often every podcast is checked for new episodes.", min=0.5, max=48),
    Setting("podcast_buffer", "PODCAST_BUFFER", "int", 10, "Extra episodes kept", group="Podcasts",
            help="Episodes kept downloaded on each side of the ones you listen to next.", min=0, max=100),
    Setting("transcode_cache_mb", "TRANSCODE_CACHE_MB", "int", 4096, "Space for converted songs (MB)",
            group="Storage", help="Copies made for listening: Apple Lossless songs as FLAC so every browser can play them, "
            "and smaller MP3s for music apps that ask for lower quality (for example on mobile data). "
            "When full, the ones used longest ago are deleted. Your own music files are never touched.", min=256, max=65536),
    Setting("sql_timeout_ms", "SQL_TIMEOUT_MS", "int", 5000, "Stop a query after (ms)", group="SQL console",
            help="A query that runs longer is stopped.", min=500, max=60000),
    Setting("sql_max_rows", "SQL_MAX_ROWS", "int", 1000, "Rows shown at most", group="SQL console",
            help="A query shows at most this many rows.", min=10, max=100000),
    Setting("setup_done_at", None, "time", None),
)}

_cache: dict[str, object] = {}
_loaded_at = 0.0
_lock = threading.Lock()


def _parse(s: Setting, raw) -> object:
    """`raw` (an environment string or a stored JSON value) as the setting's kind.
    Raises ValueError when it does not fit (wrong type, out of range, not a choice)."""
    if s.kind == "bool":
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"{s.key}: expected on or off")
    if s.kind in ("int", "float"):
        try:
            number = float(raw) if not isinstance(raw, bool) else math.nan
        except (TypeError, ValueError):
            number = math.nan
        if not math.isfinite(number):
            raise ValueError(f"{s.label or s.key}: expected a number")
        if s.kind == "int" and number != int(number):
            raise ValueError(f"{s.label or s.key}: expected a whole number")
        value = int(number) if s.kind == "int" else number
        if (s.min is not None and value < s.min) or (s.max is not None and value > s.max):
            raise ValueError(f"{s.label or s.key}: must be between {s.min:g} and {s.max:g}")
        return value
    if s.kind == "str":
        text = str(raw).strip()
        if s.choices and text not in s.choices:
            raise ValueError(f"{s.label or s.key}: must be one of {', '.join(s.choices)}")
        return text
    return raw   # "time": an ISO string, kept as stored


def _env(s: Setting) -> str | None:
    """The setting's environment value, or None when there is none or it is empty."""
    if not s.env:
        return None
    raw = os.environ.get(s.env, "").strip()
    return raw or None


def _load() -> dict[str, object]:
    """The stored values, from the cache or (when it is older than CACHE_SECONDS) the database.
    A database that cannot be read leaves the last known values (or none) in place."""
    global _cache, _loaded_at
    with _lock:
        if time.monotonic() - _loaded_at < CACHE_SECONDS:
            return _cache
        try:
            _cache = {r["key"]: r["value"] for r in fetch_all("SELECT key, value FROM settings")}
        except Exception as exc:  # noqa: BLE001 - the site keeps running on defaults
            log.warning("settings: cannot read the settings table (%s); using defaults", exc)
        _loaded_at = time.monotonic()
        return _cache


def locked(key: str) -> bool:
    """Whether the setting is fixed by its environment variable (and so not editable in the app)."""
    return _env(DEFS[key]) is not None


def get(key: str):
    """The setting's value now: environment, else database, else default."""
    s = DEFS[key]
    raw = _env(s)
    if raw is not None:
        try:
            return _parse(s, raw)
        except ValueError as exc:
            log.warning("settings: %s=%r ignored (%s)", s.env, raw, exc)
    stored = _load()
    if key in stored:
        try:
            return _parse(s, stored[key])
        except ValueError:
            pass
    return s.default


def online(name: str) -> bool:
    """Whether looking things up on the internet is switched on for `name` (lyrics, covers, podcast_search, updates)."""
    return bool(get(f"online.{name}"))


def setup_done() -> bool:
    """Whether the first-start setup has been finished."""
    return get("setup_done_at") is not None


def save(values: dict, user_id: int | None) -> None:
    """Store several settings at once. Raises ValueError for an unknown key, a key that
    is set in .env, or a value that does not fit; then nothing is stored."""
    clean = {}
    for key, raw in values.items():
        s = DEFS.get(key)
        if s is None or s.kind == "time":
            raise ValueError(f"Unknown setting: {key}")
        if locked(key):
            raise ValueError(f"{s.label} is set in .env and cannot be changed here.")
        clean[key] = _parse(s, raw)
    _write(clean, user_id)


def mark_setup_done(user_id: int | None) -> None:
    """Record that the first-start setup is finished (once; a later call keeps the first time)."""
    execute_write(
        "INSERT INTO settings (key, value, updated_by) VALUES ('setup_done_at', %(v)s, %(u)s) "
        "ON CONFLICT (key) DO NOTHING",
        {"v": json.dumps(datetime.now(timezone.utc).isoformat()), "u": user_id})
    _forget()


def _write(clean: dict, user_id: int | None) -> None:
    """Upsert the given (already checked) values and drop this process's cache."""
    for key, value in clean.items():
        execute_write(
            "INSERT INTO settings (key, value, updated_by) VALUES (%(k)s, %(v)s, %(u)s) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now(), "
            "updated_by = excluded.updated_by",
            {"k": key, "v": json.dumps(value), "u": user_id})
    _forget()


def _forget() -> None:
    """Make the next get() read the database again."""
    global _loaded_at
    with _lock:
        _loaded_at = 0.0


def snapshot() -> dict:
    """Everything the Settings page shows: per editable setting its value, default,
    whether .env fixes it, and the label, help, group and limits."""
    out = {}
    for key, s in DEFS.items():
        if s.kind == "time":
            continue
        out[key] = {"value": get(key), "default": s.default, "locked": locked(key), "env": s.env,
                    "kind": s.kind, "label": s.label, "help": s.help, "group": s.group,
                    "min": s.min, "max": s.max, "choices": list(s.choices)}
    return out
