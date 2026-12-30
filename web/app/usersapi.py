"""User accounts: the admin's management of them.

  GET    /api/users          {users: [...]}  admins get the full USER records with
                             device/playlist/favourite counts; anybody else gets
                             only their own {id, name} (users do not see each other)
  POST   /api/users          {name, password?, is_admin?, email?} -> {user}   (admin)
  PATCH  /api/users/{id}     {name?, password?, is_admin?, email?} -> {user}  (admin)
  DELETE /api/users/{id}     -> {ok}  (admin; not yourself, not the last admin)
  POST   /api/users/{id}/unlock -> {user}  (admin) forget their wrong passwords

A user record for an admin says `locked` when the name has had too many wrong
passwords (web login and music apps together, auth.MAX_FAILS within
auth.FAIL_WINDOW): an app left with an old password locks its owner out of the
web too. Unlocking, or giving them a new password, lets them in at once.

Deleting a user takes their sessions, playlists (also for those they were
shared with), their places in others' shared lists, favourites and ratings with
it (ON DELETE CASCADE); their iPods stay and lose their owner, and so do their
iPod-queue entries (ON DELETE SET NULL).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import (FAIL_WINDOW, MAX_FAILS, USER_COLUMNS, clear_failures, require_admin, require_user,
                   session_hash, user_dict)
from .db import execute_write, fetch_all, fetch_one, write_one
from .passwords import MIN_LENGTH, hash_password
from .guards import Nothing, json_only

router = APIRouter()

FULL_SQL = f"""SELECT {USER_COLUMNS},
                      (SELECT count(*) FROM ipod_devices d WHERE d.user_id = u.id) AS devices,
                      (SELECT count(*) FROM playlists p WHERE p.user_id = u.id) AS playlists,
                      (SELECT count(*) FROM favorites f WHERE f.user_id = u.id) AS favorites,
                      (SELECT count(*) FROM login_failures lf WHERE lf.name = lower(u.name)
                         AND lf.at > now() - make_interval(secs => {FAIL_WINDOW})) AS failures
               FROM users u"""


class NewUser(BaseModel):
    """Body of POST /api/users. Without a password the user can only log in through SSO."""
    name: str = Field(min_length=1, max_length=60)
    password: str | None = Field(default=None, max_length=1024)
    is_admin: bool = False
    email: str | None = Field(default=None, max_length=200)


class UserPatch(BaseModel):
    """Body of PATCH /api/users/{id}: only the fields sent change (a null name, password or is_admin is ignored)."""
    name: str | None = Field(default=None, min_length=1, max_length=60)
    password: str | None = Field(default=None, max_length=1024)
    is_admin: bool | None = None
    email: str | None = Field(default=None, max_length=200)   # "" or null clears it


def _full(uid: int) -> dict:
    """One user's record as an admin sees it (see _record); 404 when the id is unknown."""
    row = fetch_one(f"{FULL_SQL} WHERE u.id = %(id)s", {"id": uid})
    if not row:
        raise HTTPException(404, "No such user.")
    return _record(row)


def _record(row: dict) -> dict:
    """A FULL_SQL row as an admin sees it: the public record, the counts, and
    whether the name is locked out by wrong passwords."""
    return {**user_dict(row), "devices": row["devices"], "playlists": row["playlists"],
            "favorites": row["favorites"], "locked": row["failures"] >= MAX_FAILS}


def _clean_name(name: str, except_id: int | None = None) -> str:
    """The name trimmed. 400 when empty; 409 when a user other than `except_id` already has it (case ignored)."""
    name = name.strip()
    if not name:
        raise HTTPException(400, "Give the user a name.")
    clash = fetch_one("SELECT id FROM users WHERE lower(name) = lower(%(n)s)", {"n": name})
    if clash and clash["id"] != except_id:
        raise HTTPException(409, "There is already a user with that name.")
    return name


def _clean_email(email: str | None) -> str | None:
    """The e-mail trimmed, None when empty. 400 unless it has an "@" and no space (the only check made)."""
    email = (email or "").strip()
    if not email:
        return None
    if "@" not in email or " " in email:
        raise HTTPException(400, "That does not look like an e-mail address.")
    return email


