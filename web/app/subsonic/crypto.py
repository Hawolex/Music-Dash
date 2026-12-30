"""Encrypt the generated app passwords at rest.

An app password has to be recoverable, because the Subsonic token scheme sends
md5(password + salt) and the server has to recompute it (unlike the web login
password, which is a one-way scrypt hash). So an app password is kept encrypted
with Fernet (AES-128-CBC + HMAC), not in the clear.

The key comes from MD_SECRET_KEY when it is set. Otherwise it is derived (HKDF)
from the web app's database password, which every install has, which is not
stored in the database (Postgres keeps only a verifier) and so is not in a
database dump either. Changing that password makes the stored app passwords
unreadable: their owners make new ones (the profile card says so).
"""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..config import SECRET_KEY

HKDF_INFO = b"music-dash app passwords"


def key_source() -> str | None:
    """Where the key comes from: "env" (MD_SECRET_KEY), "db-password" or None (neither is set)."""
    if SECRET_KEY:
        return "env"
    if os.environ.get("PGPASSWORD"):
        return "db-password"
    return None


def _fernet() -> Fernet | None:
    """A Fernet under the key from key_source(), or None when there is none."""
    source = key_source()
    if source == "env":
        raw = hashlib.sha256(SECRET_KEY.encode("utf-8")).digest()
    elif source == "db-password":
        raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=HKDF_INFO).derive(
            os.environ["PGPASSWORD"].encode("utf-8"))
    else:
        return None
    return Fernet(base64.urlsafe_b64encode(raw))


def available() -> bool:
    """Whether app passwords can be generated (there is a key)."""
    return key_source() is not None


def encrypt(secret: str) -> str | None:
    """The stored (encrypted) form of an app password, or None when there is no key."""
    f = _fernet()
    return f.encrypt(secret.encode("utf-8")).decode("ascii") if f else None


def decrypt(token: str | None) -> str | None:
    """The app password behind a stored value, or None when it is empty, the key is
    gone or the value does not decrypt (MD_SECRET_KEY or the database password changed)."""
    f = _fernet()
    if not f or not token:
        return None
    try:
        return f.decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
