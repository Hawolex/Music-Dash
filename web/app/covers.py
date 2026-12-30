"""Cover art: folder image, else embedded art, else a generated placeholder.

Lookup order for an album folder (`dir`):
  1. cover.jpg / folder.jpg (also .jpeg / .png / front.jpg), case-insensitive,
     else a front sleeve scan under its own name (localcover.py); for a disc
     folder ("CD1") without one, the same in the album folder above it
  2. art embedded in the first audio files of the folder (via mutagen)
  3. a deterministic SVG placeholder (a record with a coloured label)

For a single track (`track`):
  1. the folder image as above (not for loose "Mix" singles)
  2. art embedded in the file itself
  3. art stored in the cache by albumart.py: the song's own release, then its
     album tag, then the artist's picture
  4. art embedded in other files of the folder (not for "Mix" singles, which
     never borrow the art of another song in the same Mix folder)
  5. the placeholder

For an artist (`artist`): the stored artist picture, else the cover of their
newest album (by year tag), then of their singles.

Music apps (the Subsonic API, /rest/getCoverArt) ask per song and per album.
A song gets the single-track cover above. An album gets the folder cover, else
the first of its songs that has a cover of its own (so a "Mix" folder of
singles, or an album whose art only the cache holds, still gets a picture).
Apps cannot draw the SVG placeholder, so they get the same record as a JPEG.

Results are resized with Pillow and cached on disk, keyed by source + mtime,
so list views never ship multi-megabyte embedded JPEGs.
"""
import colorsys
import functools
import hashlib
import html
import io
import os
import re
from pathlib import Path

import mutagen
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from PIL import Image, ImageDraw

from . import albumart, coverfetch, localcover
from .config import CACHE_DIR, MUSIC_ROOT
from .db import fetch_all, fetch_one
from .names import DISC_DIR   # a disc folder's art lives one level up
from .paths import safe_path
from .sqlparts import YEAR

router = APIRouter()

FOLDER_IMAGES = ("cover.jpg", "folder.jpg", "cover.jpeg", "folder.jpeg",
                 "cover.png", "folder.png", "front.jpg", "front.png")
AUDIO_EXT = (".mp3", ".flac", ".m4a")
SIZES = (64, 160, 320, 640)
# A real cover: the browser shows the one it has at once and asks again in the
# background after 5 minutes (stale-while-revalidate), so pages full of covers
# do not wait for one check per picture. A cover changed with "Find cover" or an
# upload shows at once anyway: the page then asks with a new URL (coverUrl's `c`).
CACHE_HEADERS = {"Cache-Control": "private, max-age=300, stale-while-revalidate=604800"}


# --------------------------------------------------------------------------- sources

def folder_image(folder: Path) -> Path | None:
    """The picture file that is this folder's cover: the first of FOLDER_IMAGES present
    (case-insensitive), else a front-only sleeve scan. None when there is none or the
    folder cannot be read."""
    try:
        # scandir knows each entry's type from the directory listing: no stat per file.
        with os.scandir(folder) as entries:
            names = {e.name.lower(): folder / e.name for e in entries if e.is_file()}
    except OSError:
        return None
    for name in FOLDER_IMAGES:
        if name in names:
            return names[name]
    # A sleeve scan under its own name ("Absolute Music 33 Front.JPG"). Combined
    # back+front scans are left out: they need cropping (localcover.use_front_scan).
    scan = localcover.front_scan(folder)
    return scan if scan and not localcover.is_combined(scan) else None


def embedded_art(path: Path) -> bytes | None:
    """Return the front (or first) picture embedded in an audio file."""
    try:
        f = mutagen.File(path)
    except Exception:
        return None
    if f is None:
        return None
    # FLAC: f.pictures; picture type 3 is the front cover.
    pictures = getattr(f, "pictures", None)
    if pictures:
        front = [p for p in pictures if p.type == 3]
        return (front or pictures)[0].data
    tags = f.tags
    if tags is None:
        return None
    # MP4/M4A: 'covr' atom.
    if hasattr(tags, "get") and tags.get("covr"):
        return bytes(tags["covr"][0])
    # MP3/ID3: APIC frames.
    if hasattr(tags, "getall"):
        apics = tags.getall("APIC")
        if apics:
            front = [a for a in apics if a.type == 3]
            return (front or apics)[0].data
    return None


