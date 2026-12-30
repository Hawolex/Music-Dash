"""First-start setup from the browser, and the tour flag.

A new install has one admin, 'admin', without a password. Until an admin has a
password, the site shows the setup screen, and POST /api/auth/setup gives that
admin a name, a password and (optionally) an e-mail, then logs the browser in.
It is open for WINDOW_SECONDS after this web process started: whoever opens a
fresh server first becomes its admin, so the time to do that is short. After
that the screen says to restart the web container, which opens it again.

The rest of the setup (internet switches, a look at the library, the theme) runs
after that login, and also for an admin whose password came from
MD_ADMIN_PASSWORD; it ends with POST /api/settings/setup-done (settingsapi.py).

Both live under /api/auth/, which needs no login (webserve.py PUBLIC_API).
"""
import logging
import os
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import auth, settings
from .db import execute_write, fetch_one
from .guards import json_only
from .passwords import MIN_LENGTH, hash_password
from .usersapi import _clean_email, _clean_name

router = APIRouter()
log = logging.getLogger("musicweb.setup")

STARTED = time.monotonic()
# 15 minutes. MD_SETUP_WINDOW_S exists only so the release test can check the
# closed window without waiting; it is not documented as a setting.
WINDOW_SECONDS = int(os.environ.get("MD_SETUP_WINDOW_S", "") or 15 * 60)

CLOSED = "Setup is closed for safety. Run  docker compose restart web  and reload this page."
DONE = "Setup is already done. Log in instead."


def seconds_left() -> int:
    """Whole seconds until the setup window closes (0 when it has)."""
    return max(0, int(WINDOW_SECONDS - (time.monotonic() - STARTED)))


def needs_account() -> bool:
    """True only on a fresh install: setup never finished and no admin can log in yet.

    An admin who logs in through single sign-on counts as able to log in, so an
    install without a password admin is not reopened to whoever comes first. Once
    setup is done it never reopens, even if every admin loses their password.
    """
    if settings.setup_done():
        return False
    row = fetch_one("SELECT EXISTS (SELECT 1 FROM users WHERE is_admin "
                    "AND (password_hash IS NOT NULL OR oidc_sub IS NOT NULL)) AS has")
    return not (row and row["has"])


def _first_worker() -> bool:
    """True in only one of the web workers started together: the first to claim a
    marker named after their parent process (uvicorn) and its start time. When
    that cannot be worked out, every worker counts as first."""
    try:
        parent = os.getppid()
        started = Path(f"/proc/{parent}/stat").read_text().rsplit(")", 1)[1].split()[19]
        fd = os.open(f"/tmp/md-start-{parent}-{started}", os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except (OSError, IndexError):
        return True


def log_hint() -> None:
    """At start-up: tell the log reader where to set the server up, when it still
    needs it (once, not once per web worker)."""
    if needs_account() and _first_worker():
        log.warning("setup: open Music Dash in a browser to create the admin account "
                    "(open for %d minutes after this start)", WINDOW_SECONDS // 60)


@router.get("/api/auth/setup")
def status(request: Request):
    """What the page must show first. mode "account": nobody can log in yet, show the
    setup screen (seconds_left says how long it stays open); "steps": the logged-in
    admin has not finished the setup; "none": nothing to do."""
    if needs_account():
        return {"mode": "account", "seconds_left": seconds_left()}
    user = auth.current_user(request)
    if user and user.get("is_admin") and not settings.setup_done():
        return {"mode": "steps", "seconds_left": 0}
    return {"mode": "none", "seconds_left": 0}


class Account(BaseModel):
    """Body of POST /api/auth/setup: the first admin's name, password and optional e-mail."""
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=1024)
    email: str | None = Field(default=None, max_length=200)


@router.post("/api/auth/setup", dependencies=[Depends(json_only)])
def create_account(body: Account, request: Request, response: Response):
    """Give the first admin a name, password and e-mail, and log this browser in.

    409 when an admin already has a password, 403 when the window has closed,
    400 for a short password or a bad e-mail. Two browsers at once: the UPDATE only
    matches while the password is still empty, so one wins and the other gets 409.
    """
    if not needs_account():
        raise HTTPException(409, DONE)
    if seconds_left() <= 0:
        raise HTTPException(403, CLOSED)
    if len(body.password) < MIN_LENGTH:
        raise HTTPException(400, f"Use at least {MIN_LENGTH} characters for the password.")
    admin = fetch_one("SELECT id FROM users WHERE is_admin AND password_hash IS NULL AND oidc_sub IS NULL "
                      "ORDER BY id LIMIT 1")
    if not admin:
        raise HTTPException(409, DONE)
    name = _clean_name(body.name, except_id=admin["id"])
    email = _clean_email(body.email)
    done = execute_write(
        "UPDATE users SET name = %(n)s, email = %(e)s, password_hash = %(h)s "
        "WHERE id = %(id)s AND password_hash IS NULL AND oidc_sub IS NULL",
        {"n": name, "e": email, "h": hash_password(body.password), "id": admin["id"]})
    if not done:
        raise HTTPException(409, DONE)
    log.warning("setup: admin account %r created from the browser", name)
    token = auth.new_session(admin["id"], request.headers.get("user-agent"))
    auth.set_cookie(response, token, request)
    row = fetch_one(f"SELECT {auth.USER_COLUMNS} FROM users u WHERE u.id = %(id)s", {"id": admin["id"]})
    return {"user": auth.user_dict(row)}


class TourState(BaseModel):
    """Body of POST /api/auth/tour: done = finished or skipped; false = show it again."""
    done: bool


@router.post("/api/auth/tour", dependencies=[Depends(json_only)])
def tour(body: TourState, user: dict = Depends(auth.require_user)):
    """Remember that I have seen the tour, or ask for it again."""
    execute_write("UPDATE users SET tour_done_at = CASE WHEN %(d)s THEN now() END WHERE id = %(id)s",
                  {"d": body.done, "id": user["id"]})
    return {"ok": True}
