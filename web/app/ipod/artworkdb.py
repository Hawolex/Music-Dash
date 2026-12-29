"""Read and write the iPod's ArtworkDB (iPod_Control/Artwork/ArtworkDB).

The ArtworkDB lists cover images; the pixels live in F<format>_<n>.ithmb files
next to it. Layout (little-endian, as on every iPod with a FAT disk):

  mhfd                      file header
    mhsd index 1            image list
      mhli                  count of mhii
        mhii                one image: image_id, song_id (dbid of one track)
          mhod type 2       one per thumbnail format
            mhni            format id, ithmb offset, byte size, padding, w/h
              mhod type 3   ithmb file name, ":F1055_1.ithmb" (UTF-16-LE)
    mhsd index 2            photo album list (mhla), empty for music art
    mhsd index 3            file list (mhlf)
      mhif                  one per format: format id, bytes per thumbnail

A track shows art when its mhit says has_artwork = 1 and its mhii_link
(iTunesDB mhit +0x160) equals an mhii's image_id. Several tracks can link to
one mhii ("sparse artwork", supported by nano 3G and later); the mhii's song_id
is then the dbid of the first of them, as iTunes and libgpod write it.

The format knowledge follows libgpod (LGPL-2.1+): src/db-itunes-parser.h
(record structs), src/db-artwork-writer.c (header sizes, write order) and
src/db-artwork-parser.c. No libgpod code is copied; this is our own Python.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

# Header sizes iTunes uses (padding included): libgpod db-artwork-writer.c get_padded_header_size().
MHFD_LEN, MHSD_LEN, MHL_LEN, MHII_LEN, MHNI_LEN, MHIF_LEN = 0x84, 0x60, 0x5C, 0x98, 0x4C, 0x7C
MHOD_LEN = 24                 # sizeof(ArtworkDB_MhodHeader)
MHOD_STRING_LEN = 36          # sizeof(ArtworkDB_MhodHeaderString)
MHOD_THUMB, MHOD_FILENAME = 2, 3
FIRST_IMAGE_ID = 0x64         # libgpod ipod_artwork_db_set_ids(): ids start at 100


def _u16(b, o):
    """Little-endian unsigned 16-bit integer at offset o."""
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    """Little-endian unsigned 32-bit integer at offset o."""
    return struct.unpack_from("<I", b, o)[0]


def _advance(data, rec: int) -> int:
    """The total size of the record at `rec`; ValueError when it would not move the parser on.

    A size of 0 (or one past the end of the file) only occurs in a corrupt
    database, and would otherwise make the record loops spin for ever.
    """
    size = _u32(data, rec + 8)
    if size < 12 or rec + size > len(data):
        raise ValueError(f"corrupt ArtworkDB (bad record size at {rec:#x})")
    return size


def _i16(b, o):
    """Little-endian signed 16-bit integer at offset o."""
    return struct.unpack_from("<h", b, o)[0]


@dataclass
class Thumb:
    """One mhni: where one format of an image sits in its .ithmb file."""
    format_id: int
    filename: str             # ":F1055_1.ithmb"
    offset: int
    size: int
    width: int                # libgpod: horizontal padding + scaled width
    height: int
    hpad: int = 0
    vpad: int = 0

    def to_bytes(self) -> bytes:
        """The mhod type 2 record of this thumbnail: mhod header, the mhni, and
        inside it the mhod type 3 with the file name (UTF-16-LE, padded to 4 bytes)."""
        name = self.filename.encode("utf-16-le")
        pad = (-(MHOD_STRING_LEN + len(name))) % 4
        fname = bytearray(MHOD_STRING_LEN)
        fname[0:4] = b"mhod"
        struct.pack_into("<IIHBB", fname, 4, MHOD_LEN, MHOD_STRING_LEN + len(name) + pad, MHOD_FILENAME, 0, pad)
        struct.pack_into("<I", fname, 24, len(name))
        fname[28] = 2                                   # encoding: UTF-16-LE
        fname += name + bytes(pad)
        mhni = bytearray(MHNI_LEN)
        mhni[0:4] = b"mhni"
        struct.pack_into("<IIIIII", mhni, 4, MHNI_LEN, MHNI_LEN + len(fname), 1, self.format_id, self.offset, self.size)
        struct.pack_into("<hhhh", mhni, 28, self.vpad, self.hpad, self.height, self.width)
        mhod = bytearray(MHOD_LEN)
        mhod[0:4] = b"mhod"
        struct.pack_into("<IIH", mhod, 4, MHOD_LEN, MHOD_LEN + len(mhni) + len(fname), MHOD_THUMB)
        return bytes(mhod + mhni + fname)


@dataclass
class Image:
    """One mhii. `raw` keeps a parsed record byte for byte (unknown fields included)."""
    image_id: int
    song_id: int
    thumbs: list[Thumb] = field(default_factory=list)
    source_size: int = 0      # mhii orig_img_size
    created: int = 0          # Mac time
    raw: bytes | None = None

    def to_bytes(self) -> bytes:
        """The mhii record with its thumbnails. An image read from a file is
        returned as the bytes it had there (`raw`), whatever its fields say now."""
        if self.raw is not None:
            return self.raw
        body = b"".join(t.to_bytes() for t in self.thumbs)
        head = bytearray(MHII_LEN)
        head[0:4] = b"mhii"
        struct.pack_into("<IIIIQ", head, 4, MHII_LEN, MHII_LEN + len(body), len(self.thumbs), self.image_id, self.song_id)
        struct.pack_into("<III", head, 40, self.created, self.created, self.source_size)
        return bytes(head) + body


@dataclass
class FileFormat:
    """One mhif: a thumbnail format and the bytes one thumbnail of it takes."""
    format_id: int
    image_size: int
    raw: bytes | None = None

    def to_bytes(self) -> bytes:
        """The mhif record; one read from a file is returned as the bytes it had there."""
        if self.raw is not None:
            return self.raw
        head = bytearray(MHIF_LEN)
        head[0:4] = b"mhif"
        struct.pack_into("<IIIII", head, 4, MHIF_LEN, MHIF_LEN, 0, self.format_id, self.image_size)
        return bytes(head)


# --------------------------------------------------------------------------- parsing

def _parse_thumb(buf: bytes, pos: int) -> Thumb | None:
    """mhod type 2 at `pos` -> Thumb (None for other mhod types)."""
    if buf[pos:pos + 4] != b"mhod" or _u16(buf, pos + 12) != MHOD_THUMB:
        return None
    ni = pos + _u32(buf, pos + 4)
    if buf[ni:ni + 4] != b"mhni":
        return None
    thumb = Thumb(format_id=_u32(buf, ni + 16), filename="", offset=_u32(buf, ni + 20), size=_u32(buf, ni + 24),
                  vpad=_i16(buf, ni + 28), hpad=_i16(buf, ni + 30), height=_i16(buf, ni + 32), width=_i16(buf, ni + 34))
    child, end = ni + _u32(buf, ni + 4), ni + _u32(buf, ni + 8)
    for _ in range(_u32(buf, ni + 12)):
        if child >= end or buf[child:child + 4] != b"mhod":
            break
        if _u16(buf, child + 12) == MHOD_FILENAME:
            length, enc = _u32(buf, child + 24), buf[child + 28]
            text = buf[child + MHOD_STRING_LEN:child + MHOD_STRING_LEN + length]
            # db-itunes-parser.h: encoding 0/1 = UTF-8, 2 = UTF-16-LE.
            thumb.filename = text.decode("utf-16-le" if enc == 2 else "utf-8", "replace")
        child += _u32(buf, child + 8)
    return thumb


def _parse_image(buf: bytes, pos: int) -> Image:
    """mhii at `pos` -> Image with its thumbnails; the record's own bytes are kept in `raw`."""
    total = _u32(buf, pos + 8)
    img = Image(image_id=_u32(buf, pos + 16), song_id=struct.unpack_from("<Q", buf, pos + 20)[0],
                source_size=_u32(buf, pos + 48) if _u32(buf, pos + 4) >= 52 else 0,
                raw=bytes(buf[pos:pos + total]))
    child = pos + _u32(buf, pos + 4)
    for _ in range(_u32(buf, pos + 12)):
        if child >= pos + total:
            break
        thumb = _parse_thumb(buf, child)
        if thumb:
            img.thumbs.append(thumb)
        child += _u32(buf, child + 8)
    return img


