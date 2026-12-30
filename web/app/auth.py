"""Login sessions: who is using the site, and the endpoints to log in and out.

A session is a random token in the `md_session` cookie; the database keeps its
SHA-256 (table `sessions`), so every web worker sees the same sessions and a
copy of the database cannot be used to impersonate anybody. The cookie has no
expiry on purpose: it dies with the browser window, which is how the site is
meant to behave. Server-side a session also ends 30 days after login or after
3 days without a request.

  GET  /api/auth/config            {oidc, provider, oidc_name}  (public)
  POST /api/auth/login             {name, password} -> {user}
  POST /api/auth/logout            -> {ok}
  GET  /api/auth/me                {user} or 401
  POST /api/auth/password          {current, new} -> {ok}

`current_user(request)` is what the rest of the app asks; `require_user` and
`require_admin` are the FastAPI dependencies built on it. The middleware in
main.py runs the cookie lookup once per request and parks the result in
request.state.user, so handlers do not hit the database again.
"""
import hashlib
import logging
import os
import secrets
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import settings
from .config import OIDC_ENABLED, OIDC_NAME, OIDC_PROVIDER
from .db import execute_write, fetch_one
from .passwords import DUMMY_HASH, MIN_LENGTH, hash_password, verify_password
from .guards import json_only

log = logging.getLogger("musicweb.auth")
router = APIRouter()

COOKIE = "md_session"
ABSOLUTE_DAYS = 30      # a session ends this long after login ...
IDLE_DAYS = 3           # ... or after this long without a request
TOUCH_SECONDS = 300     # last_seen is written at most this often
FAIL_DELAY = 0.3        # seconds added to a failed login
MAX_FAILS = 10          # wrong passwords for one name ...
FAIL_WINDOW = 600       # ... within this many seconds, before that name must wait

# The public shape of a user (USER in the API contract), from a `users u` row.
USER_COLUMNS = """u.id, u.name, u.is_admin, u.email, u.created_at, u.last_login,
                  (u.oidc_sub IS NOT NULL) AS sso, (u.password_hash IS NOT NULL) AS has_password,
                  (u.tour_done_at IS NULL) AS tour_pending"""
USER_KEYS = ("id", "name", "is_admin", "email", "created_at", "last_login", "sso", "has_password", "tour_pending")


def user_dict(row: dict) -> dict:
    """Only the public fields of a user row (never the password hash)."""
    return {k: row.get(k) for k in USER_KEYS}


# --------------------------------------------------------------------------- request helpers

def is_https(request: Request) -> bool:
    """Whether the browser talks https to us or to the proxy in front of us."""
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return forwarded == "https" if forwarded else request.url.scheme == "https"


def base_url(request: Request) -> str:
    """scheme://host as the browser sees it (proxy headers first)."""
    scheme = "https" if is_https(request) else "http"
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc)
    return f"{scheme}://{host.split(',')[0].strip()}"


def set_cookie(response: Response, token: str, request: Request) -> None:
    """The session cookie: HttpOnly, Lax, whole site, Secure over https, no expiry."""
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", path="/", secure=is_https(request))


def clear_cookie(response: Response, request: Request) -> None:
    """Tell the browser to drop the session cookie (same attributes as set_cookie, so it matches)."""
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax", secure=is_https(request))


# --------------------------------------------------------------------------- sessions

def _hash(token: str) -> str:
    """SHA-256 (hex) of a session token: the form the `sessions` table stores and is searched by."""
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def session_hash(request: Request) -> str:
    """The stored form of the session this request came in with ("" hashed when it has none)."""
    return _hash(request.cookies.get(COOKIE, ""))


def new_session(user_id: int, user_agent: str | None = None) -> str:
    """Start a session for the user; returns the token that goes into the cookie."""
    token = secrets.token_urlsafe(32)
    execute_write("INSERT INTO sessions (token_hash, user_id, user_agent) VALUES (%(h)s, %(u)s, %(ua)s)",
                  {"h": _hash(token), "u": user_id, "ua": (user_agent or "")[:300] or None})
    execute_write("UPDATE users SET last_login = now() WHERE id = %(u)s", {"u": user_id})
    return token


