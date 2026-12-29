"""Which iPod model a connected iPod is, and which picture shows it.

Identification uses the lookup tables filled from libgpod's model table
(db/sql/ipod_models.sql): an iPod reports its order number as `ModelNumStr` in
Device/SysInfo, and the end of its serial number gives the order number too.
The order number says type, generation, colour and size. Apple's A number is
never used to tell models apart: Classic 6 and 7 share one, as do both Minis.

Most iPods from the classic and the third nano on leave that file empty, and
their serial number is in no file at all: iTunes asks the device for it. For
those there are two more sources. The iPod's USB product id, which the
browser can read, gives the generation (USB_PRODUCTS). Colour and size are
then chosen by the user from the pictures (tiles), or found from a serial or
model number typed by hand (look_up).

The pictures are the files in static/img/ipods. Which picture a model gets is
written out in IMAGES below: one default per generation and one per colour
that has its own drawing. A name that has no file is never handed out.
"""

import re

from .config import STATIC_DIR
from .db import fetch_all, fetch_one

IMAGE_DIR = STATIC_DIR / "img" / "ipods"

# What an iPod may report: letters and digits only, so nothing else reaches a query.
_REPORTED = re.compile(r"[A-Za-z0-9]{1,24}")


def _colours(prefix: str, *colours: str) -> dict[str, str]:
    """{"Blue": "nano-2-blue", ...}: the picture of each colour of one design."""
    return {c: f"{prefix}-{re.sub(r'[^a-z0-9]+', '-', c.lower())}" for c in colours}


_VIDEO = ("video-5-white", _colours("video-5", "White", "Black", "U2"))
_CLASSIC_6 = ("classic-6-silver", _colours("classic-6", "Silver", "Black"))

# generation key (ipod_generations.key) -> (default picture, {colour: picture}).
# The default is the plainest colour there is a drawing of. Generations that
# are not listed (iPhones, the iPad, phones) get no picture.
IMAGES: dict[str, tuple[str, dict[str, str]]] = {
    "ipod_1": ("classic-1", {}),
    "ipod_2": ("classic-2", {}),
    "ipod_3": ("classic-3", {}),
    "ipod_4": ("classic-4", {}),
    "photo": ("photo", {}),
    "video_1": _VIDEO,
    "video_2": _VIDEO,
    "classic_1": _CLASSIC_6,
    "classic_2": _CLASSIC_6,
    "classic_3": ("classic-7-silver", _colours("classic-7", "Silver", "Black")),
    "mini_1": ("mini-1-silver", _colours("mini-1", "Silver", "Blue", "Pink", "Green", "Gold")),
    "mini_2": ("mini-2-silver", _colours("mini-2", "Silver", "Blue", "Pink", "Green")),
    "nano_1": ("nano-1-white", _colours("nano-1", "White", "Black")),
    "nano_2": ("nano-2-silver", _colours("nano-2", "Silver", "Black", "Blue", "Green", "Pink", "Red")),
    "nano_3": ("nano-3-silver", _colours("nano-3", "Silver", "Black", "Blue", "Green", "Red")),
    "nano_4": ("nano-4-silver", _colours("nano-4", "Silver", "Black", "Blue", "Green", "Orange", "Pink", "Purple", "Red", "Yellow")),
    "nano_5": ("nano-5-silver", _colours("nano-5", "Silver", "Blue", "Green", "Pink", "Red")),
    "nano_6": ("nano-6-silver", _colours("nano-6", "Silver", "Black", "Orange", "Pink")),
    "nano_7": ("nano-7-silver", _colours("nano-7", "Silver", "Slate", "Blue", "Purple", "Pink", "Yellow")),
    "shuffle_1": ("shuffle-1", {}),
    "shuffle_2": ("shuffle-2-silver", _colours("shuffle-2", "Silver", "Blue", "Green", "Pink")),
    "shuffle_3": ("shuffle-3-silver", _colours("shuffle-3", "Silver")),
    "shuffle_4": ("shuffle-4-silver", _colours("shuffle-4", "Silver", "Blue", "Pink")),
    "touch_1": ("touch-1", {}),
    "touch_2": ("touch-2", {}),
    "touch_3": ("touch-3", {}),
    "touch_4": ("touch-4-black", _colours("touch-4", "Black", "White")),
    "touch_5": ("touch-5-white-silver", _colours("touch-5", "White & Silver", "Black & Slate", "Blue", "Pink", "Yellow")),
    "touch_5_a1509": ("touch-5-black-slate", {}),
    "touch_6": ("touch-6-silver", _colours("touch-6", "Silver", "Space Gray", "Gold", "Pink")),
    "touch_7": ("touch-7-silver", _colours("touch-7", "Silver", "Space Gray", "Blue", "Pink")),
}


