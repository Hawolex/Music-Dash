"""Import albums from folders outside the library: downloads, CD rips and uploads.

Three sources, each mounted by compose.yml:

- downloads (IMPORT_DIR -> /import): finished torrents/usenet. Files are
  hard-linked into the library so the download keeps seeding and no space is
  used twice; when a link is impossible (another filesystem or mount) they are
  copied. The download folder itself is never changed.
- rips (RIPS_DIR -> /rips): ripped CDs. Files are moved into the library and
  the emptied rip folder is removed.
- uploads (the `uploads` volume -> /uploads): albums sent from the browser
  (importupload.py). Moved like rips; only offered when sorting is switched on.

A "unit" is a folder with audio (CD1/Disc 2 sub-folders belong to their
parent), just like on the Sort page. Tags are read straight from the files
(the catalogue only covers the library), obvious tag faults are repaired in
memory (truncated or differently padded album tags, a series name in the artist
tag; the files are not rewritten), and the Sort rules decide the target:
<Artist>/<Album>/, Various Artists/<Album>/ for compilations and DJ mixes (or
the series' own folder, "Absolute Music/"), or each artist's Mix folder for a
playlist of singles. When the tags do not decide, the folder name ("Artist -
Album (Year)", scene names), the file names or the parent folder are tried.
The user may also give the target by hand. Nothing in the library is ever
overwritten: a file of the same size already at the target counts as imported,
another version under the same name is kept as "name (2).ext".

Which folders were imported is recorded in the `imports` table.
"""
import difflib
import errno
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import mutagen

from . import sorter
from .config import IMPORT_ROOT, MUSIC_ROOT, RIPS_ROOT, UPLOADS_ROOT, may_sort
from .db import execute_write, fetch_all, write_tx
from .names import DISC_DIR, is_va, norm

log = logging.getLogger("musicweb.importer")

# Files a download client is still writing.
PARTIAL = (".!qb", ".part", ".!ut", ".tmp", ".crdownload")
# Folders never looked into.
SKIP_DIRS = {"incomplete", "@eadir", ".@__thumb", "#recycle", "$recycle.bin", "lost+found"}
# Non-audio files worth bringing along with an album.
KEEP_SIDECARS = {".jpg", ".jpeg", ".png", ".webp", ".cue", ".log"}
# "Artist-Album-2005-GROUP" style release names (spaces already restored).
SCENE = re.compile(r"^(?P<artist>.+?)\s*-\s*(?P<album>.+?)\s*-\s*(?P<year>(?:19|20)\d\d)(?:\s*-\s*(?P<group>[\w.]+))?$")
YEAR_IN_NAME = re.compile(r"(?:^|[-_ (\[.])((?:19|20)\d\d)(?:[-_ )\].]|$)")


@dataclass(frozen=True)
class Source:
    """One place albums are imported from (downloads, rips or uploads) and how its files come in."""
    key: str
    label: str
    root: Path
    mode: str        # "link" (keep the source) or "move"
    host_dir: str    # the folder on the host, for display


def sources() -> dict[str, Source]:
    """Configured sources by key. Downloads and rips count as configured when compose
    passed their host folder and the mount exists; uploads when the library is
    writable (sorting switched on and a writable music folder) and its volume exists."""
    out = {}
    for key, label, root, mode, env in (("downloads", "Downloads", IMPORT_ROOT, "link", "IMPORT_HOST_DIR"),
                                        ("rips", "CD rips", RIPS_ROOT, "move", "RIPS_HOST_DIR")):
        host = os.environ.get(env, "").strip()
        if host and root.is_dir():
            out[key] = Source(key, label, root, mode, host)
    # Uploads from the Import page (importupload.py): no host folder, a volume of its own.
    if may_sort() and UPLOADS_ROOT.is_dir():
        out["uploads"] = Source("uploads", "Uploads", UPLOADS_ROOT, "move", "uploaded in the browser")
    return out


def source(key: str) -> Source | None:
    """The configured source with this key, or None when it is unknown or not configured."""
    return sources().get(key)


# --------------------------------------------------------------------------- scanning

def _is_audio(name: str) -> bool:
    """Whether a file name is a finished audio file: an audio extension and not a
    download client's partial file."""
    low = name.lower()
    return os.path.splitext(low)[1] in sorter.AUDIO and not low.endswith(PARTIAL)


