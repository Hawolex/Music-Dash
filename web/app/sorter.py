"""Sort albums out of download packs into <Artist>/<Album>/.

A library often holds folders like "MP3 ALBUM RELEASES 2026 WEEK 6/Nick Jonas -
Sunday Best/". This module finds every folder with audio (a "unit"; CD1/CD2
sub-folders belong to their parent) and works out where it belongs:

- album        most tracks share one album tag and one artist
                -> <Artist>/<Album>/
- compilation  one album tag, many artists (NOW..., DJ mixes, label samplers)
                -> Various Artists/<Album>/   (kept together), or
                <Series>/<Album>/ when the library has a folder for that
                numbered series ("Absolute Music/")
- singles      a playlist folder of unrelated tracks
                -> each track to <its artist>/Mix/
                A playlist folder still stays together (as a compilation named
                after the folder) when it looks like a DJ mix or DJ-pool pack:
                "Various Artists - ..." folders, mix/mashup/megamix names, or
                mostly mix-style file names ("(Extended Mix)", "(Club Edit)").

Units that already sit in their artist's folder are left alone. Moving never
overwrites. When the target name is taken by a file of exactly the same size
it is the same file, and the pack copy is deleted (if deleting is switched on);
a different file with the same name (another edit/version) is moved in as
"name (2).ext" so both are kept. Folders emptied by a move are
removed, together with leftover sidecar junk (.nfo, .sfv, .m3u, ...).

Needs the library writable and sorting switched on (Server settings).
"""
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path

from .coverfetch import fetch_split_later
from .config import MIX_DIR, MUSIC_ROOT, allow_delete
from .db import fetch_all
from .names import DISC_DIR, is_va, norm
from .relink import relink

log = logging.getLogger("musicweb.sorter")

AUDIO = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aiff", ".aif", ".wma", ".alac", ".ape", ".wv"}
VA = "Various Artists"
# Tag values that are not artists (release-group / site spam).
JUNK_ARTIST = re.compile(r"www\.|https?:|\.(com|net|org|to|cc)\b|torrent", re.I)
# Folder names of continuous mixes, DJ tools and pool packs: keep together.
DJ_MIX = re.compile(r"mixed by|\bdj mix\b|continuous|in the mix|\bepisode\b|\bmix(es)?\b|mastermix|\bdmc\b|"
                    r"re-?grids|toolkit|megamix|mashup|mega ?kutz|\bdj\b|party|hits|top \d+|chart|essentials|"
                    r"\bvol(ume)?\.? ?\d+", re.I)
MIX_TRACK = re.compile(r"\((?:[^)]*\s)?(?:mix|remix|edit|dub|rework|bootleg|mashup|mash-up|intro|clean|dirty)\)|\bremix\b|"
                       r"\b(?:extended|original|club|radio|dub|vip|instrumental) ?(?:mix|edit|cut|version)\b", re.I)
# Leftovers that may be deleted once a folder has no audio and no sub-folders left.
JUNK = {".nfo", ".sfv", ".m3u", ".m3u8", ".txt", ".url", ".jpg", ".jpeg", ".png", ".gif", ".log",
        ".cue", ".md5", ".db", ".ini", ".pls", ".accurip", ".htm", ".html", ".pdf", ".ds_store"}
ALBUM_SHARE = 0.8   # share of tracks that must agree on album (and artist) tag
MIN_ALBUM_TRACKS = 3
SPLIT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|vs\.?|x|&|and|with)\s+|\s*[,;/]\s*|\s+-\s+", re.I)


def primary(artist: str | None) -> str:
    """The main artist of a credit: the part before "feat.", "&", "vs", a comma and the
    like ("Jaa9 & OnklP" -> "Jaa9"); the whole credit when nothing comes before the split."""
    return SPLIT.split(artist or "")[0].strip() or (artist or "").strip()


def clean_name(s: str) -> str:
    """Make a safe single path component (no separators, no leading dots, no trailing spaces/dots)."""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", s or "")
    s = re.sub(r"\s+", " ", s).strip().lstrip(".").rstrip(". ")
    return s[:180] or "Unknown"


