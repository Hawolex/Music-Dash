"""Who is calling the Subsonic API, and the app passwords that let them.

A Subsonic client signs in on every request, not with a cookie. It sends the
user name plus one of:

  * apiKey   — the app password as an OpenSubsonic API key;
  * t + s    — token md5(password + salt) with the salt, the default of most
               clients (Substreamer included);
  * p        — the password itself ("enc:" + hex, or plain).

The token scheme needs the server to recompute md5(password + salt), so it only
works against a generated app password (kept recoverable, see crypto.py). The
plain-password scheme also verifies against the web login password (one-way
scrypt), so a user without single sign-on can use their normal password and
"Legacy/plain" auth in the app. App passwords are generated here and never
double as the web password.
"""
import hashlib
import hmac
import secrets

from ..db import execute_write, fetch_all, fetch_one
from ..passwords import verify_password
from . import crypto

# Length of a generated app password, in url-safe characters.
_PW_CHARS = 20


def status(uid: int) -> dict:
    """For the profile page: whether app passwords can be generated here, and whether this user has one."""
    row = fetch_one("SELECT subsonic_pw IS NOT NULL AS has FROM users WHERE id = %(id)s", {"id": uid})
    return {"available": crypto.available(), "set": bool(row and row["has"])}


def set_app_password(uid: int) -> str:
    """Generate a new app password for a user, store it encrypted and return it once.

    Replaces any earlier one (apps using the old password must be set up again).
    Raises RuntimeError when MD_SECRET_KEY is unset, so there is no key to store it under.
    """
    secret = secrets.token_urlsafe(_PW_CHARS)[:_PW_CHARS]
    stored = crypto.encrypt(secret)
    if stored is None:
        raise RuntimeError("app passwords are turned off: set MD_SECRET_KEY")
    execute_write("UPDATE users SET subsonic_pw = %(p)s WHERE id = %(id)s", {"p": stored, "id": uid})
    return secret


def clear_app_password(uid: int) -> None:
    """Remove a user's app password (apps using it stop working)."""
    execute_write("UPDATE users SET subsonic_pw = NULL WHERE id = %(id)s", {"id": uid})


def _decode_plain(p: str) -> str | None:
    """A Subsonic `p` password: "enc:<hex>" hex-decoded, or the plain value as it is. None when the hex is bad."""
    if p.startswith("enc:"):
        try:
            return bytes.fromhex(p[4:]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
    return p


def _token_ok(app_secret: str | None, token: str, salt: str) -> bool:
    """Whether md5(app_secret + salt) equals the token the client sent (constant-time)."""
    if not app_secret or not token or not salt:
        return False
    want = hashlib.md5((app_secret + salt).encode("utf-8")).hexdigest()
    return hmac.compare_digest(want, token.lower())


def _password_ok(row: dict, app_secret: str | None, candidate: str) -> bool:
    """Whether a plain password matches the user's app password or their web login password."""
    if app_secret and hmac.compare_digest(app_secret, candidate):
        return True
    return verify_password(candidate, row.get("password_hash"))


def _public(row: dict) -> dict:
    """Only the fields the API handlers need from a user row."""
    return {"id": row["id"], "name": row["name"], "is_admin": bool(row["is_admin"])}


def _by_api_key(key: str) -> dict | None:
    """The user whose app password equals this API key, or None. Scans the few users with one."""
    for row in fetch_all("SELECT id, name, is_admin, subsonic_pw FROM users WHERE subsonic_pw IS NOT NULL"):
        secret = crypto.decrypt(row["subsonic_pw"])
        if secret and hmac.compare_digest(secret, key):
            return _public(row)
    return None


def authenticate(params) -> dict | None:
    """The user behind a Subsonic request's credentials, or None when they do not check out.

    `params` is the request's query mapping (u, p, t, s, apiKey). An API key
    without a user name is matched across users; every other scheme needs `u`.
    """
    api_key = params.get("apiKey")
    name = (params.get("u") or "").strip()
    if api_key and not name:
        return _by_api_key(api_key)
    if not name:
        return None
    row = fetch_one(
        "SELECT id, name, is_admin, password_hash, subsonic_pw FROM users WHERE lower(name) = lower(%(n)s)",
        {"n": name})
    if not row:
        return None
    app_secret = crypto.decrypt(row["subsonic_pw"])
    if api_key:
        return _public(row) if app_secret and hmac.compare_digest(app_secret, api_key) else None
    token, salt, p = params.get("t"), params.get("s"), params.get("p")
    if token and salt:
        return _public(row) if _token_ok(app_secret, token, salt) else None
    if p is not None:
        candidate = _decode_plain(p)
        return _public(row) if candidate is not None and _password_ok(row, app_secret, candidate) else None
    return None
