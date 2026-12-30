"""Read, change and write an iPod iTunesDB (classic iPods / nano up to 4G).

Only what Music Dash needs is modelled: tracks (mhsd 1), playlists (mhsd 2, and
mhsd 3 where the podcast playlist is grouped by show) and the album list (mhsd 4).
Every other dataset, and every field this module does not touch, is kept byte for
byte, so a round trip of an unchanged database gives back the same bytes.

Record layouts follow libgpod src/itdb_itunesdb.c (LGPL-2.1+; layouts only, no
code copied) and what iTunes itself writes.
"""
from __future__ import annotations

import os
import random
import struct
import time
import unicodedata
from dataclasses import dataclass, field

MAC_EPOCH = 2082844800  # seconds from 1904-01-01 to 1970-01-01

# mhod types used here
TITLE, PATH, ALBUM, ARTIST, GENRE, FILETYPE = 1, 2, 3, 4, 5, 6
DESCRIPTION, PODCAST_URL, PODCAST_RSS, ALBUMARTIST = 14, 15, 16, 22
PLAYLIST_POS, INDEX, JUMPTABLE, PLAYLIST_PREFS = 100, 52, 53, 100
ALBUM_ALBUM, ALBUM_ARTIST = 200, 201
STRING_MHODS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 13, 14, 18, 19, 20, 21, 22, 23, 24,
                27, 28, 29, 30, 31, 200, 201, 202, 203, 204, 300}

MEDIA_AUDIO, MEDIA_PODCAST = 0x01, 0x04
SORT_TITLE, SORT_ALBUM, SORT_ARTIST, SORT_GENRE, SORT_COMPOSER = 0x03, 0x04, 0x05, 0x07, 0x12


def u32(b, o):
    """Little-endian unsigned 32-bit integer at offset o of b."""
    return struct.unpack_from("<I", b, o)[0]


def put32(b, o, v):
    """Write v (cut to 32 bits) little-endian at offset o of the bytearray b."""
    struct.pack_into("<I", b, o, v & 0xFFFFFFFF)


# --------------------------------------------------------------------------- mhod

def mhod_string(kind: int, text: str) -> bytes:
    """A UTF-16 string mhod, as iTunes writes them."""
    data = text.encode("utf-16-le")
    return (b"mhod" + struct.pack("<IIIII", 24, 40 + len(data), kind, 0, 0)
            + struct.pack("<IIII", 1, len(data), 1, 0) + data)


def mhod_url(kind: int, text: str) -> bytes:
    """Podcast URL / RSS mhods (15, 16) hold plain UTF-8 without the string header."""
    data = text.encode("utf-8")
    return b"mhod" + struct.pack("<IIIII", 24, 24 + len(data), kind, 0, 0) + data


def mhod_position(pos: int) -> bytes:
    """The type-100 mhod that follows every playlist item."""
    return b"mhod" + struct.pack("<IIIII", 24, 44, PLAYLIST_POS, 0, 0) + struct.pack("<IIIII", pos, 0, 0, 0, 0)


def mhod_type(raw: bytes) -> int:
    """The type field (offset 12) of a raw mhod record."""
    return u32(raw, 12)


def mhod_text(raw: bytes) -> str | None:
    """The text held by a raw mhod: plain UTF-8 for the podcast URL / RSS types,
    the string body for the types in STRING_MHODS. None for every other mhod
    type, and for a record too short to hold a string."""
    kind = mhod_type(raw)
    if kind in (PODCAST_URL, PODCAST_RSS):
        return raw[24:u32(raw, 8)].decode("utf-8", "replace")
    if kind not in STRING_MHODS or len(raw) < 40:
        return None
    enc, length = u32(raw, 24), u32(raw, 28)
    body = raw[40:40 + length]
    # Encoding 2 means UTF-8 (written by some tools); otherwise UTF-16-LE.
    return body.decode("utf-8" if enc == 2 else "utf-16-le", "replace")


def split_records(buf: bytes, start: int, end: int) -> list[bytes]:
    """Consecutive records that each carry their own total length at offset 8."""
    out, pos = [], start
    while pos < end:
        total = u32(buf, pos + 8)
        if total <= 0:
            raise ValueError(f"bad record length at {pos:#x}")
        out.append(bytes(buf[pos:pos + total]))
        pos += total
    return out


# --------------------------------------------------------------------------- model