def _walk(root: Path):
    """os.walk over root, skipping hidden and download-client work folders."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in SKIP_DIRS]
        yield dirpath, filenames


class Scanner:
    """Lists the units of each source (cached briefly: a downloads folder can be large)."""

    TTL = 60.0

    def __init__(self):
        """Start with an empty cache: source key -> (time of scan, units)."""
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[dict]]] = {}

    def units(self, src: Source, fresh: bool = False) -> list[dict]:
        """The units of a source (see scan): rescanned when `fresh` is set or the cached
        list is older than TTL seconds. One scan at a time; other callers wait for it."""
        with self._lock:
            at, data = self._cache.get(src.key, (0.0, []))
            if fresh or time.monotonic() - at > self.TTL:
                data = scan(src)
                self._cache[src.key] = (time.monotonic(), data)
            return data

    def invalidate(self, key: str) -> None:
        """Forget the cached list of one source (its folders changed), so the next call rescans."""
        with self._lock:
            self._cache.pop(key, None)


def scan(src: Source) -> list[dict]:
    """Every unit in a source with its file count, size, newest change and link hint."""
    units: dict[str, dict] = {}
    for dirpath, filenames in _walk(src.root):
        audio = [f for f in filenames if _is_audio(f)]
        if not audio:
            continue
        rel_dir = os.path.relpath(dirpath, src.root).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        unit = sorter.unit_of(f"{rel_dir}/{audio[0]}" if rel_dir else audio[0])
        u = units.setdefault(unit, {"folder": unit, "files": 0, "bytes": 0, "mtime": 0.0, "linked": 0, "sizes": []})
        for f in audio:
            try:
                st = os.stat(os.path.join(dirpath, f))
            except OSError:
                continue
            u["files"] += 1
            u["bytes"] += st.st_size
            u["sizes"].append(st.st_size)
            u["mtime"] = max(u["mtime"], st.st_mtime)
            if st.st_nlink > 1:
                u["linked"] += 1
    return sorted(units.values(), key=lambda u: -u["mtime"])


_lib_sizes: tuple[float, set[int]] = (0.0, set())


def library_sizes() -> set[int]:
    """Byte sizes of every library file (cached briefly), to spot downloads that are already in."""
    global _lib_sizes
    if time.monotonic() - _lib_sizes[0] > 120:
        rows = fetch_all("SELECT size_bytes FROM tracks WHERE size_bytes > 0")
        _lib_sizes = (time.monotonic(), {r["size_bytes"] for r in rows})
    return _lib_sizes[1]


_lib_albums: tuple[float, set[tuple[str, str]]] = (0.0, set())


def library_albums() -> set[tuple[str, str]]:
    """(artist, album) keys of every album folder in the library (cached briefly)."""
    global _lib_albums
    if time.monotonic() - _lib_albums[0] > 120:
        rows = fetch_all("SELECT DISTINCT folder_artist, album_dir FROM tracks WHERE album_dir <> 'Mix'")
        _lib_albums = (time.monotonic(), {_album_key_pair(r["folder_artist"], r["album_dir"]) for r in rows})
    return _lib_albums[1]


# Edition words that tell rips of the same album apart, not albums.
EDITION_WORDS = re.compile(r"\b(?:explicit|clean|super|deluxe|remaster(?:ed)?|retail|promo|advance|reissue|re-issue|limited|"
                           r"special|expanded|anniversary|bonus(?:\s+tracks?)?|edition|version)\b", re.I)
# A catalogue number in round brackets inside a release name: "(NRBKLP001)".
CATALOGUE_PAREN = re.compile(r"\s*\((?=[^)]*\d)[A-Za-z0-9._-]+\)")
# Letters that do not decompose: the same artist spelled with or without them.
FOLD = str.maketrans({"ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "å": "a", "Å": "a", "ß": "ss", "đ": "d", "ł": "l", "Ł": "l"})


def _fold(s: str) -> str:
    """Lower-case ASCII-ish form of a name: accents stripped, ø/æ/å folded."""
    s = unicodedata.normalize("NFKD", (s or "").translate(FOLD))
    return "".join(c for c in s if not unicodedata.combining(c))


def _album_key_pair(artist: str, album: str) -> tuple[str, str]:
    """Comparison key of (artist, album) for "is this album in the library": year,
    edition words, catalogue numbers, accents and the artist's VA spelling ignored."""
    album = re.sub(r"\s*[\(\[](?:19|20)\d\d[\)\]]\s*$", "", album or "")
    album = CATALOGUE_PAREN.sub(" ", album)
    album = EDITION_WORDS.sub(" ", album)
    return norm(_fold(sorter.VA if is_va(artist) else artist)), album_key(_fold(album))


def same_album_in_library(unit: str, albums: set[tuple[str, str]]) -> bool:
    """The release folder names an album the library already has under that
    artist (another rip of it, so the file sizes differ). Needs a readable
    "Artist - Album" or scene name; VA names match the Various Artists folder."""
    guess = guess_from_name(unit) if unit else None
    if not guess:
        return False
    artist, album = guess
    key = _album_key_pair(artist, album)
    return bool(key[1]) and len(key[1]) > 3 and key in albums


