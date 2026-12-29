"""Album covers that come with the files, and covers the user uploads.

Rips often carry their sleeve scans under other names than cover.jpg:
"Absolute Music 33 Front.JPG", "...-front_cover-sms.jpg", "Frontcover.jpg", or one
combined scan "Front og Backcover.jpg" (back on the left, front on the right).
`front_scan()` finds such a file; `save_cover()` writes any picture as the
folder's cover.jpg (normalised to JPEG, combined scans cut to their front half).
"""

import io
import os
import re
from pathlib import Path

from PIL import Image, ImageOps

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
FRONT = re.compile(r"front|forside", re.I)
# Names that point at another part of the sleeve.
OTHER = re.compile(r"back|bak|inlay|inside|inner|tray|cd\b|[-_ ]cd[-_. ]|disc|label|booklet", re.I)
COMBINED = re.compile(r"front.*(og|and|&|\+).*ba(c)?k", re.I)
MAX_BYTES = 30 * 1024 * 1024
MAX_SIDE = 1600


def _images(folder: Path) -> list[Path]:
    """Picture files directly in a folder (hidden ones left out); [] when it cannot be read."""
    try:
        return [p for p in folder.iterdir()
                if p.is_file() and p.suffix.lower() in IMAGE_EXT and not p.name.startswith(".")]
    except OSError:
        return []


def front_scan(folder: Path) -> Path | None:
    """The sleeve-front scan in a folder, or None. A front-only scan beats a
    combined front-and-back one; plain cover.jpg is handled by covers.py."""
    fronts, combined = [], []
    for p in _images(folder):
        stem = p.stem
        if stem.lower() in ("cover", "folder"):  # the folder's current cover, not a scan
            continue
        if COMBINED.search(stem):
            combined.append(p)
        elif FRONT.search(stem) and not OTHER.search(stem):
            fronts.append(p)
    pick = fronts or combined
    return max(pick, key=lambda p: p.stat().st_size) if pick else None


def is_combined(path: Path) -> bool:
    """Whether the file name says one scan holds both front and back ("Front og Backcover")."""
    return bool(COMBINED.search(path.stem))


def to_jpeg(data: bytes, combined: bool = False) -> bytes:
    """Any picture -> JPEG bytes. `combined`: a wide back+front scan; keep the
    right half (the front). Raises ValueError for something that is not a picture."""
    if len(data) > MAX_BYTES:
        raise ValueError("The picture is too large (max 30 MB).")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:  # Pillow raises several types for bad input
        raise ValueError("That file is not a picture.") from e
    img = ImageOps.exif_transpose(img).convert("RGB")
    if combined:
        img = _front_of_combined(img)
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def _content_runs(fill: list[float], min_gap: int) -> list[tuple[int, int]]:
    """Spans of rows (or columns) with ink, split at blank gaps of at least `min_gap`."""
    runs, start, blank = [], None, 0
    for i, f in enumerate(fill + [0.0] * min_gap):
        if f > 0.01:
            if start is None:
                start = i
            blank = 0
        elif start is not None:
            blank += 1
            if blank >= min_gap:
                runs.append((start, i - blank + 1))
                start, blank = None, 0
    return runs


def _ink(gray: Image.Image, axis: str) -> list[float]:
    """Share of non-white pixels per row (axis "y") or column (axis "x")."""
    w, h = gray.size
    px = gray.load()
    if axis == "y":
        return [sum(px[x, y] < 225 for x in range(w)) / w for y in range(h)]
    return [sum(px[x, y] < 225 for y in range(h)) / h for x in range(w)]


def _front_of_combined(img: Image.Image) -> Image.Image:
    """Cut the front out of one scan holding front and back. Tall scans have the
    front on top, wide ones on the right; white gaps separate the parts. Falls
    back to the whole picture when no clear part is found."""
    w, h = img.size
    scale = max(1, max(w, h) // 400)
    gray = img.convert("L").resize((max(1, w // scale), max(1, h // scale)))
    gw, gh = gray.size
    tall = h >= w
    runs = _content_runs(_ink(gray, "y" if tall else "x"), min_gap=3)
    runs = [r for r in runs if r[1] - r[0] > (gh if tall else gw) * 0.15]
    if len(runs) < 2:
        # No white gap (dark borders, or the parts touch). A CD front is about
        # 120 mm square and the back inlay 151 x 118 mm, so in a stacked scan the
        # front is the top half; side by side it is the right ~45 %.
        if tall and 1.4 < h / w < 1.8:
            return img.crop((0, 0, w, round(h * 0.505)))
        if not tall and 1.4 < w / h < 2.4:
            return img.crop((round(w * 0.55), 0, w, h))
        return img
    a, b = runs[0] if tall else runs[-1]
    box = (0, a, gw, b) if tall else (a, 0, b, gh)
    part = gray.crop(box)
    across = _content_runs(_ink(part, "x" if tall else "y"), min_gap=3)
    if across:
        c0, c1 = across[0][0], across[-1][1]
        box = (c0, a, c1, b) if tall else (a, c0, b, c1)
    return img.crop(tuple(v * scale for v in box))


def save_cover(folder: Path, data: bytes, combined: bool = False) -> None:
    """Write `data` (any picture) as folder/cover.jpg, atomically."""
    jpeg = to_jpeg(data, combined)
    tmp = folder / ".cover.jpg.tmp"
    tmp.write_bytes(jpeg)
    os.replace(tmp, folder / "cover.jpg")


def use_front_scan(folder: Path) -> str | None:
    """Make cover.jpg from the folder's own sleeve scan; returns its name or None."""
    scan = front_scan(folder)
    if not scan:
        return None
    save_cover(folder, scan.read_bytes(), is_combined(scan))
    return scan.name