def usable_artist(name: str | None) -> bool:
    """Whether a tag value can name an artist folder: not empty and not site/release-group spam."""
    return bool(norm(name)) and not JUNK_ARTIST.search(name or "")


def looks_like_mix(unit: str, tracks: list[dict]) -> bool:
    """A playlist folder that should stay together rather than be split into singles."""
    base = os.path.basename(unit)
    if re.match(r"^\s*(various artists|va)\s*[-–_]", base, re.I) or DJ_MIX.search(base):
        return True
    mixy = sum(1 for t in tracks if MIX_TRACK.search(os.path.basename(t["path"]).replace("_", " ")))
    return mixy >= 0.5 * len(tracks)


def unit_of(path: str) -> str:
    """The folder a track belongs to as a unit: its directory, or the parent of a CD1/Disc 2 folder."""
    d = os.path.dirname(path)
    if d and DISC_DIR.match(os.path.basename(d)) and os.path.dirname(d):
        return os.path.dirname(d)
    return d


def _majority(values):
    """(value, share) of the most common non-empty normalised value; raw spelling kept."""
    vals = [v for v in values if norm(v)]
    if not vals:
        return "", 0.0
    counts = Counter(norm(v) for v in vals)
    key, n = counts.most_common(1)[0]
    spelling = Counter(v.strip() for v in vals if norm(v) == key).most_common(1)[0][0]
    return spelling, n / len(values)


def folder_artist_album(unit: str, album: str):
    """Artist from an "Artist - Album" folder name, when the album part matches the album tag."""
    m = re.match(r"^\s*(.+?)\s+[-–]+\s*(.+)$", os.path.basename(unit))
    if not m or not usable_artist(m.group(1)) or is_va(m.group(1)):
        return None
    if norm(album) and (norm(album) in norm(m.group(2)) or norm(m.group(2)) in norm(album)):
        return m.group(1).strip()
    return None


# A numbered series: "Absolute Music 30", "Now 12", "Hits for Kids 7".
SERIES = re.compile(r"^(.+?)\s+\d{1,3}\b")


def series_home(album: str, has_folder) -> str | None:
    """The library folder that collects a numbered compilation series, when the
    library has one: "Absolute Music 30 (2000)" -> "Absolute Music". `has_folder(name)`
    answers with the folder's spelling, or None."""
    m = SERIES.match(album or "")
    if not m:
        return None
    name = m.group(1).strip()
    if not usable_artist(name) or is_va(name):
        return None
    return has_folder(name)


def untruncated(album: str) -> str:
    """An album tag without a cut-off tail: ID3v1 stops at 30 characters
    ("Absolute Music 40 (Norwegian E" -> "Absolute Music 40")."""
    album = (album or "").strip()
    for opener, closer in (("(", ")"), ("[", "]")):
        cut = album.rfind(opener)
        if cut > 0 and closer not in album[cut:]:
            album = album[:cut].rstrip(" -_")
    return album


def _album_folder_name(unit: str, album: str, artist: str) -> str:
    """The album tag plus the year from the folder name ("Yaqeen (2026)").

    Pack folder names carry noise ("36 - Yaqeen - Marnz Malone"), so the tag
    wins; without a tag the folder name is used with "Artist - " stripped.
    """
    base = os.path.basename(unit)
    year = re.search(r"[\(\[]((?:19|20)\d\d)[\)\]]", base)
    album = untruncated(album)
    if norm(album):
        name = album
        if year and year.group(1) not in album:
            name = f"{album} ({year.group(1)})"
        return clean_name(name)
    for prefix in (artist, VA, "VA", "Various"):
        m = re.match(rf"^\s*{re.escape(prefix)}\s*[-–_]+\s*", base, re.I) if prefix else None
        if m:
            base = base[m.end():]
            break
    return clean_name(base)