def end_session(token: str) -> None:
    """Delete the session behind this token (logout); nothing happens when there is none."""
    execute_write("DELETE FROM sessions WHERE token_hash = %(h)s", {"h": _hash(token)})


def purge_sessions() -> int:
    """Drop sessions past their absolute or idle limit; returns how many."""
    return execute_write(
        f"""DELETE FROM sessions WHERE created_at < now() - interval '{ABSOLUTE_DAYS} days'
                                   OR last_seen < now() - interval '{IDLE_DAYS} days'""")


def session_user(token: str) -> dict | None:
    """The user behind a live session token, or None. Touches last_seen when it is stale."""
    if not token or len(token) > 200:
        return None
    h = _hash(token)
    row = fetch_one(
        f"""SELECT s.last_seen, {USER_COLUMNS} FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = %(h)s
              AND s.created_at > now() - interval '{ABSOLUTE_DAYS} days'
              AND s.last_seen > now() - interval '{IDLE_DAYS} days'""", {"h": h})
    if not row:
        return None
    seen = row.get("last_seen")
    if isinstance(seen, datetime):
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - seen).total_seconds() > TOUCH_SECONDS:
            execute_write("UPDATE sessions SET last_seen = now() WHERE token_hash = %(h)s", {"h": h})
    return user_dict(row)


def current_user(request: Request) -> dict | None:
    """The logged-in user for this request, or None. Looked up once per request."""
    state = request.scope.setdefault("state", {})
    if "user" not in state:
        state["user"] = session_user(request.cookies.get(COOKIE, ""))
    return state["user"]


def require_user(request: Request) -> dict:
    """FastAPI dependency: the logged-in user (public fields), or 401 when there is no live session."""
    user = current_user(request)
    if not user:
        raise HTTPException(401, "Login required.")
    return user


def require_admin(request: Request) -> dict:
    """FastAPI dependency: the logged-in user when they are an admin; 401 without a session, 403 for anybody else."""
    user = require_user(request)
    if not user.get("is_admin"):
        raise HTTPException(403, "Admin only.")
    return user


# --------------------------------------------------------------------------- login throttle

# Recent wrong passwords per user name (lower case) are rows in login_failures,
# shared by both workers and kept over a restart. Rows outside FAIL_WINDOW are
# deleted when a new one comes in; MAX_STORED bounds the table while someone
# tries a great many names.
MAX_STORED = 100_000


def failures(name: str) -> int:
    """How many wrong passwords this name had within FAIL_WINDOW seconds."""
    row = fetch_one("SELECT count(*) AS n FROM login_failures WHERE name = %(n)s "
                    "AND at > now() - make_interval(secs => %(w)s)", {"n": name, "w": FAIL_WINDOW})
    return row["n"] if row else 0


def locked_out(name: str) -> bool:
    """Whether this name has had MAX_FAILS wrong passwords within FAIL_WINDOW seconds.

    Shared by the web login and the Subsonic API (/rest), so guesses through
    either count towards the same limit."""
    return failures(name) >= MAX_FAILS


def note_failure(name: str) -> None:
    """Remember one wrong password for this name (and drop rows outside the window)."""
    execute_write("DELETE FROM login_failures WHERE at < now() - make_interval(secs => %(w)s)", {"w": FAIL_WINDOW})
    execute_write("INSERT INTO login_failures (name) SELECT %(n)s "
                  "WHERE (SELECT count(*) FROM login_failures) < %(max)s", {"n": name, "max": MAX_STORED})


def clear_failures(name: str) -> None:
    """Forget this name's wrong passwords (after a correct one)."""
    execute_write("DELETE FROM login_failures WHERE name = %(n)s", {"n": name})


# --------------------------------------------------------------------------- bootstrap