@dataclass
class Track:
    """One mhit (a song, episode or video): its header, changed in place, and its child mhods as raw records."""
    header: bytearray
    mhods: list[bytes]

    @property
    def id(self) -> int:
        """The track id (mhit 0x10), which playlist items (mhip 0x18) refer to."""
        return u32(self.header, 0x10)

    @id.setter
    def id(self, value: int) -> None:
        """Write the track id into the header; playlist items that refer to the old id are not changed."""
        put32(self.header, 0x10, value)

    def text(self, kind: int) -> str:
        """The text of the track's first mhod of type `kind` (TITLE, ARTIST, PATH...); "" when it has none."""
        for m in self.mhods:
            if mhod_type(m) == kind:
                return mhod_text(m) or ""
        return ""

    @property
    def dbid(self) -> int:
        """The track's 64-bit id (mhit 0x70); an ArtworkDB image names its track by it (mhii song_id)."""
        return struct.unpack_from("<Q", self.header, 0x70)[0]

    @property
    def size(self) -> int:
        """File size in bytes (mhit 0x24)."""
        return u32(self.header, 0x24)

    @property
    def length_ms(self) -> int:
        """Playing time in milliseconds (mhit 0x28)."""
        return u32(self.header, 0x28)

    @property
    def track_nr(self) -> int:
        """Track number (mhit 0x2C)."""
        return u32(self.header, 0x2C)

    @property
    def cd_nr(self) -> int:
        """Disc number (mhit 0x5C)."""
        return u32(self.header, 0x5C)

    @property
    def mediatype(self) -> int:
        """Media type bits (mhit 0xD0: 0x01 audio, 0x04 podcast...); audio for a header too short to have the field."""
        return u32(self.header, 0xD0) if len(self.header) >= 0xD4 else MEDIA_AUDIO

    @property
    def album_id(self) -> int:
        """Id of the track's entry in the album list (mhit 0x120); 0 for a header too short to have the field."""
        return u32(self.header, 0x120) if len(self.header) >= 0x124 else 0

    @album_id.setter
    def album_id(self, value: int) -> None:
        """Set the album id; does nothing for a header too short to have the field."""
        if len(self.header) >= 0x124:
            put32(self.header, 0x120, value)

    # Artwork fields (libgpod itdb_itunesdb.c mk_mhit / itdb_track.c): artwork_count
    # u16 @0x7C, artwork_size u32 @0x80, has_artwork u8 @0xA4 (1 yes, 2 no) and
    # mhii_link u32 @0x160 = image_id of the ArtworkDB mhii shown for this track.
    @property
    def mhii_link(self) -> int:
        """image_id of the ArtworkDB image shown for this track; 0 when has_artwork
        is not 1 or the header is too short to have the field."""
        return u32(self.header, 0x160) if len(self.header) >= 0x164 and self.header[0xA4] == 1 else 0

    def set_artwork(self, image_id: int, source_size: int) -> None:
        """Point the track at an ArtworkDB image (libgpod itdb_track_set_thumbnails)."""
        struct.pack_into("<H", self.header, 0x7C, 1)
        put32(self.header, 0x80, source_size)
        self.header[0xA4] = 1
        put32(self.header, 0x160, image_id)

    def clear_artwork(self) -> None:
        """No art (libgpod itdb_track_remove_thumbnails): count/size 0, has_artwork 2, no link."""
        struct.pack_into("<H", self.header, 0x7C, 0)
        put32(self.header, 0x80, 0)
        self.header[0xA4] = 2
        put32(self.header, 0x160, 0)

    def to_bytes(self) -> bytes:
        """The mhit record: the header, with its total length and mhod count
        brought up to date (in place), followed by the mhods."""
        body = b"".join(self.mhods)
        put32(self.header, 8, len(self.header) + len(body))
        put32(self.header, 12, len(self.mhods))
        return bytes(self.header) + body

    def summary(self) -> dict:
        """The track as a plain dict for the API: ids (dbid as 16 hex digits), tags,
        iPod path, size, length, podcast fields, time added (seconds since 1970)
        and the rating in stars (0-5)."""
        return {"id": self.id, "dbid": f"{self.dbid:016x}", "title": self.text(TITLE),
                "artist": self.text(ARTIST), "album": self.text(ALBUM), "genre": self.text(GENRE),
                "path": self.text(PATH), "size": self.size, "length_ms": self.length_ms,
                "track_nr": self.track_nr, "cd_nr": self.cd_nr,
                "podcast": bool(self.mediatype & MEDIA_PODCAST), "podcast_rss": self.text(PODCAST_RSS),
                "podcast_url": self.text(PODCAST_URL), "description": self.text(DESCRIPTION),
                "added": max(0, u32(self.header, 0x68) - MAC_EPOCH),
                # Rating as stars (the file keeps 0-100 in steps of 20).
                "rating": min(5, self.header[0x1F] // 20) if len(self.header) > 0x1F else 0}


@dataclass
class Playlist:
    """One mhyp (a playlist): its header, its own mhods (title, view preferences, index lists) and its items."""
    header: bytearray
    mhods: list[bytes]
    items: list[bytes]  # raw mhip records (each with its child mhods)

    @property
    def is_master(self) -> bool:
        """True for the master playlist (mhyp 0x14 is 1), the one that lists every track."""
        return self.header[0x14] == 1

    @property
    def is_podcast(self) -> bool:
        """True for the podcast playlist (the 16-bit flag at mhyp 0x2A is 1)."""
        return struct.unpack_from("<H", self.header, 0x2A)[0] == 1

    @property
    def name(self) -> str:
        """The playlist's title (its mhod of type 1); "" when it has none."""
        for m in self.mhods:
            if mhod_type(m) == TITLE:
                return mhod_text(m) or ""
        return ""

    def track_ids(self) -> list[int]:
        """Track ids of the items, in order (mhip 0x18). Items without one
        (podcast group headers) are left out."""
        return [u32(i, 0x18) for i in self.items if u32(i, 0x18)]

    def to_bytes(self) -> bytes:
        """The mhyp record: the header, with its total length, mhod count and item
        count brought up to date (in place), followed by the mhods and the items."""
        body = b"".join(self.mhods) + b"".join(self.items)
        put32(self.header, 8, len(self.header) + len(body))
        put32(self.header, 12, len(self.mhods))
        put32(self.header, 16, len(self.items))
        return bytes(self.header) + body


@dataclass
class Album:
    """One mhia (an entry of the album list, mhsd 4): its header and its mhods (album name, artist)."""
    header: bytearray
    mhods: list[bytes]

    @property
    def id(self) -> int:
        """The album id (mhia 0x10), which a track's album_id refers to."""
        return u32(self.header, 0x10)

    def text(self, kind: int) -> str:
        """The text of the entry's first mhod of type `kind` (ALBUM_ALBUM, ALBUM_ARTIST); "" when it has none."""
        for m in self.mhods:
            if mhod_type(m) == kind:
                return mhod_text(m) or ""
        return ""

    def to_bytes(self) -> bytes:
        """The mhia record: the header, with its total length and mhod count
        brought up to date (in place), followed by the mhods."""
        body = b"".join(self.mhods)
        put32(self.header, 8, len(self.header) + len(body))
        put32(self.header, 12, len(self.mhods))
        return bytes(self.header) + body


@dataclass
class Dataset:
    """One mhsd. `kind` 1/2/3/4 are parsed; others stay raw in `raw`."""
    kind: int
    header: bytearray
    list_header: bytearray = field(default_factory=bytearray)
    tracks: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    albums: list[Album] = field(default_factory=list)
    raw: bytes = b""


class ITunesDB:
    """A parsed iTunesDB: the mhbd file header and its datasets (mhsd). Change
    the datasets in place (see Editor) and write the file back with to_bytes()."""

    def __init__(self, data: bytes):
        """Parse a whole iTunesDB file. ValueError when it does not start with an
        mhbd header or a dataset or record has an impossible size."""
        self.header = bytearray(data[:u32(data, 4)])
        if bytes(self.header[:4]) != b"mhbd":
            raise ValueError("not an iTunesDB (no mhbd header)")
        self.datasets: list[Dataset] = []
        pos = len(self.header)
        for _ in range(u32(data, 0x14)):
            # A dataset shorter than its own header, or past the end of the file,
            # means a corrupt (or hostile) database: stop instead of looping on it.
            size = u32(data, pos + 8) if pos + 12 <= len(data) else 0
            if size < 12 or pos + size > len(data):
                raise ValueError(f"corrupt iTunesDB (bad dataset size at {pos:#x})")
            self.datasets.append(self._parse_mhsd(data, pos))
            pos += size

    # ------------------------------------------------------------------ parsing
    @staticmethod
    def _parse_mhsd(data: bytes, pos: int) -> Dataset:
        """Read the mhsd at `pos` into a Dataset: the tracks (kind 1), playlists
        (2 and 3) or albums (4) as objects; the body of any other kind as raw bytes."""
        hlen, total, kind = u32(data, pos + 4), u32(data, pos + 8), u32(data, pos + 12)
        ds = Dataset(kind=kind, header=bytearray(data[pos:pos + hlen]))
        end = pos + total
        lpos = pos + hlen
        if kind not in (1, 2, 3, 4):
            ds.raw = bytes(data[lpos:end])
            return ds
        llen = u32(data, lpos + 4)
        ds.list_header = bytearray(data[lpos:lpos + llen])
        for rec in split_records(data, lpos + llen, end):
            rec_hlen = u32(rec, 4)
            head = bytearray(rec[:rec_hlen])
            if kind == 1:
                ds.tracks.append(Track(head, split_records(rec, rec_hlen, len(rec))))
            elif kind == 4:
                ds.albums.append(Album(head, split_records(rec, rec_hlen, len(rec))))
            else:
                n_mhod = u32(rec, 12)
                children = split_records(rec, rec_hlen, len(rec))
                ds.playlists.append(Playlist(head, children[:n_mhod], children[n_mhod:]))
        return ds

    # ------------------------------------------------------------------ access
    def dataset(self, kind: int) -> Dataset | None:
        """The first dataset of this kind (1 tracks, 2 and 3 playlists, 4 albums); None when the file has none."""
        return next((d for d in self.datasets if d.kind == kind), None)

    @property
    def tracks(self) -> list[Track]:
        """The track list of mhsd 1 (the list itself, not a copy); empty when the file has no track dataset."""
        ds = self.dataset(1)
        return ds.tracks if ds else []

    @property
    def tz_offset(self) -> int:
        """The time zone offset in seconds kept in the mhbd header (signed, at 0x6C); 0 for a header too short to have it."""
        return struct.unpack_from("<i", self.header, 0x6C)[0] if len(self.header) >= 0x70 else 0

    def mac_now(self) -> int:
        """The current time as this database stores times: seconds since 1904, plus tz_offset."""
        return int(time.time()) + MAC_EPOCH + self.tz_offset

    # ------------------------------------------------------------------ writing
    def to_bytes(self) -> bytes:
        """The whole file: every dataset written out again with its counts and
        lengths recomputed, under the mhbd header. The checksum is not updated
        here; the caller signs the result (hash58.sign)."""
        chunks = []
        for ds in self.datasets:
            if ds.kind == 1:
                body = bytes(ds.list_header) + b"".join(t.to_bytes() for t in ds.tracks)
                put32(ds.list_header, 8, len(ds.tracks))
                body = bytes(ds.list_header) + b"".join(t.to_bytes() for t in ds.tracks)
            elif ds.kind in (2, 3):
                put32(ds.list_header, 8, len(ds.playlists))
                body = bytes(ds.list_header) + b"".join(p.to_bytes() for p in ds.playlists)
            elif ds.kind == 4:
                put32(ds.list_header, 8, len(ds.albums))
                body = bytes(ds.list_header) + b"".join(a.to_bytes() for a in ds.albums)
            else:
                body = ds.raw
            put32(ds.header, 8, len(ds.header) + len(body))
            chunks.append(bytes(ds.header) + body)
        out = bytearray(self.header) + b"".join(chunks)
        put32(out, 8, len(out))
        put32(out, 0x14, len(self.datasets))
        return bytes(out)


# =========================================================================== editing

@dataclass
class NewTrack:
    """What the caller knows about a file it has copied to the iPod."""
    ipod_path: str              # ":iPod_Control:Music:F12:ABCD.mp3"
    size: int
    title: str
    artist: str = ""
    album: str = ""
    albumartist: str = ""
    genre: str = ""
    composer: str = ""
    year: int = 0
    track_nr: int = 0
    tracks: int = 0
    cd_nr: int = 0
    cds: int = 0
    length_ms: int = 0
    bitrate: int = 0
    samplerate: int = 44100
    codec: str = "mp3"          # "mp3" or "aac"
    compilation: bool = False
    podcast: bool = False
    description: str = ""
    podcast_rss: str = ""
    podcast_url: str = ""
    released: int = 0           # unix time (podcast publication date)
    bookmark_ms: int = 0        # resume position (podcasts listened to here already)


# (filetype marker, filetype text, type1, type2) as iTunes writes them
CODECS = {"mp3": (0x4D503320, "MPEG audio file", 0, 1), "aac": (0x4D344120, "AAC audio file", 0, 0)}


def _sort_key(text: str, strip_the: bool = False) -> str:
    """Text as the index lists compare it: trimmed, NFKD-normalised and case-folded;
    with strip_the a leading "The " is moved to the end ("beatles, the")."""
    text = (text or "").strip()
    if strip_the and text.lower().startswith("the "):
        text = text[4:] + ", the"
    return unicodedata.normalize("NFKD", text).casefold()


def _jump_letter(text: str) -> int:
    """First alphanumeric character, upper-cased; digits and nothing map to '0'."""
    for ch in text or "":
        if ch.isalnum():
            return ord("0") if ch.isdigit() else ord(ch.upper()[0])
    return ord("0")


class Editor:
    """Applies Music Dash's changes to a parsed ITunesDB."""

    def __init__(self, db: ITunesDB):
        """Wrap a parsed database. New ids start above every track id, playlist
        item id and album id already in it (and above 1000)."""
        self.db = db
        ids = [t.id for t in db.tracks]
        for ds in db.datasets:
            for p in ds.playlists:
                ids += [u32(i, 0x14) for i in p.items]
            ids += [a.id for a in ds.albums]
        self.next_id = max(ids + [1000]) + 1

    def _new_id(self) -> int:
        """The next unused 32-bit id; tracks, playlist items and albums all draw from this one counter."""
        self.next_id += 1
        return self.next_id - 1

    # ------------------------------------------------------------------ albums
    def _album_id(self, album: str, artist: str) -> int:
        """Id of the album-list entry (mhia) with exactly this album and artist;
        a new entry is added when there is none. 0 when the database has no
        album list (mhsd 4)."""
        ds = self.db.dataset(4)
        if ds is None:
            return 0
        for a in ds.albums:
            if a.text(ALBUM_ALBUM) == album and a.text(ALBUM_ARTIST) == artist:
                return a.id
        aid = self._new_id()
        head = bytearray(88)
        head[0:4] = b"mhia"
        struct.pack_into("<IIIIQI", head, 4, 88, 0, 0, aid, random.getrandbits(63), 2)
        mhods = [mhod_string(ALBUM_ALBUM, album)] if album else []
        if artist:
            mhods.append(mhod_string(ALBUM_ARTIST, artist))
        ds.albums.append(Album(head, mhods))
        return aid

    def _prune_albums(self) -> None:
        """Drop the album-list entries that no track refers to any more."""
        ds = self.db.dataset(4)
        if ds is not None:
            used = {t.album_id for t in self.db.tracks}
            ds.albums = [a for a in ds.albums if a.id in used]

    # ------------------------------------------------------------------ tracks
    def _mhit(self, n: NewTrack) -> Track:
        """mhit header in the layout libgpod writes (0x248 bytes)."""
        h = bytearray(0x248)
        h[0:4] = b"mhit"
        marker, ftype, type1, type2 = CODECS[n.codec]
        now = self.db.mac_now()
        tid = self._new_id()
        dbid = random.getrandbits(63) | 1
        struct.pack_into("<IIIIII", h, 4, 0x248, 0, 0, tid, 1, marker)
        h[0x1C], h[0x1D], h[0x1E], h[0x1F] = type1, type2, int(n.compilation), 0
        struct.pack_into("<IIIIIIII", h, 0x20, now, n.size, n.length_ms, n.track_nr, n.tracks, n.year,
                         n.bitrate, (n.samplerate & 0xFFFF) << 16)
        struct.pack_into("<I", h, 0x5C, n.cd_nr)
        struct.pack_into("<I", h, 0x60, n.cds)
        struct.pack_into("<I", h, 0x68, now)                   # time added
        struct.pack_into("<Q", h, 0x70, dbid)
        h[0x78] = 1                                            # checked
        struct.pack_into("<f", h, 0x88, float(n.samplerate))
        if n.released:
            struct.pack_into("<I", h, 0x8C, n.released + MAC_EPOCH + self.db.tz_offset)
        h[0xA4] = 2                                            # has_artwork: no
        if n.podcast:
            h[0xA5] = 1                                        # skip when shuffling
            h[0xA6] = 1                                        # remember playback position
            h[0xB2] = 2                                        # mark unplayed (blue dot)
            self._podcast_bytes(h)
        if n.bookmark_ms > 0:
            put32(h, 0x6C, n.bookmark_ms)
        struct.pack_into("<Q", h, 0xA8, dbid)                  # dbid2
        struct.pack_into("<I", h, 0xD0, MEDIA_PODCAST if n.podcast else MEDIA_AUDIO)
        aid = self._album_id(n.album, n.albumartist or n.artist)
        struct.pack_into("<I", h, 0x120, aid)
        h[0x124:0x12C] = self.db.header[0x24:0x2C]             # same as mhbd+0x24
        struct.pack_into("<I", h, 0x12C, n.size)
        struct.pack_into("<Q", h, 0x134, 0x808080808080)
        struct.pack_into("<I", h, 0x168, 1)
        mhods = [mhod_string(TITLE, n.title or os.path.basename(n.ipod_path))]
        for kind, value in ((ARTIST, n.artist), (ALBUM, n.album), (FILETYPE, ftype),
                            (PATH, n.ipod_path), (GENRE, n.genre), (12, n.composer),
                            (DESCRIPTION, n.description), (ALBUMARTIST, n.albumartist)):
            if value:
                mhods.append(mhod_string(kind, value))
        if n.podcast_url:
            mhods.append(mhod_url(PODCAST_URL, n.podcast_url))
        if n.podcast_rss:
            mhods.append(mhod_url(PODCAST_RSS, n.podcast_rss))
        return Track(h, mhods)

    @staticmethod
    def _podcast_bytes(h: bytearray) -> bool:
        """The two header bytes iTunes sets on every podcast besides the media
        type: "flag4" at 0xA7 and the 0x0C at 0x90. Without flag4 the iPod
        (nano 3G) plays the episode from the music menus but leaves it out of
        the Podcasts menu. Returns True when something changed."""
        changed = h[0xA7] != 1 or h[0x90] == 0
        h[0xA7] = 1
        if h[0x90] == 0:
            h[0x90] = 0x0C
        return changed

    def fix_podcast_flags(self) -> int:
        """Give podcast tracks written earlier without flag4 the iTunes header
        bytes (see _podcast_bytes); returns how many tracks changed."""
        return sum(1 for t in self.db.tracks
                   if t.mediatype & MEDIA_PODCAST and len(t.header) > 0xA7 and self._podcast_bytes(t.header))

    def add(self, new: list[NewTrack]) -> list[Track]:
        """Append one new mhit per NewTrack to the track list, and list the podcast
        ones in the podcast playlists. Returns the new tracks, in the order given.
        The master playlist is not touched: call rebuild_master() afterwards."""
        tracks_ds = self.db.dataset(1)
        added = [self._mhit(n) for n in new]
        tracks_ds.tracks.extend(added)
        for t in added:
            if t.mediatype & MEDIA_PODCAST:
                self._podcast_playlists_add(t)
        return added

    def remove(self, track_ids: set[int]) -> int:
        """Remove the tracks with these ids, together with their items in every
        playlist, podcast groups left without episodes and album entries no
        longer used. Returns how many tracks were removed."""
        ds = self.db.dataset(1)
        before = len(ds.tracks)
        ds.tracks = [t for t in ds.tracks if t.id not in track_ids]
        for d in self.db.datasets:
            for p in d.playlists:
                p.items = [i for i in p.items if u32(i, 0x18) not in track_ids]
                if d.kind == 3 and p.is_podcast:
                    self._drop_empty_groups(p)
        self._prune_albums()
        return before - len(ds.tracks)

    # ------------------------------------------------------------------ podcasts
    def _podcast_playlist(self, kind: int) -> Playlist | None:
        """The podcast playlist of dataset `kind` (2 or 3). When the dataset has
        none, an empty one named "Podcasts" is added, built on a copy of the
        first (master) playlist's header. None when there is no such dataset
        or it holds no playlist to copy."""
        ds = self.db.dataset(kind)
        if ds is None or not ds.playlists:
            return None
        for p in ds.playlists:
            if p.is_podcast:
                return p
        # Create one: a normal playlist header with the podcast flag set.
        mpl = ds.playlists[0]
        head = bytearray(mpl.header)
        head[0x14] = 0
        struct.pack_into("<I", head, 0x18, self.db.mac_now())
        struct.pack_into("<Q", head, 0x1C, random.getrandbits(63))
        struct.pack_into("<H", head, 0x2A, 1)
        mhods = [mhod_string(TITLE, "Podcasts")] + [m for m in mpl.mhods if mhod_type(m) in (100, 102)]
        p = Playlist(head, mhods, [])
        ds.playlists.append(p)
        return p

    def _group_flag(self) -> int:
        """The flag value (mhip 0x10) to give a new podcast group header: the one an
        existing group header in mhsd 3 carries, else 0x100."""
        p = self._podcast_playlist(3)
        for i in (p.items if p else []):
            if u32(i, 0x18) == 0 and u32(i, 0x10):
                return u32(i, 0x10)
        return 0x100

    def _podcast_playlists_add(self, t: Track) -> None:
        """List a podcast track in both podcast playlists: at the end of the flat
        one in mhsd 2, and in mhsd 3 after the last episode of its show's group
        (show = album, else artist). A group header is added for a new show."""
        mhip_id = self._new_id()
        stamp = u32(t.header, 0x68)
        flat = self._podcast_playlist(2)
        if flat is not None:
            flat.items.append(self._mhip(0, mhip_id, t.id, stamp, 0, mhod_position(mhip_id)))
        grouped = self._podcast_playlist(3)
        if grouped is None:
            return
        show = t.text(ALBUM) or t.text(ARTIST) or "Podcast"
        gid, insert_at = None, len(grouped.items)
        for n, item in enumerate(grouped.items):
            if u32(item, 0x18) == 0:  # a group header
                children = split_records(item, u32(item, 4), len(item))
                if children and mhod_text(children[0]) == show:
                    gid = u32(item, 0x14)
                    insert_at = n + 1
                    while insert_at < len(grouped.items) and u32(grouped.items[insert_at], 0x20) == gid:
                        insert_at += 1
                    break
        if gid is None:
            gid = self._new_id()
            grouped.items.append(self._mhip(self._group_flag(), gid, 0, 0, 0, mhod_string(TITLE, show)))
            insert_at = len(grouped.items)
        grouped.items.insert(insert_at, self._mhip(0, mhip_id, t.id, stamp, gid, mhod_position(mhip_id)))

    @staticmethod
    def _mhip(flag: int, mhip_id: int, track_id: int, stamp: int, group_ref: int, child: bytes) -> bytes:
        """A playlist item: an mhip (76-byte header) followed by its one child mhod.
        A podcast group header has track_id 0 and the show's title as child;
        group_ref is the id of the group header an episode belongs to (0: none)."""
        head = bytearray(76)
        head[0:4] = b"mhip"
        struct.pack_into("<IIIIIIII", head, 4, 76, 76 + len(child), 1, flag, mhip_id, track_id, stamp, group_ref)
        return bytes(head) + child

    @staticmethod
    def _drop_empty_groups(p: Playlist) -> None:
        """Remove the group headers (items without a track id) that no remaining episode in `p` refers to."""
        used = {u32(i, 0x20) for i in p.items if u32(i, 0x18)}
        p.items = [i for i in p.items if u32(i, 0x18) or u32(i, 0x14) in used]

    # ------------------------------------------------------------------ user playlists
    def set_playlist(self, name: str, track_ids: list[int], playlist_id: int | None = None) -> int:
        """Create/replace a plain playlist in mhsd 2 and 3; returns its 64-bit id (see userplaylists.py)."""
        from .userplaylists import set_playlist
        return set_playlist(self, name, track_ids, playlist_id)

    def drop_playlists(self, playlist_ids: set[int]) -> int:
        """Remove plain playlists by 64-bit id; master/podcast/smart lists are never touched."""
        from .userplaylists import drop_playlists
        return drop_playlists(self, playlist_ids)

    # ------------------------------------------------------------------ master playlist
    def rebuild_master(self) -> None:
        """Master playlist = every track, plus the sorted index (mhod 52) and
        jump-table (mhod 53) lists the iPod uses for its Songs/Artists/Albums menus."""
        tracks = self.db.tracks
        for kind in (2, 3):
            ds = self.db.dataset(kind)
            if ds is None or not ds.playlists:
                continue
            mpl = ds.playlists[0]
            old = {u32(i, 0x18): i for i in mpl.items}
            items = []
            for pos, t in enumerate(tracks):
                if t.id in old:
                    items.append(old[t.id])
                else:
                    items.append(self._mhip(0, self._new_id(), t.id, u32(t.header, 0x68), 0, mhod_position(pos)))
            mpl.items = items
            mpl.mhods = self._index_mhods(mpl.mhods, tracks)

    def _index_mhods(self, mhods: list[bytes], tracks: list[Track]) -> list[bytes]:
        """The master playlist's mhods with the index (52) and jump-table (53)
        mhods rebuilt for `tracks`. The sort types the playlist already had are
        kept (title, artist, album, genre and composer when it had none); an
        index holds the track positions in sorted order, a jump table the run
        of entries per first letter. All other mhods are kept, in front."""
        keyed = []
        for i, t in enumerate(tracks):
            keyed.append({
                "i": i, "title": _sort_key(t.text(TITLE)), "artist": _sort_key(t.text(ARTIST), True),
                "album": _sort_key(t.text(ALBUM)), "genre": _sort_key(t.text(GENRE)),
                "composer": _sort_key(t.text(12)), "cd": t.cd_nr, "nr": t.track_nr,
                "l_title": _jump_letter(t.text(TITLE)), "l_artist": _jump_letter(_sort_key(t.text(ARTIST), True)),
                "l_album": _jump_letter(t.text(ALBUM)), "l_genre": _jump_letter(t.text(GENRE)),
                "l_composer": _jump_letter(t.text(12)),
            })
        orders = {
            SORT_TITLE: (lambda k: (k["title"],), "l_title"),
            SORT_ALBUM: (lambda k: (k["album"], k["cd"], k["nr"], k["title"]), "l_album"),
            SORT_ARTIST: (lambda k: (k["artist"], k["album"], k["cd"], k["nr"], k["title"]), "l_artist"),
            SORT_GENRE: (lambda k: (k["genre"], k["artist"], k["album"], k["cd"], k["nr"], k["title"]), "l_genre"),
            SORT_COMPOSER: (lambda k: (k["composer"], k["album"], k["cd"], k["nr"], k["title"]), "l_composer"),
        }
        out, jump_types = [], {u32(m, 24) for m in mhods if mhod_type(m) == JUMPTABLE}
        index_types = [u32(m, 24) for m in mhods if mhod_type(m) == INDEX]
        if not index_types:
            index_types = [SORT_TITLE, SORT_ARTIST, SORT_ALBUM, SORT_GENRE, SORT_COMPOSER]
            jump_types = set(index_types)
        keep = [m for m in mhods if mhod_type(m) not in (INDEX, JUMPTABLE)]
        for sort_type in index_types:
            keyfn, letter = orders.get(sort_type, (lambda k: (k["title"],), "l_title"))
            ordered = sorted(keyed, key=keyfn)
            body = struct.pack("<II", sort_type, len(ordered)) + bytes(40) + b"".join(
                struct.pack("<I", k["i"]) for k in ordered)
            out.append(b"mhod" + struct.pack("<IIIII", 24, 24 + len(body), INDEX, 0, 0) + body)
            if sort_type in jump_types:
                runs = []
                for pos, k in enumerate(ordered):
                    if runs and runs[-1][0] == k[letter]:
                        runs[-1][2] += 1
                    else:
                        runs.append([k[letter], pos, 1])
                jbody = struct.pack("<II", sort_type, len(runs)) + bytes(8) + b"".join(
                    struct.pack("<HHII", ch, 0, start, count) for ch, start, count in runs)
                out.append(b"mhod" + struct.pack("<IIIII", 24, 24 + len(jbody), JUMPTABLE, 0, 0) + jbody)
        return keep + out

    # ------------------------------------------------------------------ state
    def set_state(self, track_id: int, bookmark_ms: int, played: bool) -> bool:
        """Push a listening position onto a track: the resume point and the
        played / unplayed mark. Returns False when the track is not in the database."""
        for t in self.db.tracks:
            if t.id != track_id:
                continue
            put32(t.header, 0x6C, 0 if played else max(0, bookmark_ms))
            if t.mediatype & MEDIA_PODCAST:
                t.header[0xB2] = 1 if played else 2           # 1 = played, 2 = unplayed (blue dot)
            if played and u32(t.header, 0x50) == 0:
                put32(t.header, 0x50, 1)
            return True
        return False

    # ------------------------------------------------------------------ play counts
    @staticmethod
    def playcount_activity(data: bytes, track_count: int) -> set[int]:
        """Positions (0-based, in track order) of the entries in a Play Counts file
        that show listening since the last sync: plays, or a moved bookmark."""
        if not data or data[:4] != b"mhdp":
            return set()
        hlen, elen, count = u32(data, 4), u32(data, 8), u32(data, 12)
        active = set()
        for n in range(min(count, track_count)):
            plays, _last, bookmark = struct.unpack_from("<III", data, hlen + n * elen)
            if plays or bookmark:
                active.add(n)
        return active

    @staticmethod
    def playcount_plays(data: bytes, track_count: int) -> dict[int, tuple[int, int]]:
        """Position -> (plays since the last sync, last played) from a Play Counts
        file, for the songs played since then. Last played is in this database's
        time (seconds since 1904, plus tz_offset); 0 when the iPod left it out."""
        if not data or data[:4] != b"mhdp":
            return {}
        hlen, elen, count = u32(data, 4), u32(data, 8), u32(data, 12)
        out = {}
        for n in range(min(count, track_count)):
            plays, last = struct.unpack_from("<II", data, hlen + n * elen)
            if plays:
                out[n] = (plays, last)
        return out

    @staticmethod
    def playcount_ratings(data: bytes, tracks: list) -> dict[int, int]:
        """Position -> stars (1-5) of the songs whose rating was changed on the
        iPod since the last sync. The Play Counts entry of every song played
        since then carries the song's current rating; only one that differs
        from the rating in the iTunesDB (as of the last sync) is a change."""
        if not data or data[:4] != b"mhdp":
            return {}
        hlen, elen, count = u32(data, 4), u32(data, 8), u32(data, 12)
        if elen < 16:
            return {}
        fresh = {}
        for n, t in enumerate(tracks[:count]):
            rating = u32(data, hlen + n * elen + 12)
            was = t.header[0x1F] if len(t.header) > 0x1F else 0
            if rating and (rating & 0xFF) != was:
                fresh[n] = min(5, rating // 20)
        return fresh

    def merge_playcounts(self, data: bytes) -> int:
        """Fold the iPod's PlayCounts file (plays since the last sync, by track
        position) into the tracks. The caller deletes the file afterwards."""
        if not data or data[:4] != b"mhdp":
            return 0
        hlen, elen, count = u32(data, 4), u32(data, 8), u32(data, 12)
        merged = 0
        for n, t in enumerate(self.db.tracks[:count]):
            e = hlen + n * elen
            plays, last, bookmark = struct.unpack_from("<III", data, e)
            if plays:
                put32(t.header, 0x50, u32(t.header, 0x50) + plays)
                put32(t.header, 0x54, plays)
                merged += 1
            if last:
                put32(t.header, 0x58, last)
            # A podcast played to the end comes back with plays > 0 and bookmark 0:
            # take the reset, or the old position would make it look unfinished.
            if bookmark or (plays and t.mediatype & MEDIA_PODCAST):
                put32(t.header, 0x6C, bookmark)
            if elen >= 16:
                rating = u32(data, e + 12)
                if rating:
                    t.header[0x1F] = rating & 0xFF
            if elen >= 28:
                skips, skipped = struct.unpack_from("<II", data, e + 20)
                if skips:
                    put32(t.header, 0x9C, u32(t.header, 0x9C) + skips)
                if skipped:
                    put32(t.header, 0xA0, skipped)
        return merged