def artist_share(artist: str, values: list[str]) -> float:
    """Share of tracks credited to `artist`, counting "Artist & Guest" / "Artist feat. X" as theirs."""
    a = norm(artist)
    if not a or not values:
        return 0.0
    return sum(1 for v in values if norm(v).startswith(a)) / len(values)


def artist_values(tracks: list[dict]) -> list[str]:
    """One artist per track for the majority vote: the album artist when usable, else
    the track's main artist; "" where neither is usable."""
    vals = [t["albumartist"] if usable_artist(t["albumartist"]) else (t["primary_artist"] or primary(t["artist"]))
            for t in tracks]
    return [v if usable_artist(v) else "" for v in vals]


class Planner:
    """Builds the move plan from the catalogue (cached briefly; the catalogue is large)."""

    TTL = 20.0

    def __init__(self):
        """Start with an empty, already expired cache."""
        self._at = 0.0
        self._plan: list[dict] = []

    def plan(self, fresh: bool = False) -> list[dict]:
        """The current plan: rebuilt when `fresh` is set or the cached one is older than TTL seconds."""
        if fresh or time.monotonic() - self._at > self.TTL:
            self._plan = build_plan()
            self._at = time.monotonic()
        return self._plan

    def invalidate(self) -> None:
        """Drop the cached plan (after files were moved), so the next call rebuilds it."""
        self._at = 0.0


def build_plan() -> list[dict]:
    """The move plan for the whole library: one item (see plan_unit) for every unit
    that is not where it belongs, sorted by source folder. Reads every track row."""
    rows = fetch_all("SELECT path, albumartist, artist, primary_artist, album FROM tracks")
    top_spelling: dict[str, str] = {}
    units: dict[str, list[dict]] = {}
    for r in rows:
        first = r["path"].split("/", 1)[0]
        if "/" in r["path"]:
            top_spelling.setdefault(norm(first), first)
        units.setdefault(unit_of(r["path"]), []).append(r)

    def artist_folder(name: str) -> str:
        """Library folder for an artist: "Various Artists", else the existing top-level
        folder with the same normalised name, else a clean new name."""
        if is_va(name):
            return VA
        return top_spelling.get(norm(name)) or clean_name(name)

    def has_folder(name: str) -> str | None:
        """Spelling of the existing top-level folder with this normalised name, or None."""
        return top_spelling.get(norm(name))

    plan = []
    for unit, tracks in units.items():
        item = plan_unit(unit, tracks, artist_folder, has_folder=has_folder)
        if item:
            plan.append(item)
    plan.sort(key=lambda p: p["source"].lower())
    return plan


def _library_folder(name: str) -> str | None:
    """Spelling of an existing top-level library folder, or None."""
    for row in fetch_all("SELECT DISTINCT folder_artist FROM tracks WHERE lower(folder_artist) = lower(%(n)s) LIMIT 1",
                         {"n": name}):
        return row["folder_artist"]
    return name if (MUSIC_ROOT / name).is_dir() else None


def _moved(path: str, unit: str, target: str) -> str:
    """Where a track of `unit` lands when the unit moves to `target`: the same
    place below it. The unit is "" for loose files in the library root."""
    return f"{target}/{path[len(unit):].lstrip('/')}"


