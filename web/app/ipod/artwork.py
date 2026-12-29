"""Give iPod tracks cover art: new ArtworkDB images, .ithmb appends, mhit links.

One image per album, shared by its tracks (sparse artwork, as iTunes does it:
the iTunesDB on the test iPod links all episodes of a podcast to one image).
A track without an album gets its own image. Identical covers fetched in one
run are also shared (libgpod ipod_artwork_mark_new_doubles() keys on album name
+ image data the same way).

.ithmb files are append-only here: new thumbnails go after the current end of
F<format>_<n>.ithmb, starting at n = 1 and moving to the next file once one has
reached 256,000,000 bytes (libgpod ithumb-writer.c ITHUMB_MAX_SIZE and
ithumb_writer_update()). Images no track links to any more are dropped from the
ArtworkDB, but their bytes stay in the .ithmb files (never rewritten).
Tracks whose link points at an image the ArtworkDB lacks (iTunes art whose
ArtworkDB is gone, as on the test iPod) are reset to "no art" first, and new
image ids start above every link in the iTunesDB, so no stale link can pick
up a new, unrelated image.

The caller supplies the cover bytes (source_for); this module does no I/O.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable

from . import thumbs
from .artworkdb import ArtworkDB, Image, Thumb
from .itunesdb import ALBUM, ALBUMARTIST, ARTIST, MEDIA_PODCAST, ITunesDB, Track

ITHMB_MAX = 256_000_000
ITHMB_NAME = re.compile(r"^F(\d{1,5})_(\d{1,4})\.ithmb$", re.I)


def _norm(text: str) -> str:
    """Text reduced to its lower-cased letters and digits, so names compare
    the same whatever their case, spacing and punctuation."""
    return re.sub(r"[\W_]", "", (text or "").lower())


def album_key(t: Track) -> tuple | None:
    """Tracks with the same key share one image; None = the track gets its own."""
    album = _norm(t.text(ALBUM))
    if not album:
        return None
    kind = "pod" if t.mediatype & MEDIA_PODCAST else "music"
    return kind, album, _norm(t.text(ALBUMARTIST) or t.text(ARTIST))


# --------------------------------------------------------------------------- ithmb files

@dataclass
class Append:
    """Bytes to add at the end of one .ithmb file (offset = its size before)."""
    file: str
    offset: int
    data: bytearray = field(default_factory=bytearray)


class IthmbFiles:
    """Tracks .ithmb sizes and collects the appends of one run."""

    def __init__(self, sizes: dict[str, int]):
        """`sizes`: file name -> current size in bytes of each .ithmb file on the
        iPod (names are compared without regard to case)."""
        self.sizes = {name.lower(): int(size) for name, size in sizes.items()}
        self.appends: dict[str, Append] = {}

    def place(self, format_id: int, data: bytes) -> tuple[str, int]:
        """Reserve room for one thumbnail; returns (file name, offset)."""
        index = 1
        while self.sizes.get(f"f{format_id}_{index}.ithmb", 0) >= ITHMB_MAX:
            index += 1
        name = f"F{format_id}_{index}.ithmb"
        offset = self.sizes.get(name.lower(), 0)
        app = self.appends.get(name.lower())
        if app is None:
            app = self.appends[name.lower()] = Append(name, offset)
        app.data += data
        self.sizes[name.lower()] = offset + len(data)
        return name, offset


# --------------------------------------------------------------------------- planning

@dataclass
class Result:
    """What one add_artwork() run did (counts), and the .ithmb appends it produced."""
    images: int = 0           # new mhii written
    linked: int = 0           # tracks that got art in this run
    relinked: int = 0         # tracks re-attached to an image that already named them
    no_cover: int = 0         # tracks for which no cover exists
    remaining: int = 0        # tracks left for the next run (per-run image limit)
    pruned: int = 0           # images no track used any more
    stale: int = 0            # tracks whose link pointed at a missing image (reset to "no art")
    appends: list[Append] = field(default_factory=list)


def has_art(t: Track, images: dict[int, Image]) -> bool:
    """True when the track links to an image that is in `images` (image_id -> Image of the ArtworkDB)."""
    return t.mhii_link in images


def lacking(db: ITunesDB, art: ArtworkDB, only: set[int] | None = None) -> list[Track]:
    """Tracks (optionally limited to ids in `only`) whose art is missing in this ArtworkDB."""
    images = art.by_id()
    return [t for t in db.tracks if (only is None or t.id in only) and not has_art(t, images)]


def _relink(db: ITunesDB, art: ArtworkDB) -> int:
    """Re-attach tracks named by an mhii's song_id (ArtworkDB written, iTunesDB write lost)."""
    images = art.by_id()
    by_song = {img.song_id: img for img in art.images}
    n = 0
    for t in db.tracks:
        img = by_song.get(t.dbid)
        if not has_art(t, images) and img is not None:
            t.set_artwork(img.image_id, max(0, img.source_size - 1))
            n += 1
    return n