def in_library(unit: dict, sizes: set[int]) -> bool:
    """Most of the unit's audio files exist in the library byte for byte (same size).

    Catches folders brought in earlier by copying or by other tools, which the
    imports table does not know about.
    """
    found = sum(1 for n in unit["sizes"] if n in sizes)
    return bool(unit["sizes"]) and found >= max(1, (len(unit["sizes"]) + 1) // 2)


def imported(src_key: str) -> dict[str, dict]:
    """What the `imports` table records for a source: folder -> its row (target, files, imported_at)."""
    rows = fetch_all("SELECT folder, target, files, imported_at FROM imports WHERE source = %(s)s", {"s": src_key})
    return {r["folder"]: r for r in rows}


def skipped(src_key: str) -> set[str]:
    """Folders of a source the user chose to skip: hidden from "New", not imported."""
    rows = fetch_all("SELECT folder FROM import_skips WHERE source = %(s)s", {"s": src_key})
    return {r["folder"] for r in rows}


def skip(src: "Source", folders: list[str]) -> int:
    """Mark folders as skipped; returns how many were newly skipped."""
    added = 0
    with write_tx() as conn:
        for folder in folders:
            added += conn.execute(
                "INSERT INTO import_skips (source, folder) VALUES (%(s)s, %(f)s) "
                "ON CONFLICT (source, folder) DO NOTHING", {"s": src.key, "f": folder}).rowcount
    return added


def unskip(src: "Source", folders: list[str]) -> int:
    """Remove folders from the skip list so they show in "New" again."""
    with write_tx() as conn:
        return conn.execute(
            "DELETE FROM import_skips WHERE source = %(s)s AND folder = ANY(%(f)s)",
            {"s": src.key, "f": folders}).rowcount


# --------------------------------------------------------------------------- planning

def _tag(f, *keys) -> str:
    """The first non-empty value among the given tag keys of a mutagen file (the first
    item of a multi-value tag), stripped; "" when none is set or `f` is None."""
    for k in keys:
        try:
            v = f.get(k) if f is not None else None
        except (KeyError, ValueError):
            v = None
        if v:
            v = v[0] if isinstance(v, list) else v
            return str(v).strip()
    return ""


def read_tags(path: Path) -> dict:
    """Artist/album tags of one file in the shape the Sort rules expect."""
    try:
        f = mutagen.File(path, easy=True)
    except Exception:  # broken or unknown file: treat as untagged
        f = None
    artist = _tag(f, "artist", "Author", "WM/AlbumArtist")
    albumartist = _tag(f, "albumartist", "album artist", "WM/AlbumArtist")
    album = _tag(f, "album", "WM/AlbumTitle")
    return {"artist": artist, "albumartist": albumartist, "album": album, "primary_artist": sorter.primary(artist)}


def unit_files(src: Source, unit: str) -> list[str]:
    """Audio files of a unit, relative to the source root (disc sub-folders included)."""
    base = src.root / unit if unit else src.root
    out = []
    if not unit:  # loose files directly in the source folder
        return sorted(f.name for f in base.iterdir() if f.is_file() and _is_audio(f.name))
    for dirpath, filenames in _walk(base):
        rel_dir = os.path.relpath(dirpath, src.root).replace(os.sep, "/")
        for f in filenames:
            rel = f"{rel_dir}/{f}"
            if _is_audio(f) and sorter.unit_of(rel) == unit:
                out.append(rel)
    return sorted(out)


def _readable(name: str) -> str:
    """Release-folder name with scene dots/underscores turned back into spaces."""
    s = name.replace("_", " ")
    if " " not in s and s.count(".") >= 2:
        s = s.replace(".", " ")
    return re.sub(r"\s+", " ", s).strip()


# Format/source tags in release names that are not part of the album title.
RELEASE_TAGS = re.compile(
    r"[\s_-]*[\[(]?\b(?:web|\d?cdr?|cdm|cds|vinyl|vls|(?:web|cd|vinyl|dvd)?flac|mp3|aac|alac|wav|320|256|v0|"
    r"\d+\s?kbps|24bit|16bit|24-\d+|hi-?res|lossless|proper|repack|readnfo|read nfo|retail)\b[\])]?\s*$", re.I)


def _strip_tags(album: str) -> str:
    """Drop trailing format tags ("[FLAC]", "WEB", "320") and turn "[2005]" into "(2005)"."""
    original = album
    album = re.sub(r"\[((?:19|20)\d\d)\]", r"(\1)", album)
    prev = None
    while prev != album:
        prev = album
        album = RELEASE_TAGS.sub("", album).rstrip(" -_")
    return album.strip() or original.strip()


# Catalogue numbers in brackets ("[ITWT 020 CD]", "[SMGLR924D]"): digits but no year.
CATALOGUE = re.compile(r"\s*\[(?![^\]]*\b(?:19|20)\d\d\b)[^\]]*\d[^\]]*\]")
# A leading release year: "2014 - VA - Title".
YEAR_PREFIX = re.compile(r"^\s*((?:19|20)\d\d)\s*[-–.]\s+(?=\S)")


def release_name(unit: str) -> tuple[str, str | None]:
    """A release folder's name without catalogue tags, and the year a leading
    "2014 - " carried: "2014 - VA - Title [ITWT 020 CD] 3CD" -> ("VA - Title 3CD", "2014")."""
    name = _readable(os.path.basename(unit))
    m = YEAR_PREFIX.match(name)
    year = m.group(1) if m else None
    if m:
        name = name[m.end():]
    return re.sub(r"\s+", " ", CATALOGUE.sub(" ", name)).strip(), year


def guess_from_name(unit: str) -> tuple[str, str] | None:
    """(artist, album folder) from an "Artist - Album (Year)", "2014 - VA - Album"
    or scene "Artist-Album-2005-GRP" name."""
    name, year = release_name(unit)
    m = SCENE.match(name)
    if m:
        album = _strip_tags(m.group("album"))
        return m.group("artist").strip(), f"{album} ({m.group('year')})"
    m = re.match(r"^\s*(.+?)\s+[-–]+\s*(.+)$", name)
    if m:
        album = _strip_tags(m.group(2).strip())
        if year and not YEAR_IN_NAME.search(album):
            album = f"{album} ({year})"
        return m.group(1).strip(), album
    return None


# Track file names without tags: "[Album - ]NN - Artist - Title.mp3".
FILE_NAME = re.compile(r"^(?:.+?\s*-\s*)?(?P<nr>\d{1,3})(?:\s*[-.]\s*|\s+)(?P<artist>\S.*?)\s*_?-\s+(?P<title>.+)$")
# Bitrate and language bits in folder names: "[192]", "( Norsk )", "(Norwegian Edition)".
NAME_NOISE = re.compile(r"\[\s*(?:\d{2,3}|v0|v2)\s*(?:kbps)?\s*\]|\(\s*(?:norsk|norwegian|svensk|swedish|dansk|danish)"
                        r"(?:\s+edition)?\s*\)", re.I)


def album_from_folder(unit: str) -> str:
    """Album folder name from a release folder: "Absolute Music 30 [2000][192]  ( Norsk )"
    -> "Absolute Music 30 (2000)"."""
    name, prefix_year = release_name(unit)
    name = NAME_NOISE.sub(" ", name)
    year = YEAR_IN_NAME.search(name) or (prefix_year and re.match(r"(.*)", prefix_year))
    title = re.sub(r"[\[(]\s*(?:19|20)\d\d\s*[\])]", " ", name)
    title = re.sub(r"\s+", " ", _strip_tags(title)).strip(" -_")
    return f"{title} ({year.group(1)})" if year and title else title


def file_name_artist(path: str) -> str | None:
    """Artist part of an untagged track's file name ("[Album - ]NN - Artist - Title"),
    lower-cased; scene names with underscores ("01_some_artist_-_title") count too."""
    stem = Path(path).stem
    if " " not in stem:
        stem = stem.replace("_", " ")
    m = FILE_NAME.match(stem)
    return m.group("artist").strip().lower() if m else None


def file_name_artists(files: list[str]) -> tuple[set[str], int]:
    """(distinct main artists named by the file names, number of names that did not parse)."""
    artists, misses = set(), 0
    for f in files:
        a = file_name_artist(f)
        if a is None:
            misses += 1
        else:
            artists.add(sorter.primary(a).lower() or a)
    return artists, misses


def guess_from_files(unit: str, files: list[str]) -> tuple[str, str] | None:
    """(artist, album folder) for an untagged folder whose file names carry the
    artists: three or more different ones make it a compilation named after the folder."""
    if not unit or not files:
        return None
    artists, misses = file_name_artists(files)
    # A mangled name or two ("Sissel Kyrkjeb_magine") must not sink the folder.
    if misses > len(files) * 0.25:
        return None
    album = album_from_folder(unit)
    if len(artists) >= 3 and album:
        return sorter.VA, album
    if len(artists) == 1 and album:
        return next(iter(artists)).title(), album
    return None


def guess_from_parent(unit: str) -> tuple[str, str] | None:
    """(artist, album folder) for "Artist/(2014) Album" without tags: the parent
    folder names the artist when it looks like one (no digits, not Various
    Artists or a DJ-mix name) and the folder itself is not a disc folder."""
    parent, base = os.path.split(unit)
    if not parent or "/" in parent or not base or DISC_DIR.match(base):
        return None
    artist = _readable(parent)
    if re.search(r"\d", artist) or is_va(artist) or sorter.DJ_MIX.search(artist) or not sorter.usable_artist(artist):
        return None
    album = album_from_folder(unit)
    return (artist, album) if album else None


# --------------------------------------------------------------------------- tag repair

YEAR_SUFFIX = re.compile(r"\s*\((?:19|20)\d\d\)\s*$")


def clean_album_tag(album: str) -> str:
    """An album tag without a cut-off tail (sorter.untruncated) or edition noise such
    as "[320kbps]" and "(Norwegian Edition)"."""
    album = NAME_NOISE.sub(" ", sorter.untruncated(album))
    return re.sub(r"\s+", " ", album).strip(" -_")


def _stem(album: str) -> str:
    """An album title without its trailing parenthetical: "A (Mixed by B)" -> "A"."""
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*$", "", album or "").strip()


def album_key(album: str) -> str:
    """Comparison key of an album title: case, punctuation and number padding ignored
    ("Absolute Music 05" == "absolute music 5")."""
    return norm(re.sub(r"\d+", lambda m: str(int(m.group())), album or ""))


def folder_title(unit: str) -> str:
    """The album title a release folder's name gives, without year or format noise."""
    guess = guess_from_name(unit)
    title = guess[1] if guess else album_from_folder(unit)
    return YEAR_SUFFIX.sub("", title).strip()


def same_release(tag: str, title: str) -> bool:
    """An album tag and a folder title name the same release: equal up to case and
    number padding, or a small typo ("Absolutt Music 25") with the same numbers."""
    a, b = album_key(tag), album_key(title)
    if not a or not b:
        return False
    if a == b:
        return True
    if re.findall(r"\d+", a) != re.findall(r"\d+", b) or min(len(a), len(b)) < 6:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _canonical_album(spellings: list[str], title: str) -> str:
    """One spelling for album tags that differ only in case/padding: the folder's own
    title when it differs from the tags only in number padding ("Absolute Music 05"
    over "Absolute Music 5"), else the most common tag spelling. Other differences
    keep the tag: folder names carry scene noise ("-OST", "-REMASTERED") and typos."""
    best = Counter(spellings).most_common(1)[0][0]
    if title and album_key(best) == album_key(title) and norm(best) != norm(title):
        return title
    return best


def repair_albums(unit: str, tracks: list[dict]) -> None:
    """Make the album tags of one folder agree where they obviously mean one release.

    Truncated tags are cut back, spellings that differ only by padding ("Absolute
    Music 1" / "Absolute Music 01") are unified, and tracks without an album tag
    inherit the one all tagged tracks share when it is most of the folder or the
    folder is named after it. Works in place.
    """
    title = folder_title(unit) if unit else ""
    groups: dict[str, list[str]] = {}
    for t in tracks:
        t["album"] = clean_album_tag(t["album"])
        if album_key(t["album"]):
            groups.setdefault(album_key(t["album"]), []).append(t["album"])
    names = {k: _canonical_album(v, title) for k, v in groups.items()}
    if len(names) > 1 and title:
        # Multi-disc sets tag each disc differently ("… 020 (Mixed by Menno de Jong)",
        # "… 020 (Mixed by Sneijder)"): when every spelling has the folder title's stem
        # before its parenthesis, the folder names the whole release.
        stem = album_key(_stem(title))
        if stem and len(stem) >= 6 and all(album_key(_stem(n)) == stem for n in names.values()):
            names = {k: title for k in names}
    for t in tracks:
        if album_key(t["album"]):
            t["album"] = names[album_key(t["album"])]
    if len(set(names.values())) != 1:
        return
    groups = {album_key(next(iter(names.values()))): [t["album"] for t in tracks if album_key(t["album"])]}
    names = {k: v for k, v in [(album_key(next(iter(names.values()))), next(iter(names.values())))]}
    (key, name), = names.items()
    tagged = len(groups[key])
    if tagged < len(tracks) and (tagged * 2 >= len(tracks) or same_release(name, title)):
        for t in tracks:
            if not album_key(t["album"]):
                t["album"] = name


def repair_artists(tracks: list[dict], files: list[str]) -> None:
    """Drop an artist tag that is really the album or series name ("Absolute Music 46"
    on every track) when the file names show a compilation of three or more artists."""
    artists, misses = file_name_artists(files)
    if len(artists) < 3 or misses > len(files) * 0.25:
        return
    for t in tracks:
        album = album_key(t["album"])
        for field in ("artist", "albumartist"):
            a = album_key(t[field])
            if a and album and len(a) >= 5 and album.startswith(a):
                t[field] = ""
        if not t["artist"]:
            t["primary_artist"] = ""


def _va_folder_album(unit: str) -> str | None:
    """Album folder of a "VA-Title-2005-GRP" release folder whose tracks carry no album tag."""
    guess = guess_from_name(unit) if unit else None
    return guess[1] if guess and is_va(guess[0]) else None


def series_folder(album_dir: str) -> str | None:
    """The library folder that collects a numbered series, by the Sort page's rule
    (sorter.series_home): compilation "Absolute Music 30 (2000)" goes under
    "Absolute Music/" when the library has that folder, however its case is spelled."""
    return sorter.series_home(album_dir, sorter._library_folder)


def source_series(unit: str, album_dir: str) -> str | None:
    """The series a download's own top folder names: "In Trance We Trust/Albums/2014 -
    VA - In Trance We Trust 020 …" collects under "In Trance We Trust/" even before
    the library has that folder, because the album title starts with the folder name."""
    parts = unit.split("/") if unit else []
    if len(parts) < 2:
        return None
    top = _readable(parts[0])
    key = album_key(top)
    if is_va(top) or len(key) < 6 or not album_key(album_dir).startswith(key):
        return None
    if album_key(YEAR_SUFFIX.sub("", album_dir)) == key:
        return None      # the folder *is* the album, not a series
    return sorter._artist_folder_name(top)


def _series_target(unit: str, album_dir: str) -> str | None:
    """Library target of a numbered compilation whose series has its own library folder.

    The tag's own series name is tried first; when that is misspelt ("Absolutt Music
    25") the folder name's title is used instead, if it names the same release.
    A download whose top folder names the series counts too (source_series).
    """
    series = series_folder(album_dir) or source_series(unit, album_dir)
    if series:
        return f"{series}/{album_dir}"
    title = folder_title(unit) if unit else ""
    if not title or not same_release(YEAR_SUFFIX.sub("", album_dir), title):
        return None
    series = series_folder(title)
    if not series:
        return None
    year = YEAR_SUFFIX.search(album_dir)
    return f"{series}/{sorter.clean_name(title + (year.group(0) if year else ''))}"


def _with_year(target: str, unit: str) -> str:
    """Add the release year from the folder name to an album target that has none."""
    artist_dir, _, album_dir = target.partition("/")
    if not album_dir or re.search(r"\((?:19|20)\d\d\)", album_dir):
        return target
    m = YEAR_IN_NAME.search(_readable(os.path.basename(unit)))
    if not m or m.group(1) in album_dir:  # "Club Mix 2020" carries its year already
        return target
    return f"{artist_dir}/{album_dir} ({m.group(1)})"


def _rebase(files: list[str], unit: str, target: str) -> list[tuple[str, str]]:
    """(source rel, library rel) pairs that keep each file's path below the unit (disc folders)."""
    cut = len(unit) + 1 if unit else 0
    return [(f, f"{target}/{f[cut:]}") for f in files]


def plan(src: Source, unit: str, target: str | None = None) -> dict | None:
    """Where a unit would go: a plan item like the Sort page's, with moves (source rel, library rel)."""
    files = unit_files(src, unit)
    if not files:
        return None
    item = _plan(src, unit, files, target)
    if item:
        item["_root"] = src.root
    return item


def _plan(src: Source, unit: str, files: list[str], target: str | None) -> dict | None:
    """The plan item for a unit's audio files, or None when no target can be worked out.

    A hand-given `target` wins (None when it is not a clean Artist/Album). Otherwise
    the files' tags are read and repaired and the Sort rules decide; when those give
    nothing, the folder name, the file names or the parent folder are tried.
    `how` in the item says which it was: "manual", "tags" or "folder name".
    """
    if target:
        target = sorter.clean_target(target)
        if not target:
            return None
        return {"source": unit, "kind": "album", "target": target, "tracks": len(files), "title": unit,
                "artist": target.split("/", 1)[0], "how": "manual",
                "moves": _rebase(files, unit, target)}
    tracks = [{"path": f, **read_tags(src.root / f)} for f in files]
    repair_albums(unit, tracks)
    repair_artists(tracks, files)
    item = sorter.plan_unit(unit, tracks, sorter._artist_folder_name, in_library=False)
    if item:
        item["how"] = "tags"
        item["tags"] = tracks
        if item["kind"] in ("album", "compilation"):
            if item["kind"] == "compilation" and not sorter._majority([t["album"] for t in tracks])[0]:
                # Kept together for its folder name alone: take the title from it too.
                va_album = _va_folder_album(unit)
                if va_album:
                    item["target"], item["title"], item["how"] = (
                        f"{sorter.VA}/{sorter.clean_name(va_album)}", va_album, "folder name")
            # Rebuilt here: sorter's moves assume a non-empty unit, loose files have "".
            item["target"] = _with_year(item["target"], unit)
            va_dir, _, album_dir = item["target"].partition("/")
            if item["kind"] == "compilation" and is_va(va_dir):
                item["target"] = _series_target(unit, album_dir) or item["target"]
            item["moves"] = _rebase(files, unit, item["target"])
        return item
    guess = (guess_from_name(unit) if unit else None) or guess_from_files(unit, files) or guess_from_parent(unit)
    if guess:
        artist, album = guess
        folder = sorter.VA if is_va(artist) else sorter._artist_folder_name(artist)
        if folder == sorter.VA:
            folder = series_folder(sorter.clean_name(album)) or source_series(unit, album) or folder
        target = f"{folder}/{sorter.clean_name(album)}"
        kind = "compilation" if is_va(artist) else "album"
        return {"source": unit, "kind": kind, "target": target,
                "tracks": len(files), "title": album, "artist": folder, "how": "folder name",
                "moves": _rebase(files, unit, target)}
    return None


# --------------------------------------------------------------------------- importing

def _inside(p: Path, root: Path) -> bool:
    """Whether a path, with symlinks and ".." resolved, lies inside `root`."""
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


# Hard links that cannot be made: another filesystem or mount, or not supported/allowed there.
NO_LINK = (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP, errno.EACCES)


def _publish(tmp: Path, dst: Path) -> None:
    """Give a finished temporary file its real name without ever replacing a file
    that appeared at dst meanwhile (os.link fails on an existing name; rename would not)."""
    try:
        os.link(tmp, dst)
    except OSError as e:
        if e.errno not in NO_LINK:
            raise
        if dst.exists():
            raise FileExistsError(errno.EEXIST, "already exists", str(dst)) from None
        os.rename(tmp, dst)


def _copy_new(src: Path, dst: Path) -> None:
    """Copy src to dst through a hidden temporary file, so an interrupted copy
    never leaves a half file in the library (which a re-import would then keep
    next to the real one as "name (2).ext")."""
    tmp = dst.with_name(f".{dst.name}.importing")
    try:
        shutil.copy2(src, tmp)
        _publish(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _transfer(src: Path, dst: Path, mode: str) -> str:
    """Link, copy or move one file to a dst that does not exist; returns what was done."""
    if mode == "move":
        try:
            os.rename(src, dst)
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            _copy_new(src, dst)   # another filesystem: copy, then drop the rip file
            src.unlink()
        return "moved"
    try:
        os.link(src, dst)
        return "linked"
    except OSError as e:
        if e.errno not in NO_LINK:
            raise
    _copy_new(src, dst)
    return "copied"


_can_link: dict[str, bool] = {}


def can_link(src: Source) -> bool | None:
    """Whether files of a link-mode source can be hard-linked into the library.

    Two separate bind mounts never allow a hard link between them (EXDEV), even on
    one disk, so a compose setup with /import and /music mounted apart always
    copies. Probed once with one file and a hidden link name; None when unknown.
    """
    if src.mode != "link":
        return None
    if src.key in _can_link:
        return _can_link[src.key]
    sample = next((Path(d) / f for d, files in _walk(src.root) for f in files if _is_audio(f)), None)
    if sample is None:
        return None
    probe = MUSIC_ROOT / f".import-link-probe-{os.getpid()}"
    try:
        os.link(sample, probe)
        probe.unlink()
        result = True
    except OSError as e:
        if e.errno not in NO_LINK:
            return None   # e.g. a read-only library: nothing can be imported anyway
        result = False
    _can_link[src.key] = result
    return result


def _prune_source(folder: Path, root: Path) -> None:
    """After a move: remove rip folders left with only junk, up to the source root."""
    while folder != root and _inside(folder, root) and folder.is_dir():
        entries = list(folder.iterdir())
        if any(e.is_dir() or _is_audio(e.name) for e in entries):
            return
        if any(e.suffix.lower() not in sorter.JUNK | KEEP_SIDECARS for e in entries):
            return
        for e in entries:
            e.unlink()
        folder.rmdir()
        folder = folder.parent


def _present(d: Path, size: int) -> bool:
    """The same file (same size) is in the library already under d or under one of
    the "name (2).ext" names an earlier import gave another version."""
    if not d.exists():
        return False
    if d.stat().st_size == size:
        return True
    i = 2
    while True:
        alt = d.with_name(f"{d.stem} ({i}){d.suffix}")
        if not alt.exists():
            return False
        if alt.stat().st_size == size:
            return True
        i += 1


def _target_sizes(item: dict) -> tuple[list[int], list[tuple[int, tuple[str, str]]]]:
    """(sizes of the audio files under the target, (size, move) of the files coming in)."""
    target = MUSIC_ROOT / item["target"]
    if not target.is_dir():
        return [], []
    there = [f.stat().st_size for f in target.rglob("*") if f.is_file() and _is_audio(f.name)]
    root = item.get("_root")
    coming = []
    for move in item["moves"] if root else []:
        try:
            coming.append(((root / move[0]).stat().st_size, move))
        except OSError:
            pass
    return there, coming


# Tags rewritten or a cover embedded change a file by this much at most.
SAME_AUDIO_SLACK = 2 * 1024 * 1024


def same_songs_there(item: dict) -> tuple[int, list[tuple[str, str]]] | None:
    """The target folder holds this release already, with the tags rewritten or a
    cover embedded: every file there is within SAME_AUDIO_SLACK of one coming in
    (a copy brought in by another tool). Returns (matched, extra moves), where the
    extras are the few incoming files nothing there answers to (a deluxe edition's
    bonus tracks); None when the folder holds something else."""
    there, coming = _target_sizes(item)
    if not there or not coming or len(coming) < len(there):
        return None
    ts = sorted(there)
    cs = sorted(coming, key=lambda c: c[0])
    i = j = 0
    matched = 0
    extra: list[tuple[str, str]] = []
    while i < len(ts) and j < len(cs):
        if abs(ts[i] - cs[j][0]) <= SAME_AUDIO_SLACK:
            matched += 1
            i += 1
            j += 1
        elif cs[j][0] < ts[i]:
            extra.append(cs[j][1])
            j += 1
        else:
            return None   # a file there that nothing coming in matches: another release
    extra += [c[1] for c in cs[j:]]
    if matched != len(ts) or len(extra) > max(2, len(cs) // 4):
        return None
    return matched, extra


def other_edition(item: dict) -> str | None:
    """The library already holds a different release under this target: audio files
    there, none the same size as any file coming in (a CD rip next to a WEB
    release would end up mixed in one folder). Returns a message, else None."""
    there, coming = _target_sizes(item)
    if there and coming and not {size for size, _move in coming} & set(there):
        return (f"The library already has another edition under {item['target']} "
                f"({len(there)} files). Give a different target to keep both.")
    return None


def record(src: Source, item: dict, done: int) -> None:
    """Note the folder as imported (the Import page lists it under "Imported")."""
    execute_write(
        """INSERT INTO imports (source, folder, target, files) VALUES (%(s)s, %(f)s, %(t)s, %(n)s)
           ON CONFLICT (source, folder) DO UPDATE SET target = EXCLUDED.target, files = EXCLUDED.files,
                                                      imported_at = now()""",
        {"s": src.key, "f": item["source"], "t": item["target"], "n": done})


def _place(s: Path, d: Path, mode: str, counts: dict) -> None:
    """Bring one audio file in, counting what was done; never overwrites."""
    if _present(d, s.stat().st_size):
        counts["already"] += 1        # the same file is in the library already
        return
    if d.exists():
        d = sorter._free_name(d)      # another version under the same name: keep both
        counts["renamed"] += 1
    d.parent.mkdir(parents=True, exist_ok=True)
    counts[_transfer(s, d, mode)] += 1


def _sidecars(src: Source, item: dict) -> None:
    """Cover art, cue sheets and rip logs travel with an album: only those of the
    unit itself and its disc folders, not of other units nested below it."""
    unit = item["source"]
    unit_dir, target_dir = src.root / unit, MUSIC_ROOT / item["target"]
    if not (unit_dir.is_dir() and target_dir.is_dir()):
        return
    for f in unit_dir.rglob("*"):
        rel = f.relative_to(src.root).as_posix()
        if not f.is_file() or f.suffix.lower() not in KEEP_SIDECARS or sorter.unit_of(rel) != unit:
            continue
        dst = target_dir / f.relative_to(unit_dir)
        if dst.exists() or not _inside(dst.parent, MUSIC_ROOT):
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            _transfer(f, dst, src.mode)
        except OSError as e:
            log.warning("sidecar %s not imported: %s", f, e)


def _why(e: OSError) -> str:
    """A readable reason for a failed file operation, for the per-file error list."""
    return e.strerror or str(e) or type(e).__name__


def run(src: Source, item: dict) -> dict:
    """Carry out one plan item. Never overwrites anything in the library."""
    counts = {"linked": 0, "copied": 0, "moved": 0, "already": 0, "renamed": 0}
    errors = []
    for src_rel, dst_rel in item["moves"]:
        s, d = src.root / src_rel, MUSIC_ROOT / dst_rel
        if not (_inside(s, src.root) and _inside(d.parent, MUSIC_ROOT)) or not s.is_file():
            errors.append(f"{src_rel}: not found")
            continue
        try:
            _place(s, d, src.mode, counts)
        except OSError as e:
            errors.append(f"{src_rel}: {_why(e)}")
    if item["kind"] != "singles" and item["source"]:
        _sidecars(src, item)
    if src.mode == "move" and item["source"]:
        unit_dir = src.root / item["source"]
        for d in sorted((p for p in [unit_dir, *unit_dir.rglob("*")] if p.is_dir()),
                        key=lambda p: len(p.parts), reverse=True):
            try:
                _prune_source(d, src.root)
            except OSError as e:
                log.warning("rip folder %s not cleaned up: %s", d, e)
    done = counts["linked"] + counts["copied"] + counts["moved"] + counts["already"]
    if done:
        # Recorded also when some files failed: those that came in are in the
        # library, and "Again" picks up the rest (present files count as "already").
        record(src, item, done)
    log.info("imported %s:%s -> %s %s (%d errors)", src.key, item["source"], item["target"], counts, len(errors))
    return counts | {"errors": errors[:20], "failed_files": len(errors), "target": item["target"]}


def leftovers(src: Source, unit: str) -> dict:
    """Files of a unit that an import will not bring in, for the preview: names of
    files that are neither audio, cover/cue/log nor known junk (an odd extension
    such as "Sommerfl_p3" or ".mp3_" hides a track), and how many are still being
    downloaded."""
    base = src.root / unit if unit else src.root
    skipped, partial = [], 0
    walk = [(str(base), [f.name for f in base.iterdir() if f.is_file()])] if not unit else _walk(base)
    for dirpath, filenames in walk:
        rel_dir = os.path.relpath(dirpath, src.root).replace(os.sep, "/")
        for f in filenames:
            rel = f if rel_dir == "." else f"{rel_dir}/{f}"
            if sorter.unit_of(rel) != unit or _is_audio(f):
                continue
            low = f.lower()
            if low.endswith(PARTIAL):
                partial += 1
            elif os.path.splitext(low)[1] not in KEEP_SIDECARS | sorter.JUNK:
                skipped.append(rel[len(unit) + 1:] if unit else rel)
    return {"skipped": sorted(skipped)[:10], "skipped_count": len(skipped), "partial": partial}
