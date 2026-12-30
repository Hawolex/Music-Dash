"""Password hashing with scrypt from the standard library.

A stored hash looks like "scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>", so the
cost parameters travel with the hash and can be raised later without breaking
old passwords. Comparison is constant-time.
"""
import base64
import hashlib
import hmac
import secrets

# Cost: 2^14 iterations, 8-byte blocks, 1 thread = ~16 MiB and a few tens of ms.
N, R, P = 2 ** 14, 8, 1
SALT_BYTES = 16
KEY_BYTES = 32
MIN_LENGTH = 10


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """The scrypt key (KEY_BYTES long) of a password for this salt and these cost parameters.

    `maxmem` caps the memory the parameters of a stored hash can ask for.
    """
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=128 * 1024 * 1024,
                          dklen=KEY_BYTES)


def hash_password(password: str) -> str:
    """The stored form of a new password."""
    salt = secrets.token_bytes(SALT_BYTES)
    key = _derive(password, salt, N, R, P)
    return "$".join(("scrypt", str(N), str(R), str(P),
                     base64.b64encode(salt).decode("ascii"), base64.b64encode(key).decode("ascii")))


def verify_password(password: str, stored: str | None) -> bool:
    """True when `password` is the one behind `stored`; False for anything malformed."""
    if not stored or not password:
        return False
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            return False
        want = base64.b64decode(key)
        got = _derive(password, base64.b64decode(salt), int(n), int(r), int(p))
    except (ValueError, TypeError, OverflowError):
        return False
    return hmac.compare_digest(got, want)


# A hash of a throw-away password, so a login attempt for an unknown user takes
# as long as one for a known user with a wrong password.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
