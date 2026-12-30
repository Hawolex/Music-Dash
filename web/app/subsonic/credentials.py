"""Who is calling the Subsonic API, and the app passwords that let them.

A Subsonic client signs in on every request, not with a cookie. It sends the
user name plus one of:

  * apiKey   — the app password as an OpenSubsonic API key;
  * t + s    — token md5(password + salt) with the salt, the default of most
               clients (Substreamer included);
  * p        — the password itself ("enc:" + hex, or plain).

Every scheme checks against the user's generated app password only (kept
recoverable, see crypto.py, so the token scheme can recompute md5(password + salt)).
The web login password never works here: a person's own password can be guessed
through an API that answers every request, a random app password cannot; and with
the plain scheme it would travel in the URL and end up in proxy logs. App passwords are generated here and never double
as the web password.

When an app password is replaced or removed, the old one is kept (encrypted, the
last OLD_KEEP per user for OLD_DAYS). A music app that still signs in with it
is not guessing: old_password_user() recognises it, so the router answers "use
the new password" without counting it towards the login lock, and remembers the
app (`c`) for the profile page. Without that, one forgotten app on a phone locked
its owner out of every app and the web site within a second.
"""
import hashlib
import hmac
import secrets

from ..db import execute_write, fetch_all, fetch_one, write_tx
from . import crypto

# Length of a generated app password, in url-safe characters.
_PW_CHARS = 20
# Old app passwords kept per user, and for how long after they were replaced.
OLD_KEEP = 3
OLD_DAYS = 90
# An app with an old password gets its last_at moved at most this often
# (seconds): an app syncing its library sends hundreds of calls a minute, and an
# unchanged row is not rewritten. Kept in the database, so both workers agree.
_NOTE_EVERY = 30


def status(uid: int) -> dict:
    """For the profile page: whether app passwords can be generated here, and whether this user has one."""
    row = fetch_one("SELECT subsonic_pw FROM users WHERE id = %(id)s", {"id": uid})
    stored = row["subsonic_pw"] if row else None
    # A stored one that no longer decrypts (the key changed) is reported as stale, not as set.
    works = bool(stored) and crypto.decrypt(stored) is not None
    return {"available": crypto.available(), "set": works, "stale": bool(stored) and not works,
            "old_apps": stale_apps(uid)}


def set_app_password(uid: int) -> str:
    """Generate a new app password for a user, store it encrypted and return it once.

    Replaces any earlier one (apps using the old password must be set up again).
    Raises RuntimeError when there is no key to store it under (see crypto.py).
    """
    secret = secrets.token_urlsafe(_PW_CHARS)[:_PW_CHARS]
    stored = crypto.encrypt(secret)
    if stored is None:
        raise RuntimeError("App passwords are not available on this server.")
    _replace(uid, stored)
    return secret


def clear_app_password(uid: int) -> None:
    """Remove a user's app password (apps using it stop working)."""
    _replace(uid, None)


def _replace(uid: int, stored: str | None) -> None:
    """Put `stored` (or nothing) in place of the user's app password, keeping the
    old one in app_password_history and only the newest OLD_KEEP of OLD_DAYS there."""
    with write_tx() as conn:
        conn.execute("""INSERT INTO app_password_history (user_id, secret)
                        SELECT id, subsonic_pw FROM users WHERE id = %(id)s AND subsonic_pw IS NOT NULL""", {"id": uid})
        conn.execute("UPDATE users SET subsonic_pw = %(p)s WHERE id = %(id)s", {"p": stored, "id": uid})
        conn.execute("""DELETE FROM app_password_history h WHERE h.user_id = %(id)s
                        AND (h.replaced_at < now() - make_interval(days => %(days)s)
                             OR h.ctid NOT IN (SELECT ctid FROM app_password_history WHERE user_id = %(id)s
                                               ORDER BY replaced_at DESC LIMIT %(keep)s))""",
                     {"id": uid, "days": OLD_DAYS, "keep": OLD_KEEP})


def old_password_user(params) -> dict | None:
    """The user when a call that failed authenticate() carries one of their old app
    passwords (any scheme, with a user name), else None."""
    name = (params.get("u") or "").strip()
    if not name:
        return None
    rows = fetch_all("""SELECT u.id, u.name, u.is_admin, h.secret FROM users u
                        JOIN app_password_history h ON h.user_id = u.id
                        WHERE lower(u.name) = lower(%(n)s)
                          AND h.replaced_at > now() - make_interval(days => %(days)s)""",
                     {"n": name, "days": OLD_DAYS})
    token, salt, p, key = params.get("t"), params.get("s"), params.get("p"), params.get("apiKey")
    candidate = _decode_plain(p) if p is not None else None
    for row in rows:
        old = crypto.decrypt(row["secret"])
        if not old:
            continue
        if (key and hmac.compare_digest(old, key)) or (token and salt and _token_ok(old, token, salt)) \
                or (candidate is not None and hmac.compare_digest(old, candidate)):
            return _public(row)
    return None


def note_stale_app(uid: int, client: str) -> None:
    """Remember that this app (`c`) signed in with an old password (last_at moved at most every _NOTE_EVERY s)."""
    client = (client or "unknown app").strip()[:60] or "unknown app"
    execute_write("""INSERT INTO stale_app_logins (user_id, client) VALUES (%(u)s, %(c)s)
                     ON CONFLICT (user_id, client) DO UPDATE SET last_at = now()
                     WHERE stale_app_logins.last_at < now() - make_interval(secs => %(every)s)""",
                  {"u": uid, "c": client, "every": _NOTE_EVERY})


def stale_apps(uid: int) -> list[dict]:
    """The apps that signed in with an old password in the last 30 days, newest first."""
    return fetch_all("""SELECT client, first_at, last_at FROM stale_app_logins
                        WHERE user_id = %(u)s AND last_at > now() - interval '30 days'
                        ORDER BY last_at DESC""", {"u": uid})


def forget_stale_apps(uid: int) -> None:
    """Clear the list of apps with an old password (the user has dealt with them).
    An app that still tries shows up again at its next call."""
    execute_write("DELETE FROM stale_app_logins WHERE user_id = %(u)s", {"u": uid})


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
    """Whether a plain password matches the user's app password (never the web login password)."""
    return bool(app_secret) and hmac.compare_digest(app_secret, candidate)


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
        "SELECT id, name, is_admin, subsonic_pw FROM users WHERE lower(name) = lower(%(n)s)",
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