class ArtworkDB:
    """Parsed ArtworkDB. Images and file formats are editable; the album list stays as read."""

    def __init__(self, data: bytes | None = None):
        """Parse the bytes of an ArtworkDB file, or start an empty database (a new
        mhfd header, no images) when there are none. Unreadable data raises
        ValueError, or struct.error / IndexError when it is cut short."""
        self.header = bytearray(MHFD_LEN)
        self.images: list[Image] = []
        self.formats: list[FileFormat] = []
        self.album_list: bytes | None = None    # raw mhla (photo albums; none for music)
        if data:
            self._parse(data)
        else:
            self.header[0:4] = b"mhfd"
            struct.pack_into("<I", self.header, 4, MHFD_LEN)
            struct.pack_into("<I", self.header, 0x10, 2)   # iTunes 4.9+ value; 1 makes iTunes 7 drop the file
            self.header[0x30] = 2                           # unknown_flag1, as libgpod writes it

    def _parse(self, data: bytes) -> None:
        """Fill header, images, album list and formats from the file's mhsd
        sections (index 1 images, 2 albums, 3 files). ValueError on a missing
        mhfd or mhsd tag or a size that cannot be right."""
        if data[:4] != b"mhfd":
            raise ValueError("not an ArtworkDB (no mhfd header)")
        hlen = _u32(data, 4)
        self.header = bytearray(data[:hlen])
        pos = hlen
        for _ in range(_u32(data, 0x14)):
            if data[pos:pos + 4] != b"mhsd":
                raise ValueError(f"expected mhsd at {pos:#x}")
            total, index = _u32(data, pos + 8), _u16(data, pos + 12)
            # Sizes that do not advance (or run past the file) mean a corrupt database.
            if total < 16 or pos + total > len(data):
                raise ValueError(f"corrupt ArtworkDB (bad section size at {pos:#x})")
            lst = pos + _u32(data, pos + 4)
            count, rec = _u32(data, lst + 8), lst + _u32(data, lst + 4)
            if index == 1:
                for _ in range(count):
                    self.images.append(_parse_image(data, rec))
                    rec += _advance(data, rec)
            elif index == 2:
                self.album_list = bytes(data[lst:pos + total])
            elif index == 3:
                for _ in range(count):
                    size = _advance(data, rec)
                    self.formats.append(FileFormat(_u32(data, rec + 16), _u32(data, rec + 20), bytes(data[rec:rec + size])))
                    rec += size
            pos += total

    # ------------------------------------------------------------------ access
    def by_id(self) -> dict[int, Image]:
        """image_id -> Image, built anew on every call."""
        return {img.image_id: img for img in self.images}

    def next_image_id(self) -> int:
        """One above the highest image id in use; FIRST_IMAGE_ID for a database without images."""
        return max([FIRST_IMAGE_ID - 1] + [img.image_id for img in self.images]) + 1

    def ensure_format(self, format_id: int, image_size: int) -> None:
        """Add an mhif for this thumbnail format to the file list, unless it has one already."""
        if not any(f.format_id == format_id for f in self.formats):
            self.formats.append(FileFormat(format_id, image_size))

    # ------------------------------------------------------------------ writing
    @staticmethod
    def _mhsd(index: int, body: bytes) -> bytes:
        """An mhsd section (index 1 images, 2 albums, 3 files): its header followed by `body`."""
        head = bytearray(MHSD_LEN)
        head[0:4] = b"mhsd"
        struct.pack_into("<IIH", head, 4, MHSD_LEN, MHSD_LEN + len(body), index)
        return bytes(head) + body

    @staticmethod
    def _list(tag: bytes, count: int) -> bytes:
        """A list header (mhli, mhla or mhlf) holding the number of records that follow it."""
        head = bytearray(MHL_LEN)
        head[0:4] = tag
        struct.pack_into("<II", head, 4, MHL_LEN, count)
        return bytes(head)

    def to_bytes(self) -> bytes:
        """The whole ArtworkDB file: the mhfd header (total size, section count and
        next id brought up to date) and the image, album and file sections."""
        images = self._list(b"mhli", len(self.images)) + b"".join(i.to_bytes() for i in self.images)
        albums = self.album_list if self.album_list is not None else self._list(b"mhla", 0)
        files = self._list(b"mhlf", len(self.formats)) + b"".join(f.to_bytes() for f in self.formats)
        body = self._mhsd(1, images) + self._mhsd(2, albums) + self._mhsd(3, files)
        head = bytearray(self.header)
        struct.pack_into("<I", head, 8, len(head) + len(body))
        struct.pack_into("<I", head, 0x14, 3)
        # next_id: the id the next new image gets (libgpod writes the highest id used for the
        # iTunes ArtworkDB and highest + 1 for the Photo Database; the iPod does not use it).
        struct.pack_into("<I", head, 0x1C, self.next_image_id())
        return bytes(head) + body