def plan_unit(unit: str, tracks: list[dict], artist_folder, in_library: bool = True, has_folder=None) -> dict | None:
    """Plan item for one unit (a folder with its tracks), or None when nothing should move.

    `artist_folder(name)` maps an artist to its library folder. With in_library
    False (imports from outside the library) the unit is never "already sorted":
    every unit gets a target. `has_folder(name)` tells whether the library has a
    top-level folder of that name (its spelling): a numbered compilation series
    with its own folder ("Absolute Music/") collects its editions there instead
    of under Various Artists.
    """
    has_folder = has_folder or _library_folder
    parts = unit.split("/") if unit and in_library else []
    # <Artist>/Mix is the organiser's own singles folder: already sorted.
    if len(parts) == 2 and parts[1] == MIX_DIR:
        return None
    album, album_share = _majority([t["album"] for t in tracks])
    artist_vals = artist_values(tracks)
    artist, _ = _majority(artist_vals)
    share = artist_share(artist, artist_vals)
    # A series folder holding its editions ("Absolute Music/Absolute Music 25
    # (1998)", "In Trance We Trust/In Trance We Trust 020 (...)") is sorted,
    # whatever the tags say (typos, "Mixed by" variants, no tags at all). Only
    # when the parent is not the artist: "Artist/Artist - Album" is not a series.
    if len(parts) == 2 and norm(parts[0]) and norm(parts[1]).startswith(norm(parts[0])) \
            and not any(norm(parts[0]) == norm(primary(t["artist"]) or t["artist"]) for t in tracks):
        return None
    # Under an artist's own folder, an album whose album-artist tag is that
    # artist, or whose tracks name the artist when no single artist has the
    # majority (a remix EP with other artists on top, a split), stays there.
    albumartist, aa_share = _majority([t["albumartist"] for t in tracks])
    if len(parts) == 2 and not is_va(parts[0]) and usable_artist(parts[0]) and (
            (aa_share >= ALBUM_SHARE and norm(albumartist) == norm(parts[0]))
            or (not (artist and share >= ALBUM_SHARE)
                and any(norm(parts[0]) in norm(f"{t['artist']} {t['albumartist']}") for t in tracks))):
        return None

    named_artist = None
    if album_share >= ALBUM_SHARE and not (parts and is_va(parts[0])):
        named_artist = folder_artist_album(unit, album)
        # Trust the folder name only when the tracks' own artist tags name that artist too.
        if named_artist and not any(norm(named_artist) in norm(f"{t['artist']} {t['albumartist']}")
                                    for t in tracks):
            named_artist = None
    # 1-2 tracks only count as an album when the folder is named "Artist - Album".
    if album_share >= ALBUM_SHARE and (len(tracks) >= MIN_ALBUM_TRACKS or named_artist):
        if artist and share >= ALBUM_SHARE and not is_va(artist):
            kind, folder = "album", artist_folder(artist)
        elif named_artist:
            kind, folder, artist = "album", artist_folder(named_artist), named_artist
        else:
            kind, folder = "compilation", series_home(album, has_folder) or VA
        # Already sorted: the unit sits in its artist (or VA) folder, at any depth.
        if parts and norm(parts[0]) == norm(folder):
            return None
        if len(parts) == 2 and is_va(parts[0]) and kind == "compilation" and folder == VA:
            return None
        target = f"{folder}/{_album_folder_name(unit, album, artist)}"
        if target == unit and in_library:
            return None
        return {"source": unit, "kind": kind, "target": target, "tracks": len(tracks),
                "title": album, "artist": folder,
                "moves": [(t["path"], _moved(t["path"], unit, target)) for t in tracks]}
    if looks_like_mix(unit, tracks):
        if parts and is_va(parts[0]):
            return None
        target = f"{VA}/{_album_folder_name(unit, '', VA)}"
        return {"source": unit, "kind": "compilation", "target": target, "tracks": len(tracks),
                "title": os.path.basename(unit), "artist": VA,
                "moves": [(t["path"], _moved(t["path"], unit, target)) for t in tracks]}
    moves = []
    for t in tracks:
        a = t["primary_artist"] or primary(t["artist"]) or t["albumartist"]
        if not usable_artist(a) or is_va(a):
            continue  # no usable artist tag: leave the file where it is
        folder = artist_folder(a)
        if parts and norm(parts[0]) == norm(folder):
            continue  # already in its artist's folder
        moves.append((t["path"], f"{folder}/{MIX_DIR}/{os.path.basename(t['path'])}"))
    if not moves:
        return None
    artists = Counter(m[1].split("/", 1)[0] for m in moves)
    return {"source": unit, "kind": "singles", "target": f"{len(artists)} artists / {MIX_DIR}",
            "tracks": len(moves), "title": os.path.basename(unit) or "(library root)",
            "artist": ", ".join(a for a, _ in artists.most_common(3)),
            "moves": moves}