def _clean_password(password: str | None) -> str | None:
    """The hash to store for a password, None when none was given. 400 when it is shorter than MIN_LENGTH."""
    if password is None:
        return None
    if len(password) < MIN_LENGTH:
        raise HTTPException(400, f"The password must be at least {MIN_LENGTH} characters.")
    return hash_password(password)


def _admins() -> int:
    """How many admins there are; used to refuse demoting or deleting the last one."""
    return fetch_one("SELECT count(*) AS n FROM users WHERE is_admin")["n"]


@router.get("/api/users")
def list_users(user: dict = Depends(require_user)):
    """Full records of everyone for an admin; anybody else gets only themselves."""
    if user.get("is_admin"):
        rows = fetch_all(f"{FULL_SQL} ORDER BY u.id")
        return {"users": [_record(r) for r in rows]}
    return {"users": [{"id": user["id"], "name": user["name"]}]}


@router.post("/api/users", dependencies=[Depends(json_only), Depends(require_admin)])
def create_user(body: NewUser):
    """A new user. Without a password they can only log in through SSO."""
    name = _clean_name(body.name)
    row = write_one(
        """INSERT INTO users (name, password_hash, is_admin, email) VALUES (%(n)s, %(h)s, %(a)s, %(e)s) RETURNING id""",
        {"n": name, "h": _clean_password(body.password), "a": bool(body.is_admin), "e": _clean_email(body.email)})
    return {"user": _full(row["id"])}


@router.patch("/api/users/{uid:int}", dependencies=[Depends(json_only)])
def update_user(uid: int, body: UserPatch, request: Request, me: dict = Depends(require_admin)):
    """Change name, password, admin flag and/or e-mail. The last admin stays an admin."""
    target = fetch_one("SELECT id, name, is_admin FROM users WHERE id = %(id)s", {"id": uid})
    if not target:
        raise HTTPException(404, "No such user.")
    sent = body.model_fields_set
    sets, params = [], {"id": uid}
    if "name" in sent and body.name is not None:
        sets.append("name = %(n)s")
        params["n"] = _clean_name(body.name, except_id=uid)
    if "password" in sent and body.password is not None:
        sets.append("password_hash = %(h)s")
        params["h"] = _clean_password(body.password)
    if "is_admin" in sent and body.is_admin is not None:
        if target["is_admin"] and not body.is_admin and _admins() <= 1:
            raise HTTPException(409, "There must be at least one admin.")
        sets.append("is_admin = %(a)s")
        params["a"] = body.is_admin
    if "email" in sent:
        sets.append("email = %(e)s")
        params["e"] = _clean_email(body.email)
    if sets:
        execute_write(f"UPDATE users SET {', '.join(sets)} WHERE id = %(id)s", params)
        if "h" in params:
            # A new password logs that user out everywhere; an admin changing
            # their own keeps the session they are doing it from.
            execute_write("DELETE FROM sessions WHERE user_id = %(id)s AND token_hash <> %(keep)s",
                          {"id": uid, "keep": session_hash(request) if uid == me["id"] else ""})
            # ... and lets them in at once, even after wrong guesses.
            clear_failures(target["name"].lower())
    return {"user": _full(uid)}


@router.post("/api/users/{uid:int}/unlock", dependencies=[Depends(json_only), Depends(require_admin)])
def unlock_user(uid: int, _body: Nothing | None = None):
    """Forget the user's recent wrong passwords, so they (and their music apps) get in again now."""
    target = fetch_one("SELECT name FROM users WHERE id = %(id)s", {"id": uid})
    if not target:
        raise HTTPException(404, "No such user.")
    clear_failures(target["name"].lower())
    return {"user": _full(uid)}


@router.delete("/api/users/{uid:int}", dependencies=[Depends(json_only)])
def delete_user(uid: int, me: dict = Depends(require_admin), _body: Nothing | None = None):
    """Remove a user (and their playlists, favourites, ratings and sessions)."""
    if uid == me["id"]:
        raise HTTPException(400, "You cannot delete yourself.")
    target = fetch_one("SELECT id, is_admin FROM users WHERE id = %(id)s", {"id": uid})
    if not target:
        raise HTTPException(404, "No such user.")
    if target["is_admin"] and _admins() <= 1:
        raise HTTPException(409, "There must be at least one admin.")
    execute_write("DELETE FROM users WHERE id = %(id)s", {"id": uid})
    return {"ok": True}