# USB product id (vendor 05ac, Apple) of an iPod in disk mode -> the generations
# that use it. Three ids are shared: both Minis, both Videos, every Classic.
# Origin: the USB ID list of linux-usb.org (usb.ids, version 2026.12.25),
# licensed GPL-2.0-or-later or BSD-3-Clause. Left out: 1202 ("iPod 2G", a model
# that has no USB port), the firmware-update modes, and the Touch (no disk mode).
USB_PRODUCTS: dict[int, tuple[str, ...]] = {
    0x1201: ("ipod_3",),
    0x1203: ("ipod_4",),
    0x1204: ("photo",),
    0x1205: ("mini_1", "mini_2"),
    0x1209: ("video_1", "video_2"),
    0x120A: ("nano_1",),
    0x1260: ("nano_2",),
    0x1261: ("classic_1", "classic_2", "classic_3"),
    0x1262: ("nano_3",),
    0x1263: ("nano_4",),
    0x1265: ("nano_5",),
    0x1266: ("nano_6",),
    0x1267: ("nano_7",),
    0x1300: ("shuffle_1",),
    0x1301: ("shuffle_2",),
    0x1302: ("shuffle_3",),
    0x1303: ("shuffle_4",),
}


def _png_size(path) -> tuple[int, int] | None:
    """(width, height) from a PNG's header; None when the file is no PNG."""
    with open(path, "rb") as f:
        head = f.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def _available() -> dict[str, tuple[int, int]]:
    """{picture name: (width, height)} of the pictures that are really there."""
    found = {}
    if IMAGE_DIR.is_dir():
        for path in IMAGE_DIR.glob("*.png"):
            size = _png_size(path)
            if size:
                found[path.stem] = size
    return found


AVAILABLE = _available()


def image_for(generation_key: str | None, colour: str | None) -> dict | None:
    """The picture of a model: {"name", "width", "height", "exact"}.

    `exact` is False when the colour has no drawing of its own and the
    generation's default stands in. None when the generation has no picture
    (unknown model, or the file is missing): the page then shows its general
    iPod drawing.
    """
    entry = IMAGES.get(generation_key or "")
    if not entry:
        return None
    default, by_colour = entry
    name = by_colour.get(colour or "")
    exact = name in AVAILABLE
    if not exact:
        name = default
    if name not in AVAILABLE:
        return None
    width, height = AVAILABLE[name]
    return {"name": name, "width": width, "height": height, "exact": exact}


def clean(reported: str | None) -> str | None:
    """A model or serial number as the iPod reported it, or None when it is
    empty or holds anything but letters and digits."""
    text = (reported or "").strip()
    return text if _REPORTED.fullmatch(text) else None


def identify(model_num: str | None, serial: str | None) -> str | None:
    """The order number (ipod_models.order_number) of an iPod, or None.

    `model_num` is ModelNumStr as the iPod has it ("MB261", "xB261"): without
    its first character when that is a letter, which is libgpod's rule. When
    that gives nothing, the end of the serial number is tried: its last four
    characters, then its last three. Two serial endings belong to two models
    each (see ipod_models.sql); those two models look alike, and the first by
    order number is taken.
    """
    model_num, serial = clean(model_num), clean(serial)
    if model_num:
        key = model_num[1:] if model_num[0].isalpha() else model_num
        # As reported first ("mobile1" is in lower case), then in upper case,
        # then without a region code that some tools append ("B261LL"), and
        # last the whole number, for one written without its first letter ("B261").
        for candidate in dict.fromkeys((key, key.upper(), key.upper()[:4], model_num.upper())):
            if candidate and fetch_one("SELECT 1 FROM ipod_models WHERE order_number = %(k)s", {"k": candidate}):
                return candidate
    if serial and len(serial) >= 3:
        row = fetch_one(
            """SELECT order_number FROM ipod_serials
               WHERE suffix IN (right(%(s)s, 4), right(%(s)s, 3))
               ORDER BY length(suffix) DESC, order_number LIMIT 1""", {"s": serial.upper()})
        if row:
            return row["order_number"]
    return None