def bootstrap_admin() -> None:
    """Give the first admin its password from MD_ADMIN_PASSWORD, when it is set and no
    admin has a password yet. Without it nothing is made up: the setup screen in the
    browser asks for one (setup.py). There is no built-in default password.
    """
    chosen = os.environ.get("MD_ADMIN_PASSWORD") or ""
    if not chosen:
        return
    row = fetch_one("SELECT id FROM users WHERE is_admin ORDER BY (password_hash IS NULL), id LIMIT 1")
    if not row or fetch_one("SELECT 1 AS x FROM users WHERE is_admin AND password_hash IS NOT NULL"):
        return
    # "AND password_hash IS NULL": with several workers starting at once, only one sets it.
    if execute_write("UPDATE users SET password_hash = %(h)s WHERE id = %(id)s AND password_hash IS NULL",
                     {"h": hash_password(chosen), "id": row["id"]}):
        log.warning("auth: set the first admin's password from MD_ADMIN_PASSWORD")


# --------------------------------------------------------------------------- endpoints

class Login(BaseModel):
    """Body of POST /api/auth/login."""
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=1024)


class PasswordChange(BaseModel):
    """Body of POST /api/auth/password; `current` may be left empty by an account that has no password yet."""
    current: str = Field(default="", max_length=1024)
    new: str = Field(max_length=1024)


@router.get("/api/auth/config")
def config():
    """What the login screen needs to know (public)."""
    return {"oidc": OIDC_ENABLED, "provider": OIDC_PROVIDER, "oidc_name": OIDC_NAME}


@router.post("/api/auth/login", dependencies=[Depends(json_only)])
def login(body: Login, request: Request, response: Response):
    """Password login; the same answer and the same delay whatever went wrong."""
    name = body.name.strip().lower()
    failed = failures(name)
    if failed >= MAX_FAILS:
        raise HTTPException(429, "Too many failed logins for this name. Wait ten minutes and try again.")
    row = fetch_one(f"SELECT u.password_hash, {USER_COLUMNS} FROM users u WHERE lower(u.name) = lower(%(n)s)",
                    {"n": body.name.strip()})
    # Always run one hash so an unknown name takes as long as a wrong password.
    ok = verify_password(body.password, (row or {}).get("password_hash") or DUMMY_HASH)
    if not (row and row.get("password_hash") and ok):
        note_failure(name)
        time.sleep(FAIL_DELAY)
        raise HTTPException(401, "Wrong name or password.")
    if failed:
        clear_failures(name)
    token = new_session(row["id"], request.headers.get("user-agent"))
    set_cookie(response, token, request)
    user = user_dict(row)
    user["last_login"] = datetime.now(timezone.utc)
    user["setup_pending"] = bool(user.get("is_admin")) and not settings.setup_done()
    return {"user": user}


@router.post("/api/auth/logout", dependencies=[Depends(json_only)])
def logout(request: Request, response: Response):
    """End this browser's session, if it has one, and clear the cookie. Answers {ok} either way."""
    token = request.cookies.get(COOKIE)
    if token:
        end_session(token)
    clear_cookie(response, request)
    return {"ok": True}


@router.get("/api/auth/me")
def me(user: dict = Depends(require_user)):
    """The logged-in user's public fields, or 401: how the page learns whether it is logged in.
    setup_pending: an admin who still has the first-start setup steps to finish (setup.py)."""
    return {"user": {**user, "setup_pending": bool(user.get("is_admin")) and not settings.setup_done()}}


@router.post("/api/auth/password", dependencies=[Depends(json_only)])
def change_password(body: PasswordChange, request: Request, user: dict = Depends(require_user)):
    """Set my password. The current one is checked unless I never had one (SSO-only).

    Every other session of mine ends: whoever knew the old password is out.
    """
    if len(body.new) < MIN_LENGTH:
        raise HTTPException(400, f"The new password must be at least {MIN_LENGTH} characters.")
    row = fetch_one("SELECT password_hash FROM users WHERE id = %(id)s", {"id": user["id"]})
    if row and row["password_hash"] and not verify_password(body.current, row["password_hash"]):
        time.sleep(FAIL_DELAY)
        raise HTTPException(400, "The current password is wrong.")
    execute_write("UPDATE users SET password_hash = %(h)s WHERE id = %(id)s",
                  {"h": hash_password(body.new), "id": user["id"]})
    execute_write("DELETE FROM sessions WHERE user_id = %(id)s AND token_hash <> %(h)s",
                  {"id": user["id"], "h": session_hash(request)})
    return {"ok": True}
