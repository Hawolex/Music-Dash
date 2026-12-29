"""Encrypt the generated app passwords at rest.

An app password has to be recoverable, because the Subsonic token scheme sends
md5(password + salt) and the server has to recompute it (unlike the web login
password, which is a one-way scrypt hash). So an app password is kept encrypted
with Fernet (AES-128-CBC + HMAC) under a key derived from MD_SECRET_KEY, not in
the clear. Without MD_SECRET_KEY there is no key, and generating app passwords
is turned off.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from ..config import SECRET_KEY


def _fernet() -> Fernet | None:
    """A Fernet built from MD_SECRET_KEY (any string, hashed to a 32-byte key), or None when it is unset."""
    if not SECRET_KEY:
        return None
    key = base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode("utf-8")).digest())
    return Fernet(key)


def available() -> bool:
    """Whether app passwords can be generated (MD_SECRET_KEY is set)."""
    return bool(SECRET_KEY)


def encrypt(secret: str) -> str | None:
    """The stored (encrypted) form of an app password, or None when there is no key."""
    f = _fernet()
    return f.encrypt(secret.encode("utf-8")).decode("ascii") if f else None


def decrypt(token: str | None) -> str | None:
    """The app password behind a stored value, or None when it is empty, the key is
    gone or the value does not decrypt (a changed MD_SECRET_KEY)."""
    f = _fernet()
    if not f or not token:
        return None
    try:
        return f.decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