def usb_generation(product: int | None) -> str | None:
    """The generation key a USB product id stands for, or None.

    None too when the id is shared by generations that are told apart in the
    list (Mini 1 and 2, Classic 6 and 7): the id then only narrows the choice.
    The two Videos count as one, they are both "5th generation".
    """
    keys = USB_PRODUCTS.get(product or 0, ())
    if not keys:
        return None
    rows = fetch_all("SELECT type, generation FROM ipod_generations WHERE key = ANY(%(k)s)", {"k": list(keys)})
    same = {(r["type"], r["generation"]) for r in rows}
    return keys[0] if len(rows) == len(keys) and len(same) == 1 else None


def known_model(order_number: str | None) -> str | None:
    """The order number when it is a model of an iPod in the list, else None."""
    order_number = clean(order_number)
    if order_number and fetch_one(
            """SELECT 1 FROM ipod_models m JOIN ipod_generations g ON g.key = m.generation
               WHERE m.order_number = %(o)s AND g.ipod""", {"o": order_number}):
        return order_number
    return None


def look_up(typed: str | None) -> str | None:
    """The order number for what somebody typed: a model number ("MB261LL/A",
    as the iPod shows it under Settings, About) or a serial number (engraved
    on its back). Only a text of eight characters or more is tried as a serial
    number, so a mistyped model number does not match some serial ending.
    """
    text = clean((typed or "").strip().split("/")[0])
    if not text:
        return None
    return identify(text, None) or (identify(None, text) if len(text) >= 8 else None)


_tiles: list[dict] | None = None   # filled at the first call; the tables only change with a deploy


def tiles() -> list[dict]:
    """Every iPod there is to choose from, for the picker of an iPod that does
    not say which model it is.

    One tile per type and generation number, in the order of IMAGES: {type,
    generation, keys, usb_products, disk_mode, image, models}. `disk_mode` is
    False for the Touch, which has no drive to open and so is never connected
    here. `models` holds each colour and size once ({order_number, color,
    capacity_gb, image}); order numbers that only differ by sales region or
    bundle are left out.
    """
    global _tiles
    if _tiles is not None:
        return _tiles
    rows = fetch_all(
        """SELECT g.key, g.type, g.generation, m.order_number, m.color, m.capacity_gb::float AS capacity_gb
           FROM ipod_generations g JOIN ipod_models m ON m.generation = g.key
           WHERE g.ipod ORDER BY m.color NULLS FIRST, m.capacity_gb, m.order_number""")
    order = {key: n for n, key in enumerate(IMAGES)}
    found: dict[tuple, dict] = {}
    for r in sorted(rows, key=lambda r: order.get(r["key"], len(order))):
        tile = found.setdefault((r["type"], r["generation"]), {
            "type": r["type"], "generation": r["generation"], "keys": [], "usb_products": [],
            "disk_mode": not r["key"].startswith("touch"),
            "image": image_for(r["key"], None), "models": [], "_seen": set()})
        if r["key"] not in tile["keys"]:
            tile["keys"].append(r["key"])
            tile["usb_products"] += [p for p, keys in USB_PRODUCTS.items() if r["key"] in keys and p not in tile["usb_products"]]
        variant = (r["color"], r["capacity_gb"])
        if variant not in tile["_seen"]:
            tile["_seen"].add(variant)
            tile["models"].append({"order_number": r["order_number"], "color": r["color"],
                                   "capacity_gb": r["capacity_gb"], "image": image_for(r["key"], r["color"])})
    for tile in found.values():
        del tile["_seen"]
    _tiles = list(found.values())
    return _tiles
