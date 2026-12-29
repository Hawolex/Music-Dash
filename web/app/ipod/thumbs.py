"""Cover thumbnails in the iPod's .ithmb pixel format (RGB565 little-endian).

Formats are those libgpod uses for the iPod classic and nano 3G
(src/itdb_device.c, ipod_classic_1_cover_art_info): 1061 56x56, 1055 128x128,
1068 128x128 and 1060 320x320, all THUMB_FORMAT_RGB565_LE, no crop, no extra
padding, black background, no row alignment.

Scaling and packing follow libgpod src/ithumb-writer.c:
  * ithumb_writer_scale_and_crop() without crop: scale to fit, the long side
    gets the full size, the short side ceil(side * scale) (at most the size);
  * the image is centred: horizontal/vertical padding = (size - scaled) / 2,
    filled with the background colour;
  * pack_RGB_565(): r>>3 << 11 | g>>2 << 5 | b>>3, little-endian, a full
    width x height frame, so every thumbnail of a format has the same size;
  * the mhni records width = hpad + scaled width, height = vpad + scaled height.
No libgpod code is copied; this is our own Python on top of Pillow.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass

from PIL import Image, ImageOps


@dataclass(frozen=True)
class Format:
    """One thumbnail format of the iPod: its id (the number in F<id>_<n>.ithmb) and its size in pixels."""
    format_id: int
    width: int
    height: int

    @property
    def size(self) -> int:
        """Bytes per thumbnail (mhif image_size): RGB565 = 2 bytes per pixel."""
        return self.width * self.height * 2


# iPod nano 3G / classic cover art formats (libgpod ipod_classic_1_cover_art_info).
NANO3G_FORMATS = (Format(1061, 56, 56), Format(1055, 128, 128), Format(1068, 128, 128), Format(1060, 320, 320))
BACKGROUND = (0, 0, 0)       # Itdb_ArtworkFormat.back_color is all zero for these formats


@dataclass
class Packed:
    """One thumbnail ready for an .ithmb file plus the mhni geometry."""
    data: bytes
    width: int
    height: int
    hpad: int
    vpad: int


def open_image(data: bytes) -> Image.Image:
    """Decode a cover (JPEG/PNG/WebP...), honour EXIF rotation, flatten to RGB."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        flat = Image.new("RGB", img.size, BACKGROUND)
        flat.paste(img, mask=img.split()[-1])
        return flat
    return img.convert("RGB")


def _fit(w: int, h: int, fmt: Format) -> tuple[int, int]:
    """Scaled size for "fit inside" (libgpod ithumb_writer_scale_and_crop, crop = FALSE)."""
    sw, sh = fmt.width / w, fmt.height / h
    if sw < sh:
        return fmt.width, min(math.ceil(h * sw), fmt.height)
    if sw > sh:
        return min(math.ceil(w * sh), fmt.width), fmt.height
    return fmt.width, fmt.height


def rgb565(img: Image.Image) -> bytes:
    """RGB image -> RGB565 little-endian pixels, row by row."""
    out = bytearray(img.width * img.height * 2)
    for i, (r, g, b) in enumerate(img.getdata()):
        v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
        out[2 * i] = v & 0xFF
        out[2 * i + 1] = v >> 8
    return bytes(out)


def pack(img: Image.Image, fmt: Format) -> Packed:
    """One format of one cover: scaled, centred on the background, packed."""
    w, h = _fit(img.width, img.height, fmt)
    scaled = img.resize((w, h), Image.LANCZOS)
    hpad, vpad = (fmt.width - w) // 2, (fmt.height - h) // 2
    frame = Image.new("RGB", (fmt.width, fmt.height), BACKGROUND)
    frame.paste(scaled, (hpad, vpad))
    data = rgb565(frame)
    assert len(data) == fmt.size
    return Packed(data, hpad + w, vpad + h, hpad, vpad)


def pack_all(source: bytes, formats=NANO3G_FORMATS) -> list[tuple[Format, Packed]]:
    """All thumbnails of one cover image. Raises on an undecodable image."""
    img = open_image(source)
    return [(fmt, pack(img, fmt)) for fmt in formats]