def folder_audio(folder: Path, limit: int = 3) -> list[Path]:
    """The first `limit` audio files of a folder by name (the ones checked for embedded
    art); [] when the folder cannot be read."""
    try:
        files = sorted(p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXT)
    except OSError:
        return []
    return files[:limit]


# --------------------------------------------------------------------------- rendering

def resize_jpeg(data: bytes, size: int) -> bytes | None:
    """Any picture as a JPEG that fits in size x size (aspect kept, never enlarged);
    None when the bytes are not a picture Pillow can read."""
    try:
        img = Image.open(io.BytesIO(data))
        img = img.convert("RGB")
        img.thumbnail((size, size), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=84, optimize=True, progressive=True)
        return out.getvalue()
    except Exception:
        return None


def placeholder_svg(label: str) -> bytes:
    """A vinyl record with a label coloured by a hash of the name."""
    digest = hashlib.sha1(label.encode()).digest()
    hue = digest[0] * 360 // 256
    hue2 = (hue + 24 + digest[1] % 40) % 360
    words = [w for w in label.replace("_", " ").split() if w[:1].isalnum()]
    initials = html.escape("".join(w[0] for w in words[:2]).upper() or "?")
    grooves = "".join(
        f'<circle cx="160" cy="160" r="{r}" fill="none" stroke="#fff" stroke-opacity="{0.035 + (r % 3) * 0.012:.3f}"/>'
        for r in range(66, 150, 5)
    )
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 320">
<defs>
 <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
  <stop offset="0" stop-color="hsl({hue} 22% 30%)"/><stop offset="1" stop-color="hsl({hue2} 26% 16%)"/>
 </linearGradient>
 <radialGradient id="sheen" cx="0.3" cy="0.25" r="0.9">
  <stop offset="0" stop-color="#fff" stop-opacity="0.10"/><stop offset="0.6" stop-color="#fff" stop-opacity="0"/>
 </radialGradient>
</defs>
<rect width="320" height="320" fill="url(#bg)"/>
<circle cx="160" cy="160" r="150" fill="hsl({hue} 12% 9%)"/>
{grooves}
<circle cx="160" cy="160" r="150" fill="url(#sheen)"/>
<circle cx="160" cy="160" r="58" fill="hsl({hue} 48% 58%)"/>
<circle cx="160" cy="160" r="5" fill="hsl({hue} 12% 9%)"/>
<text x="160" y="146" text-anchor="middle" font-family="Archivo, 'Arial Narrow', Arial, sans-serif"
 font-weight="800" font-size="26" letter-spacing="1" fill="hsl({hue} 40% 14%)">{initials}</text>
