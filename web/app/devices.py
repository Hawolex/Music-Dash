"""iPods and who owns them.

An iPod is known by its FireWire GUID, which the iPod page reads from the
device. The name given here is what the pages show, so with several iPods one
can say which songs and playlists go to which one.

Every iPod belongs to one user, and users do not see each other's iPods:

- the list holds my iPods only (an admin sees all of them, with the owner);
- an iPod seen for the first time, or one without an owner, is given to the
  user who plugs it in;
- an iPod that belongs to somebody else is refused (403): it cannot be
  registered, renamed, forgotten or synced from my login. Its owner hands it
  over by setting the owner to nobody; an admin can give it to anybody.

User accounts themselves are managed in usersapi.py.

Which model an iPod is comes from what it reports about itself (its order
number, or the end of its serial number), looked up in the model tables
(ipodmodels.py). An iPod that reports nothing in its files is identified in
steps: its USB product id gives the generation, and the user chooses colour
and size from the pictures, or types the serial number from its back. Each
device in the list carries the result: type, generation, colour, size, Apple's
A number and the picture that shows it.

  GET    /api/ipod/devices          {devices: [...], users: [{id, name}]}
  GET    /api/ipod/models           {tiles: [...]}: every iPod model, to choose from
  POST   /api/ipod/devices/{guid}   {name?, user_id?, drive?, tracks?, model_num?, serial?, usb_product?,
                                     order_number?, lookup?, size_bytes?}: register (first sight) or update
  DELETE /api/ipod/devices/{guid}   forget a device (its playlist targeting goes with it)
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_user
from .db import fetch_all, fetch_one, write_tx
from .ipod import hash58
from .ipodmodels import USB_PRODUCTS, clean, identify, image_for, known_model, look_up, tiles, usb_generation
from .guards import Nothing, json_only

router = APIRouter()

# `model_type` is NULL when the iPod is not identified; `generation_key` picks the picture.
# With `order_number` NULL and `model_type` set, only the generation is known (from USB).
DEVICES_SQL = """SELECT d.guid, d.name, d.user_id, u.name AS "user", d.drive, d.tracks, d.first_seen, d.last_seen,
                        d.model_num, d.order_number, d.usb_product, d.size_bytes, g.key AS generation_key, g.type AS model_type,
                        g.generation, g.name AS generation_name, m.color, m.capacity_gb::float AS capacity_gb,
                        g.a_number, g.ipod
                 FROM ipod_devices d LEFT JOIN users u ON u.id = d.user_id
                 LEFT JOIN ipod_models m ON m.order_number = d.order_number
                 LEFT JOIN ipod_generations g ON g.key = coalesce(m.generation, d.generation)"""

NOT_YOURS = ("This iPod is registered to another user. They can release it on their iPod page "
             "(Owner: Nobody), or an admin can hand it over.")


def normal_guid(text: str) -> str:
    """The GUID as the database stores it; 400 when it is not one."""
    try:
        return hash58.normal_guid(text)
    except ValueError:
        raise HTTPException(400, "The FireWire GUID must be 16 hex digits.")


def with_image(device: dict | None) -> dict | None:
    """A device row with `image` added: the picture of its model, or None for
    an iPod that is not identified or has no drawing (ipodmodels.image_for)."""
    if device:
        device["image"] = image_for(device.get("generation_key"), device.get("color"))
    return device


def default_name(guid: str) -> str:
    """What a never-named iPod is called: "iPod 0820"."""
    return f"iPod {guid[-4:]}"


def may_use(device: dict | None, user: dict) -> bool:
    """Whether the user may work on this iPod row.

    Unknown iPods and iPods without an owner are free for anybody; otherwise
    only the owner and admins.
    """
    return (not device or device["user_id"] is None or device["user_id"] == user["id"]
            or bool(user.get("is_admin")))


def require_access(guid: str, user: dict) -> str:
    """The normalised GUID, or 403 when that iPod belongs to another user.

    Called by everything that works on a connected iPod (register here, the
    sync, repair and artwork writers), so one user cannot sync another's iPod.
    """
    guid = normal_guid(guid)
    device = fetch_one("SELECT user_id FROM ipod_devices WHERE guid = %(g)s", {"g": guid})
    if not may_use(device, user):
        raise HTTPException(403, NOT_YOURS)
    return guid


def require_owned(guid: str, user: dict) -> str:
    """The normalised GUID of an iPod in my list (an admin: any known iPod), else 404.

    For aiming playlists and queued songs at an iPod: unlike require_access,
    the iPod must be known and mine. Somebody else's is reported as unknown,
    so a GUID cannot be probed.
    """
    guid = normal_guid(guid)
    device = fetch_one("SELECT user_id FROM ipod_devices WHERE guid = %(g)s", {"g": guid})
    if not device or not (device["user_id"] == user["id"] or user.get("is_admin")):
        raise HTTPException(404, f"No iPod with GUID {guid} is known here.")
    return guid


class DevicePatch(BaseModel):
    """Body of POST /api/ipod/devices/{guid}; every field is optional."""
    name: str | None = Field(default=None, max_length=80)
    user_id: int | None = Field(default=None, ge=1, le=2**31 - 1)   # null = nobody (only when the field is sent)
    drive: str | None = Field(default=None, max_length=80)
    tracks: int | None = Field(default=None, ge=0, le=10**6)   # a full 160 GB iPod holds about 40,000
    model_num: str | None = Field(default=None, max_length=40)   # ModelNumStr from Device/SysInfo
    serial: str | None = Field(default=None, max_length=40)      # used for the lookup only, never stored
    usb_product: int | None = Field(default=None, ge=0, le=0xFFFF)   # the iPod's USB product id, read by the browser
    order_number: str | None = Field(default=None, max_length=24)    # the model the user chose from the pictures
    lookup: str | None = Field(default=None, max_length=40)      # a serial or model number typed by hand; never stored
    size_bytes: int | None = Field(default=None, ge=10**6, le=10**14)   # usable size; null = from the model (only when sent)


def owners_for(user: dict) -> list[dict]:
    """Who the user may give an iPod to: everybody for an admin, else only themselves."""
    if user.get("is_admin"):
        return fetch_all("SELECT id, name FROM users ORDER BY id")
    return [{"id": user["id"], "name": user["name"]}]


@router.get("/api/ipod/devices")
def list_devices(user: dict = Depends(require_user)):
    """My iPods (an admin: every iPod), most recently seen first, and the possible owners."""
    if user.get("is_admin"):
        rows = fetch_all(f"{DEVICES_SQL} ORDER BY d.last_seen DESC")
    else:
        rows = fetch_all(f"{DEVICES_SQL} WHERE d.user_id = %(uid)s ORDER BY d.last_seen DESC", {"uid": user["id"]})
    return {"devices": [with_image(r) for r in rows], "users": owners_for(user)}


@router.get("/api/ipod/models")
def list_models(user: dict = Depends(require_user)):
    """Every iPod model there is to choose from, as tiles by type and generation
    (ipodmodels.tiles), for an iPod that does not say which model it is."""
    return {"tiles": tiles()}


def _chosen_model(body: DevicePatch) -> str | None:
    """The order number the user chose (`order_number`) or typed their way to
    (`lookup`); None when neither was sent, 400 when no iPod model matches."""
    if body.order_number is not None:
        chosen = known_model(body.order_number)
        if not chosen:
            raise HTTPException(400, "No iPod model has that order number.")
        return chosen
    if body.lookup is not None:
        chosen = look_up(body.lookup)
        if not chosen:
            raise HTTPException(400, "No iPod model has that model number or serial number. A model number looks like "
                                     "MB261LL/A; the serial number is engraved on the back of the iPod.")
        return chosen
    return None


@router.post("/api/ipod/devices/{guid}")
def register(guid: str, body: DevicePatch, request: Request, user: dict = Depends(require_user)):
    """Register or update an iPod of mine.

    Called by the iPod page after each read (drive, tracks, and what the iPod
    reports about its model), by Rename (name) and by the owner menu (user_id;
    null = nobody). A first sighting gets a default name and me as owner; so
    does an iPod that has no owner. Only an admin may give an iPod to another
    user.

    The model: `order_number` (chosen from the pictures) and `lookup` (a
    number typed by hand) set it, and 400 when no model matches. `model_num`
    and `serial` are what the iPod reports; they set the model when they
    resolve, and leave a model that is already known alone when they do not.
    `usb_product` gives the generation for an iPod whose model is not known.
    `size_bytes` is the usable size its owner set; null goes back to the model's.
    """
    json_only(request)
    guid = require_access(guid, user)
    sent = body.model_fields_set
    name = (body.name or "").strip()
    if "name" in sent and not name:
        raise HTTPException(400, "Give the iPod a name.")
    if body.user_id is not None and body.user_id != user["id"]:
        if not user.get("is_admin"):
            raise HTTPException(403, "Only an admin can give an iPod to another user.")
        if not fetch_one("SELECT 1 FROM users WHERE id = %(u)s", {"u": body.user_id}):
            raise HTTPException(404, "No such user.")
    chosen = _chosen_model(body)
    reported = bool(clean(body.model_num) or clean(body.serial))
    order_number = chosen or (identify(body.model_num, body.serial) if reported else None)
    usb_product = body.usb_product if body.usb_product in USB_PRODUCTS else None
    with write_tx() as conn:
        conn.execute(
            """INSERT INTO ipod_devices (guid, name, user_id, drive, tracks, model_num, order_number, usb_product, generation, size_bytes)
               VALUES (%(g)s, %(n)s, %(u)s, %(d)s, %(t)s, %(model)s, %(order)s, %(usb)s, %(generation)s, %(size)s)
               ON CONFLICT (guid) DO UPDATE SET
                 -- A chosen model clears what the iPod reported; a report that resolves
                 -- nothing does not replace the number of a model that is known.
                 model_num = CASE WHEN %(chosen)s THEN NULL
                                  WHEN %(reported)s AND (excluded.order_number IS NOT NULL OR ipod_devices.order_number IS NULL)
                                    THEN excluded.model_num
                                  ELSE ipod_devices.model_num END,
                 order_number = coalesce(excluded.order_number, ipod_devices.order_number),
                 usb_product = coalesce(excluded.usb_product, ipod_devices.usb_product),
                 generation = CASE WHEN excluded.usb_product IS NOT NULL THEN excluded.generation ELSE ipod_devices.generation END,
                 size_bytes = CASE WHEN %(set_size)s THEN excluded.size_bytes ELSE ipod_devices.size_bytes END,
                 name = CASE WHEN %(set_name)s THEN excluded.name ELSE ipod_devices.name END,
                 user_id = CASE WHEN %(set_user)s THEN excluded.user_id
                                ELSE coalesce(ipod_devices.user_id, excluded.user_id) END,
                 drive = coalesce(excluded.drive, ipod_devices.drive),
                 tracks = coalesce(excluded.tracks, ipod_devices.tracks),
                 last_seen = now()""",
            {"g": guid, "n": name or default_name(guid),
             "u": body.user_id if "user_id" in sent else user["id"],
             "d": body.drive, "t": body.tracks, "set_name": "name" in sent, "set_user": "user_id" in sent,
             "model": None if chosen else clean(body.model_num), "order": order_number,
             "chosen": bool(chosen), "reported": reported,
             "size": body.size_bytes, "set_size": "size_bytes" in sent,
             "usb": usb_product, "generation": usb_generation(usb_product)})
        return with_image(conn.execute(f"{DEVICES_SQL} WHERE d.guid = %(g)s", {"g": guid}).fetchone())


@router.delete("/api/ipod/devices/{guid}")
def forget(guid: str, request: Request, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Forget an iPod of mine. Songs queued for it go with it (ON DELETE CASCADE)."""
    json_only(request)
    guid = require_owned(guid, user)
    with write_tx() as conn:
        conn.execute("DELETE FROM ipod_devices WHERE guid = %(g)s", {"g": guid})
    return {"guid": guid, "deleted": True}