def _clear_stale(db: ITunesDB, images: dict[int, Image]) -> int:
    """Tracks that claim art the ArtworkDB does not have (e.g. iTunes art whose
    ArtworkDB is gone) are marked "no art", so a new image cannot be shown for them by accident."""
    n = 0
    for t in db.tracks:
        if t.mhii_link and t.mhii_link not in images:
            t.clear_artwork()
            n += 1
    return n


def _new_image(art: ArtworkDB, files: IthmbFiles, track: Track, source: bytes, now: int, floor: int) -> Image:
    """Add the ArtworkDB image for one cover: an mhii naming `track`, with one
    thumbnail per format placed in the .ithmb appends. Its id is at least
    `floor`. Raises when the picture cannot be decoded. The track itself is
    not linked here."""
    img = Image(image_id=max(art.next_image_id(), floor), song_id=track.dbid,
                # libgpod itdb_track.c: the mhii holds the track's artwork_size + artwork_count.
                source_size=len(source) + 1, created=now)
    for fmt, packed in thumbs.pack_all(source):
        name, offset = files.place(fmt.format_id, packed.data)
        img.thumbs.append(Thumb(fmt.format_id, f":{name}", offset, len(packed.data),
                                packed.width, packed.height, packed.hpad, packed.vpad))
        art.ensure_format(fmt.format_id, fmt.size)
    art.images.append(img)
    return img


def add_artwork(db: ITunesDB, art: ArtworkDB, ithmb_sizes: dict[str, int], wanted: Iterable[Track],
                source_for: Callable[[Track], bytes | None], max_new: int = 40) -> Result:
    """Link `wanted` tracks lacking art to existing or new images (db and art change in place)."""
    res = Result()
    # New ids stay above every link in the iTunesDB, also stale ones: if the
    # iTunesDB write of this run is lost, old links still cannot hit new images.
    floor = max([t.mhii_link for t in db.tracks] + [0]) + 1
    res.relinked = _relink(db, art)
    files = IthmbFiles(ithmb_sizes)
    images = art.by_id()
    res.stale = _clear_stale(db, images)
    by_album = {}
    for t in db.tracks:
        key = album_key(t)
        if key and has_art(t, images):
            by_album.setdefault(key, t.mhii_link)
    by_content: dict[str, int] = {}
    no_source: set = set()
    now = db.mac_now()

    for t in wanted:
        if has_art(t, images):
            continue
        key = album_key(t)
        if key in by_album:
            t.set_artwork(by_album[key], max(0, images[by_album[key]].source_size - 1))
            res.linked += 1
            continue
        if key is not None and key in no_source:
            res.no_cover += 1
            continue
        if res.images >= max_new:
            res.remaining += 1
            continue
        source = source_for(t)
        if not source:
            res.no_cover += 1
            if key is not None:
                no_source.add(key)
            continue
        digest = hashlib.sha1(((key[1] if key else "") + "\0").encode() + source).hexdigest()
        if digest in by_content:
            img = images[by_content[digest]]
        else:
            try:
                img = _new_image(art, files, t, source, now, floor)
            except Exception:   # undecodable picture: treat as no cover
                res.no_cover += 1
                if key is not None:
                    no_source.add(key)
                continue
            images[img.image_id] = img
            by_content[digest] = img.image_id
            res.images += 1
        t.set_artwork(img.image_id, len(source))
        if key is not None:
            by_album[key] = img.image_id
        res.linked += 1

    used = {t.mhii_link for t in db.tracks}
    before = len(art.images)
    art.images = [img for img in art.images if img.image_id in used]
    res.pruned = before - len(art.images)
    res.appends = list(files.appends.values())
    return res