</svg>"""
    return svg.encode()


def _hsl(hue: int, sat: int, light: int) -> tuple[int, int, int]:
    """An RGB colour from CSS-style hsl(hue, sat%, light%)."""
    r, g, b = colorsys.hls_to_rgb(hue / 360, light / 100, sat / 100)
    return round(r * 255), round(g * 255), round(b * 255)


@functools.lru_cache(maxsize=512)
def placeholder_jpeg(label: str, size: int) -> bytes:
    """The placeholder record of placeholder_svg as a JPEG, for music apps that
    cannot draw SVG. Same colours from the same hash; no initials (Pillow has no
    font to match the site's)."""
    digest = hashlib.sha1(label.encode()).digest()
    hue = digest[0] * 360 // 256
    big = 640   # drawn large and scaled down, for smooth edges
    img = Image.new("RGB", (big, big), _hsl(hue, 22, 24))
    draw = ImageDraw.Draw(img)
    c = big // 2
    def disc(radius: int, colour) -> None:
        """A filled circle around the centre."""
        draw.ellipse((c - radius, c - radius, c + radius, c + radius), fill=colour)
    disc(300, _hsl(hue, 12, 9))
    for r in range(132, 300, 10):   # grooves
        draw.ellipse((c - r, c - r, c + r, c + r), outline=_hsl(hue, 10, 13), width=2)
    disc(116, _hsl(hue, 48, 58))
    disc(10, _hsl(hue, 12, 9))
    img = img.resize((size, size), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=84, optimize=True)
    return out.getvalue()


# --------------------------------------------------------------------------- cache

def _cache_file(key: str, size: int) -> Path:
    """Where the resized picture for a source key and size is cached."""
    digest = hashlib.sha1(key.encode()).hexdigest()
    return CACHE_DIR / "covers" / digest[:2] / f"{digest}_{size}.jpg"


def cached(key: str, size: int, produce) -> bytes | None:
    """The resized JPEG for a source, from the disk cache or made now.

    `key` names the source and its mtime, so a changed file gets a new entry.
    `produce()` returns the raw picture bytes and is only called on a miss; when
    it returns nothing, a ".none" marker remembers that, so the source is not
    opened again. Returns None when there is no art or it is not a readable
    picture. Cache write errors are ignored.
    """
    target = _cache_file(key, size)
    if target.exists():
        return target.read_bytes()
    missing = target.with_suffix(".none")  # remembers "this source has no art"
    if missing.exists():
        return None
    raw = produce()
    if not raw:
        try:
            missing.parent.mkdir(parents=True, exist_ok=True)
            missing.touch()
        except OSError:
            pass
        return None
    data = resize_jpeg(raw, size)
    if data:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        except OSError:
            pass  # cache is best-effort
    return data


def folder_cover(folder: Path, size: int) -> bytes | None:
    """Cover for an album folder: its folder image (for a disc folder also the one in
    the album folder above), else the art embedded in its first audio files. None when
    neither gives a picture."""
    image = folder_image(folder)
    if not image and DISC_DIR.match(folder.name):
        image = folder_image(folder.parent)
    if image:
        key = f"img:{image}:{image.stat().st_mtime_ns}"
        data = cached(key, size, image.read_bytes)
        if data:
            return data
    for audio in folder_audio(folder):
        key = f"emb:{audio}:{audio.stat().st_mtime_ns}"
        data = cached(key, size, lambda a=audio: embedded_art(a))
        if data:
            return data
    return None


def folder_cover_image(folder: Path, size: int) -> bytes | None:
    """Only the folder image (own folder, or the album folder above a disc folder)."""
    image = folder_image(folder)
    if not image and DISC_DIR.match(folder.name):
        image = folder_image(folder.parent)
    if not image:
        return None
    return cached(f"img:{image}:{image.stat().st_mtime_ns}", size, image.read_bytes)


def album_art(track: str, size: int) -> bytes | None:
    """Art stored in the cache for a track (albumart.py; split compilations, "Find covers"):
    the song's own release, then its album tag, then the artist's picture."""
    row = fetch_one("SELECT album, albumartist, primary_artist, artist, title FROM tracks WHERE path = %(p)s",
                    {"p": track})
    if not row:
        return None
    # The song's own release first: a split single should not wear the compilation's sleeve.
    image = (albumart.find_track(row["primary_artist"] or row["artist"], row["title"])
             or albumart.find(row["album"], row["albumartist"], row["primary_artist"])
             or albumart.find_artist(track.split("/", 1)[0]))  # last resort: the artist's picture
    if not image:
        return None
    return cached(f"art:{image}:{image.stat().st_mtime_ns}", size, image.read_bytes)


def track_cover(track: str, path: Path, size: int) -> bytes | None:
    """Cover for one library file (`track` relative, `path` resolved), as /api/cover?track= shows it."""
    loose = path.parent.name == "Mix"
    data = None
    # A folder image (e.g. saved by "Find cover") beats art embedded in the file.
    if not loose:
        data = folder_cover_image(path.parent, size)
    if not data:
        data = cached(f"emb:{path}:{path.stat().st_mtime_ns}", size, lambda: embedded_art(path))
    if not data:
        data = album_art(track, size)
    # A Mix folder holds unrelated songs: never borrow another song's art there.
    if not data and not loose:
        data = folder_cover(path.parent, size)
    return data


# How many of an album's songs album_cover looks at before giving up.
ALBUM_SONGS_CHECKED = 8


def album_cover(dir: str, size: int) -> bytes | None:
    """Cover for an album folder as music apps ask for it (Subsonic album id).

    The folder cover first (folder image, else art embedded in its first files).
    Without one, the first of the folder's songs that has a cover of its own:
    art embedded in the song, else what the albumart cache holds for it. That is
    how a "Mix" folder of singles, or an album whose cover was only found by
    "Find covers", still gets a picture. None when nothing has one.
    """
    folder = safe_path(dir, want_dir=True)
    data = folder_cover(folder, size)
    if data:
        return data
    artist, _, album_dir = dir.partition("/")
    rows = fetch_all("SELECT path FROM tracks WHERE folder_artist = %(a)s AND album_dir = %(d)s "
                     "ORDER BY path LIMIT %(n)s", {"a": artist, "d": album_dir, "n": ALBUM_SONGS_CHECKED})
    for row in rows:
        try:
            path = safe_path(row["path"])
            data = (cached(f"emb:{path}:{path.stat().st_mtime_ns}", size, lambda p=path: embedded_art(p))
                    or album_art(row["path"], size))
        except (OSError, HTTPException):
            continue   # a file that is gone since the last index
        if data:
            return data
    return None


# --------------------------------------------------------------------------- route

@functools.lru_cache(maxsize=4096)
def _real_picture(path: str, mtime_ns: int) -> bool:
    """Whether a stored artist picture is a real one, not a grey stand-in (checked
    once per file version: the artist grid asks for many at a time)."""
    return not coverfetch.is_placeholder(Path(path).read_bytes())


def artist_cover(folder: Path, size: int, max_folders: int = 6) -> bytes | None:
    """The artist's picture (artist page "Find cover"), else the art of their newest
    album folder (highest year tag; folders without one after those with one), then
    of their singles. A stored picture that is only a grey stand-in is ignored."""
    picture = albumart.find_artist(folder.name)
    if picture and _real_picture(str(picture), picture.stat().st_mtime_ns):
        return cached(f"art:{picture}:{picture.stat().st_mtime_ns}", size, picture.read_bytes)
    years = {r["album_dir"]: r["year"] for r in fetch_all(
        f"SELECT album_dir, max({YEAR}) AS year FROM tracks t WHERE folder_artist = %(a)s GROUP BY album_dir",
        {"a": folder.name})}
    try:
        subdirs = sorted((p for p in folder.iterdir() if p.is_dir()),
                         key=lambda p: (p.name == "Mix", -(years.get(p.name) or 0), p.name.lower()))
    except OSError:
        return None
    for sub in subdirs[:max_folders]:
        data = folder_cover(sub, size)
        if data:
            return data
        if sub.name == "Mix":  # singles: art stored for their album tags
            for audio in folder_audio(sub):
                data = album_art(audio.relative_to(MUSIC_ROOT).as_posix(), size)
                if data:
                    return data
    return None


def cover_response(request: Request, *, dir: str | None = None, track: str | None = None,
                   artist: str | None = None, album: str | None = None, size: int = 320,
                   raster: bool = False) -> Response:
    """The cover for an album folder (`dir`), a single file (`track`) or an artist
    folder (`artist`), as a JPEG (with ETag) or a placeholder. Shared by
    /api/cover and the Subsonic /rest/getCoverArt endpoint.

    `album` is an album folder as music apps see it (album_cover: falls back to
    its songs' own covers). `raster` makes the placeholder a JPEG instead of SVG,
    for apps that cannot draw SVG."""
    size = min(SIZES, key=lambda s: abs(s - size))
    data, label = None, dir or album or track or artist or "?"

    if artist:
        folder = safe_path(artist, want_dir=True)
        data = artist_cover(folder, size)
        label = folder.name
    elif track:
        path = safe_path(track)
        data = track_cover(track, path, size)
        label = path.parent.parent.name if path.parent.name == "Mix" else path.parent.name
    elif dir:
        folder = safe_path(dir, want_dir=True)
        data = folder_cover(folder, size)
        label = folder.name if folder.name != "Mix" else folder.parent.name
    elif album:
        data = album_cover(album, size)
        name = album.rsplit("/", 1)[-1]
        label = name if name != "Mix" else album.split("/", 1)[0]

    if data:
        etag = '"' + hashlib.sha1(data).hexdigest()[:20] + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={**CACHE_HEADERS, "ETag": etag})
        return Response(data, media_type="image/jpeg", headers={**CACHE_HEADERS, "ETag": etag})
    # A real cover may be added later ("Find cover", a picture fetched in the
    # background): shown from the browser's copy, but asked again after a minute.
    headers = {"Cache-Control": "private, max-age=60, stale-while-revalidate=604800", "X-Cover-Placeholder": "1"}
    if raster:
        return Response(placeholder_jpeg(label, size), media_type="image/jpeg", headers=headers)
    return Response(placeholder_svg(label), media_type="image/svg+xml", headers=headers)


@router.get("/api/cover")
def cover(
    request: Request,
    dir: str | None = None,
    track: str | None = None,
    artist: str | None = None,
    size: int = Query(320),
):
    """Cover for an album folder (`dir`), a single file (`track`) or an artist folder (`artist`)."""
    return cover_response(request, dir=dir, track=track, artist=artist, size=size)