def _sidecars(unit_dir: Path, target_dir: Path):
    """Non-audio files of an album unit (and of its disc folders), with where they go."""
    for folder in [unit_dir] + [d for d in unit_dir.iterdir() if d.is_dir() and DISC_DIR.match(d.name)]:
        for f in folder.iterdir():
            if f.is_file() and f.suffix.lower() not in AUDIO:
                yield f, target_dir / f.relative_to(unit_dir)


def _inside(p: Path) -> bool:
    """Whether a path, with symlinks and ".." resolved, lies inside the music library."""
    try:
        p.resolve().relative_to(MUSIC_ROOT)
        return True
    except ValueError:
        return False


def _prune(folder: Path) -> None:
    """Remove folders left with only junk, walking up towards the library root."""
    while folder != MUSIC_ROOT and _inside(folder) and folder.is_dir():
        entries = list(folder.iterdir())
        if any(e.is_dir() or e.suffix.lower() in AUDIO for e in entries):
            return
        if any(e.suffix.lower() not in JUNK and e.name.lower() not in JUNK for e in entries):
            return
        for e in entries:
            e.unlink()
        folder.rmdir()
        folder = folder.parent


def _free_name(dst: Path) -> Path:
    """dst, or "name (2).ext", "name (3).ext"... whichever does not exist yet."""
    i = 2
    while True:
        alt = dst.with_name(f"{dst.stem} ({i}){dst.suffix}")
        if not alt.exists():
            return alt
        i += 1


def apply(items: list[dict]) -> dict:
    """Carry out the moves of the given plan items. Never overwrites an existing file.

    Playlists, favourites, ratings and the iPod queue follow each file to its
    new path (relink.py), so nothing drops out of a list because it was sorted.
    """
    moved, skipped, removed, renamed, errors = 0, 0, 0, 0, []
    touched: set[Path] = set()
    relinks: list[tuple[str, str]] = []   # (old, new) library paths of files that now live elsewhere
    for item in items:
        if item.get("album_art"):
            # An album being split: look up each song's own release cover in the background
            # (the songs now stand on their own, so the compilation's folder cover is not reused).
            fetch_split_later([m[0] for m in item["moves"]])
        for src_rel, dst_rel in item["moves"]:
            src, dst = MUSIC_ROOT / src_rel, MUSIC_ROOT / dst_rel
            if not (_inside(src) and _inside(dst.parent)) or not src.is_file():
                skipped += 1
                continue
            if dst.exists():
                if dst.stat().st_size == src.stat().st_size:
                    if allow_delete():  # byte-for-byte the same size: the same file, drop the pack copy
                        try:
                            os.remove(src)
                            removed += 1
                            touched.add(src.parent)
                            relinks.append((src_rel, dst_rel))
                        except OSError as e:
                            errors.append(f"{src_rel}: {e.strerror}")
                    else:
                        skipped += 1
                    continue
                dst = _free_name(dst)  # another version under the same name: keep both
                renamed += 1
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dst)
                moved += 1
                touched.add(src.parent)
                relinks.append((src_rel, dst.relative_to(MUSIC_ROOT).as_posix()))
            except OSError as e:
                errors.append(f"{src_rel}: {e.strerror}")
        if item["kind"] != "singles" and item["source"]:   # the library root's own files belong to no album
            unit_dir, target_dir = MUSIC_ROOT / item["source"], MUSIC_ROOT / item["target"]
            if unit_dir.is_dir() and _inside(unit_dir):
                for f, dst in list(_sidecars(unit_dir, target_dir)):
                    if not dst.exists():
                        try:
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            os.rename(f, dst)
                        except OSError:
                            pass
                touched.add(unit_dir)
        log.info("sorted %s -> %s", item["source"], item["target"])
    for folder in sorted(touched, key=lambda p: len(p.parts), reverse=True):
        for d in [folder] + ([x for x in folder.iterdir() if x.is_dir()] if folder.is_dir() else []):
            _prune(d)
    relink(relinks)
    return {"moved": moved, "skipped": skipped, "removed_duplicates": removed, "renamed": renamed,
            "errors": errors[:20]}


