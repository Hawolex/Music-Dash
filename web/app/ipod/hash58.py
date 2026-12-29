"""iTunesDB "hash58" checksum, required by iPod nano 3G/4G and iPod classic.

Without a valid checksum these iPods show an empty library. The key is derived
from the iPod's FireWire GUID (the 16-hex-digit USB serial number).

Ported from libgpod src/itdb_hash58.c:
  Copyright (C) 2007 Christophe Fergeau <teuf@gnome.org>, based on code by wtbw.
  BSD-style licence (3-clause): redistributions must retain this copyright notice,
  and the author's name may not be used to endorse derived products.
  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.
"""
import hashlib
import math

# Byte substitution tables from libgpod (they are the AES S-box and its inverse).
TABLE1 = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16")
TABLE2 = bytes.fromhex(
    "52096ad53036a538bf40a39e81f3d7fb7ce339829b2fff87348e4344c4dee9cb"
    "547b9432a6c2233dee4c950b42fac34e082ea16628d924b2765ba2496d8bd125"
    "72f8f66486689816d4a45ccc5d65b6926c704850fdedb9da5e154657a78d9d84"
    "90d8ab008cbcd30af7e45805b8b34506d02c1e8fca3f0f02c1afbd0301138a6b"
    "3a9111414f67dcea97f2cfcef0b4e67396ac7422e7ad3585e2f937e81c75df6e"
    "47f11a711d29c5896fb7620eaa18be1bfc563e4bc6d279209adbc0fe78cd5af4"
    "1fdda8338807c731b11210592780ec5f60517fa919b54a0d2de57a9f93c99cef"
    "a0e03b4dae2af5b0c8ebbb3c83539961172b047eba77d626e169146355210c7d")
FIXED = bytes([0x67, 0x23, 0xFE, 0x30, 0x45, 0x33, 0xF8, 0x90, 0x99,
               0x21, 0x07, 0xC1, 0xD0, 0x12, 0xB2, 0xA1, 0x07, 0x81])

# Offsets inside the mhbd header.
DB_ID, DB_ID_LEN = 0x18, 8
HASHING_SCHEME = 0x30
UNK_32, UNK_32_LEN = 0x32, 20
HASH58, HASH58_LEN = 0x58, 20
SCHEME_HASH58 = 1


def _lcm(a: int, b: int) -> int:
    """Least common multiple of a and b; 1 when either is 0."""
    return 1 if a == 0 or b == 0 else a * b // math.gcd(a, b)


def _key(firewire_id: bytes) -> bytes:
    """The HMAC key of one iPod, 64 bytes: SHA-1 of the FIXED bytes plus 16 bytes
    made from the FireWire GUID (the LCM of each of its four byte pairs, run
    through the two tables), zero-padded to the SHA-1 block size."""
    y = bytearray(16)
    for i in range(4):
        cur = _lcm(firewire_id[i * 2], firewire_id[i * 2 + 1])
        hi, lo = (cur >> 8) & 0xFF, cur & 0xFF
        y[i * 4:i * 4 + 4] = bytes([TABLE1[hi], TABLE2[hi], TABLE1[lo], TABLE2[lo]])
    return hashlib.sha1(FIXED + bytes(y)).digest().ljust(64, b"\0")


def compute(firewire_id: bytes, data: bytes) -> bytes:
    """HMAC-SHA1 of the database (with the hash fields zeroed) under the device key."""
    key = _key(firewire_id)
    inner = hashlib.sha1(bytes(k ^ 0x36 for k in key) + data).digest()
    return hashlib.sha1(bytes(k ^ 0x5C for k in key) + inner).digest()


def parse_guid(text: str) -> bytes:
    """'000A27001A3E0820' or '0x000A27001A3E0820' -> 8 bytes."""
    text = text.strip().lower().removeprefix("0x")
    if len(text) != 16:
        raise ValueError("FireWire GUID must be 16 hex digits")
    return bytes.fromhex(text)


def normal_guid(text: str) -> str:
    """The GUID written the one way it is stored and compared: 16 upper-case hex digits."""
    return parse_guid(text).hex().upper()


def sign(db: bytearray, firewire_id: bytes) -> None:
    """Write a fresh hash58 into the mhbd header of `db` (in place)."""
    saved_id = bytes(db[DB_ID:DB_ID + DB_ID_LEN])
    saved_32 = bytes(db[UNK_32:UNK_32 + UNK_32_LEN])
    db[DB_ID:DB_ID + DB_ID_LEN] = bytes(DB_ID_LEN)
    db[UNK_32:UNK_32 + UNK_32_LEN] = bytes(UNK_32_LEN)
    db[HASH58:HASH58 + HASH58_LEN] = bytes(HASH58_LEN)
    db[HASHING_SCHEME:HASHING_SCHEME + 2] = SCHEME_HASH58.to_bytes(2, "little")
    digest = compute(firewire_id, bytes(db))
    db[HASH58:HASH58 + HASH58_LEN] = digest
    db[DB_ID:DB_ID + DB_ID_LEN] = saved_id
    db[UNK_32:UNK_32 + UNK_32_LEN] = saved_32


def verify(db: bytes, firewire_id: bytes) -> bool:
    """True when the hash58 stored in `db` is the one sign() would write for this FireWire GUID."""
    copy = bytearray(db)
    sign(copy, firewire_id)
    return copy[HASH58:HASH58 + HASH58_LEN] == db[HASH58:HASH58 + HASH58_LEN]