# --------------------------------------------------------------------------- one folder

def _folder_tracks(folder: str) -> list[dict]:
    """Catalogue rows (path and artist/album tags) of every track below a library folder,
    sub-folders included."""
    return fetch_all("""SELECT path, albumartist, artist, primary_artist, album FROM tracks
                        WHERE starts_with(path, %(p)s)""", {"p": folder.rstrip("/") + "/"})


def _artist_folder_name(name: str) -> str:
    """Existing top-level folder with the same normalised name, else a clean new one."""
    if is_va(name):
        return VA
    for row in fetch_all("""SELECT DISTINCT folder_artist FROM tracks
                            WHERE lower(folder_artist) = lower(%(n)s) LIMIT 1""", {"n": name}):
        return row["folder_artist"]
    return clean_name(name)


def folder_options(folder: str) -> dict:
    """What can be done with one album folder: move it to its main artist, or split it."""
    tracks = _folder_tracks(folder)
    if not tracks:
        return {"tracks": 0}
    vals = artist_values(tracks)
    artist, _ = _majority(vals)
    share = artist_share(artist, vals)
    album, _ = _majority([t["album"] for t in tracks])
    out = {"tracks": len(tracks), "artist": None, "album_target": None, "share": round(share, 2)}
    if artist and not is_va(artist) and share >= 0.5:
        out["artist"] = artist
        out["album_target"] = f"{_artist_folder_name(artist)}/{_album_folder_name(folder, album, artist)}"
    split = [t for t in tracks if usable_artist(t["primary_artist"] or primary(t["artist"]))]
    out["split_artists"] = len({norm(t["primary_artist"] or primary(t["artist"])) for t in split})
    out["split_tracks"] = len(split)
    return out


def clean_target(target: str) -> str | None:
    """A user-typed "Artist/Album" folder: at least two plain parts, nothing that climbs."""
    parts = [p.strip() for p in (target or "").replace("\\", "/").split("/")]
    parts = [p for p in parts if p]
    if len(parts) < 2 or any(p in (".", "..") or "\x00" in p or len(p) > 255 for p in parts):
        return None
    return "/".join(parts)


def folder_item(folder: str, mode: str, target: str | None = None) -> dict | None:
    """A plan item (as build_plan makes them) for one folder.

    mode "album": to its main artist; "split": tracks to each artist's Mix folder;
    "to": the whole folder to a user-chosen Artist/Album folder.
    """
    tracks = _folder_tracks(folder)
    if not tracks:
        return None
    if mode == "to":
        target = clean_target(target or "")
        if not target or target == folder:
            return None
        return {"source": folder, "kind": "album", "target": target, "tracks": len(tracks), "title": folder,
                "artist": target.split("/", 1)[0],
                "moves": [(t["path"], target + t["path"][len(folder):]) for t in tracks]}
    if mode == "album":
        target = folder_options(folder).get("album_target")
        if not target or target == folder:
            return None
        return {"source": folder, "kind": "album", "target": target, "tracks": len(tracks), "title": folder,
                "artist": target.split("/", 1)[0],
                "moves": [(t["path"], target + t["path"][len(folder):]) for t in tracks]}
    moves = []
    for t in tracks:
        a = t["primary_artist"] or primary(t["artist"])
        if usable_artist(a) and not is_va(a):
            moves.append((t["path"], f"{_artist_folder_name(a)}/{MIX_DIR}/{os.path.basename(t['path'])}"))
    if not moves:
        return None
    album, share = _majority([t["album"] for t in tracks])
    return {"source": folder, "kind": "singles", "target": "artists / Mix", "tracks": len(moves),
            "title": folder, "artist": "", "moves": moves,
            # A real album being split: sorter.apply then fetches a cover for each track.
            "album_art": album if share >= ALBUM_SHARE else None}
